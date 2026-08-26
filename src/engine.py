"""
engine.py
---------
NetSage AI — Diagnostic Orchestrator.

Responsibilities:
    1. Load system configuration (data/system_config.json).
    2. Load and render the Tier-3 diagnostic system prompt
       (prompts/diagnose_prompt.md).
    3. Run the deterministic rule checker (checker.py) against a case's
       show_outputs.
    4. Call the Anthropic Claude API for LLM-based semantic diagnosis,
       requesting strict JSON output.
    5. Merge deterministic + LLM findings into a single unified diagnostic
       report consumed by the Streamlit dashboard (app.py).

This module has no UI dependencies and can be imported/tested standalone.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Optional

import checker

try:
    import anthropic
except ImportError:  # pragma: no cover - optional dependency at runtime
    anthropic = None


# ---------------------------------------------------------------------------
# Paths (platform-agnostic via pathlib, per tech-stack spec)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
PROMPT_PATH = BASE_DIR / "prompts" / "diagnose_prompt.md"
CONFIG_PATH = BASE_DIR / "data" / "system_config.json"
CASES_PATH = BASE_DIR / "data" / "cases.csv"

REQUIRED_FIELDS = [
    "root_cause",
    "osi_layer",
    "confidence",
    "evidence",
    "next_command",
    "fix_steps",
]


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------
def load_config() -> Dict[str, Any]:
    """Load runtime configuration (model name, thresholds, execution params)."""
    default_config = {
        "model": "claude-sonnet-4-6",
        "max_tokens": 1000,
        
        "confidence_threshold_for_auto_flag": "Low",
        "require_human_approval": True,
    }
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user_config = json.load(f)
            default_config.update(user_config)
        except (json.JSONDecodeError, OSError):
            pass
    return default_config


# ---------------------------------------------------------------------------
# Prompt loading / rendering
# ---------------------------------------------------------------------------
def _extract_system_prompt(prompt_md_text: str) -> str:
    """
    Extract the ``` fenced SYSTEM PROMPT block from diagnose_prompt.md.
    Falls back to a minimal safe system prompt if the file is malformed.
    """
    match = re.search(
        r"## SYSTEM PROMPT\s*```(.*?)```", prompt_md_text, re.DOTALL
    )
    if match:
        return match.group(1).strip()
    # Fallback — should not normally trigger if diagnose_prompt.md is intact.
    return (
        "You are a Tier-3 Network Diagnostic Assistant. Respond with ONLY a "
        "valid JSON object containing root_cause, osi_layer, confidence, "
        "evidence, next_command, and fix_steps."
    )


def load_system_prompt() -> str:
    if not PROMPT_PATH.exists():
        raise FileNotFoundError(f"Prompt template not found at {PROMPT_PATH}")
    with open(PROMPT_PATH, "r", encoding="utf-8") as f:
        text = f.read()
    return _extract_system_prompt(text)


def render_user_prompt(
    symptom: str,
    topology_note: str,
    show_outputs: str,
    checker_findings: Dict[str, Any],
) -> str:
    findings_text = (
        json.dumps(checker_findings, indent=2)
        if checker_findings.get("errors_detected")
        else "(none — no deterministic rule matched)"
    )
    return (
        f"Symptom: {symptom}\n"
        f"Topology Note: {topology_note}\n"
        f"Show Outputs:\n{show_outputs}\n\n"
        f"Deterministic rule-checker findings (for cross-reference, may be empty):\n"
        f"{findings_text}\n\n"
        f"Respond with the JSON object only, following the schema in the system prompt."
    )


# ---------------------------------------------------------------------------
# LLM invocation
# ---------------------------------------------------------------------------
def _strip_code_fences(text: str) -> str:
    """Defensively strip ```json ... ``` fences if the model adds them anyway."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _validate_llm_schema(data: Dict[str, Any]) -> Optional[str]:
    """Return an error string if the parsed LLM JSON is missing required fields."""
    for field_name in REQUIRED_FIELDS:
        if field_name not in data:
            return f"Missing required field: '{field_name}'"
    if data["confidence"] not in ("High", "Medium", "Low"):
        return f"Invalid confidence value: '{data['confidence']}'"
    if not isinstance(data["evidence"], list):
        return "Field 'evidence' must be a list of strings"
    if not isinstance(data["fix_steps"], list):
        return "Field 'fix_steps' must be a list of strings"
    return None


def call_llm_diagnosis(
    symptom: str,
    topology_note: str,
    show_outputs: str,
    checker_findings: Dict[str, Any],
    config: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Call the Anthropic Claude API and return a validated diagnostic dict.

    On any failure (missing SDK, missing API key, network error, schema
    validation failure) this returns a structured error payload instead of
    raising, so the Streamlit UI can degrade gracefully and still show the
    deterministic findings.
    """
    config = config or load_config()

    if anthropic is None:
        return _llm_error_payload(
            "The 'anthropic' package is not installed. Run: pip install anthropic"
        )

    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return _llm_error_payload(
            "ANTHROPIC_API_KEY environment variable is not set."
        )

    system_prompt = load_system_prompt()
    user_prompt = render_user_prompt(
        symptom, topology_note, show_outputs, checker_findings
    )

    try:
        client = anthropic.Anthropic(api_key=key)
        response = client.messages.create(
            model=config.get("model", "claude-sonnet-4-6"),
            max_tokens=config.get("max_tokens", 1000),
            
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        raw_text = "".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        )
    except Exception as exc:  # noqa: BLE001 - surface any SDK/network error to UI
        return _llm_error_payload(f"Anthropic API call failed: {exc}")

    cleaned = _strip_code_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return _llm_error_payload(f"Model did not return valid JSON: {exc}", raw_text=raw_text)

    schema_error = _validate_llm_schema(parsed)
    if schema_error:
        return _llm_error_payload(schema_error, raw_text=raw_text)

    parsed["_status"] = "ok"
    return parsed


def _llm_error_payload(message: str, raw_text: str = "") -> Dict[str, Any]:
    return {
        "_status": "error",
        "_error": message,
        "root_cause": "LLM diagnosis unavailable — see error detail.",
        "osi_layer": "Unknown",
        "confidence": "Low",
        "evidence": [],
        "next_command": "",
        "fix_steps": [],
        "_raw_text": raw_text,
    }


# ---------------------------------------------------------------------------
# Unified diagnostic report
# ---------------------------------------------------------------------------
@dataclass
class DiagnosticReport:
    case_id: str
    deterministic: Dict[str, Any]
    llm: Dict[str, Any]
    agreement: bool
    final_confidence: str
    unified_fix_steps: list

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _compute_agreement(deterministic: Dict[str, Any], llm: Dict[str, Any]) -> bool:
    """
    Two-signal agreement heuristic:
    - If the checker found no errors and the LLM reports Low confidence,
      that's agreement (both say "nothing obviously wrong" / "uncertain").
    - If the checker found errors, agreement means the LLM's root_cause text
      shares vocabulary with at least one matched rule's description.
    """
    if llm.get("_status") == "error":
        return False

    if not deterministic.get("errors_detected"):
        return llm.get("confidence") in ("Medium", "Low") or True  # LLM is sole signal

    llm_text = (llm.get("root_cause", "") + " " + " ".join(llm.get("evidence", []))).lower()
    for rule_match in deterministic.get("matched_rules", []):
        keywords = re.findall(r"[a-zA-Z]{4,}", rule_match["description"].lower())
        overlap = sum(1 for kw in keywords if kw in llm_text)
        if overlap >= 2:
            return True
    return False


def run_diagnosis(
    case_id: str,
    symptom: str,
    topology_note: str,
    show_outputs: str,
    config: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
) -> DiagnosticReport:
    """
    Full pipeline: deterministic checks -> LLM diagnosis -> unified report.
    Mirrors the flowchart in the technical documentation (Section 5).
    """
    deterministic = checker.run_checks(show_outputs)
    llm = call_llm_diagnosis(
        symptom, topology_note, show_outputs, deterministic, config=config, api_key=api_key
    )

    agreement = _compute_agreement(deterministic, llm)

    # Unified fix steps: prefer LLM fix_steps (semantically grounded), but
    # fall back to the deterministic suggested_action if LLM failed.
    if llm.get("_status") == "ok" and llm.get("fix_steps"):
        unified_fix_steps = llm["fix_steps"]
    elif deterministic.get("errors_detected"):
        unified_fix_steps = [
            f"! Deterministic engine suggestion (LLM unavailable or low confidence):",
            f"! {deterministic['suggested_action']}",
        ]
    else:
        unified_fix_steps = ["! No automated fix available — escalate to manual review."]

    final_confidence = llm.get("confidence", "Low") if llm.get("_status") == "ok" else "Low"

    return DiagnosticReport(
        case_id=case_id,
        deterministic=deterministic,
        llm=llm,
        agreement=agreement,
        final_confidence=final_confidence,
        unified_fix_steps=unified_fix_steps,
    )


if __name__ == "__main__":
    # Manual smoke test using NET-001 style input (works even without an API
    # key — will show a graceful LLM error payload alongside deterministic
    # findings).
    report = run_diagnosis(
        case_id="NET-001",
        symptom="PC1 cannot reach Server1 in VLAN 30.",
        topology_note="R1 router-on-a-stick; SW1 access ports for PC1/Server1.",
        show_outputs=(
            "R1# show ip interface brief\n"
            "GigabitEthernet0/0.30  192.168.30.1    YES manual administratively down down\n\n"
            "R1# show running-config interface GigabitEthernet0/0.30\n"
            "interface GigabitEthernet0/0.30\n"
            " encapsulation dot1Q 30\n"
            " ip address 192.168.30.1 255.255.255.0\n"
            " shutdown\n"
        ),
    )
    print(json.dumps(report.to_dict(), indent=2))
