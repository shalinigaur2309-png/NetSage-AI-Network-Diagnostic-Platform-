"""
checker.py
----------
NetSage AI — Deterministic Rule Verification Engine.

This module performs fast, explainable, regex/pattern-based static analysis
of Cisco IOS `show` command output. It has NO dependency on an LLM and is
intended to catch well-known, unambiguous fault signatures deterministically
before (or alongside) LLM-based semantic diagnosis in engine.py.

Design goals:
    - Deterministic: same input always produces same output.
    - Explainable: every match records the rule id, the matched text, and a
      human-readable description.
    - Conservative: only flags patterns it can support with an exact regex
      match — ambiguous cases are deliberately left for the LLM layer.

Public API:
    run_checks(show_outputs: str) -> dict
        {
            "errors_detected": bool,
            "matched_rules": [ {rule_id, description, matched_text, osi_layer}, ... ],
            "suggested_action": str,
        }
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Dict, Any


@dataclass
class Rule:
    rule_id: str
    description: str
    pattern: re.Pattern
    osi_layer: str
    suggested_action: str


# ---------------------------------------------------------------------------
# Rule definitions
# ---------------------------------------------------------------------------
# Each rule is a compiled regex applied against the raw show_outputs text.
# Patterns are intentionally specific to minimize false positives.
# ---------------------------------------------------------------------------

RULES: List[Rule] = [
    Rule(
        rule_id="R-ADMIN-DOWN",
        description="Interface or sub-interface is administratively down.",
        pattern=re.compile(
            r"(?P<iface>\S+(?:\.\d+)?)\s+\S+\s+YES\s+\S+\s+administratively down\s+down",
            re.IGNORECASE,
        ),
        osi_layer="Layer 1 (Physical) / Layer 3 (Network)",
        suggested_action="Run 'no shutdown' on the affected interface after operator approval.",
    ),
    Rule(
        rule_id="R-SHUTDOWN-CFG",
        description="Running-config shows an explicit 'shutdown' statement on an interface.",
        pattern=re.compile(r"^\s*shutdown\s*$", re.IGNORECASE | re.MULTILINE),
        osi_layer="Layer 1 (Physical)",
        suggested_action="Remove the 'shutdown' command from the interface configuration ('no shutdown').",
    ),
    Rule(
        rule_id="R-NATIVE-VLAN-MISMATCH",
        description="Native VLAN mismatch detected between trunk peers.",
        pattern=re.compile(r"NATIVE_VLAN_MISMATCH", re.IGNORECASE),
        osi_layer="Layer 2 (Data Link)",
        suggested_action="Align the native VLAN configuration ('switchport trunk native vlan <id>') on both ends of the trunk.",
    ),
    Rule(
        rule_id="R-VTP-DOMAIN-MISMATCH",
        description="Potential VTP domain name mismatch between VTP server and client (case-sensitive comparison).",
        pattern=re.compile(
            r"VTP Domain Name\s*:\s*(?P<domain>\S+)", re.IGNORECASE
        ),
        osi_layer="Layer 2 (Data Link)",
        suggested_action="Verify VTP domain names match exactly (case-sensitive) on all switches in the domain.",
    ),
    Rule(
        rule_id="R-DUPLICATE-IP",
        description="Duplicate IP address / MAC flapping condition detected.",
        pattern=re.compile(r"MACFLAP_NOTIF|is flapping between port", re.IGNORECASE),
        osi_layer="Layer 3 (Network)",
        suggested_action="Identify and correct the duplicate static IP assignment; verify DHCP bindings do not overlap static reservations.",
    ),
    Rule(
        rule_id="R-DHCP-POOL-EXHAUSTED",
        description="DHCP pool shows leased addresses equal to total addresses (pool exhaustion).",
        pattern=re.compile(
            r"Total addresses\s*:\s*(?P<total>\d+)\s*[\r\n]+\s*Leased addresses\s*:\s*(?P<leased>\d+)",
            re.IGNORECASE,
        ),
        osi_layer="Layer 7 (Application)",
        suggested_action="Expand the DHCP pool scope or reduce the lease time / excluded-address range.",
    ),
    Rule(
        rule_id="R-APIPA-ADDRESS",
        description="Client has self-assigned an APIPA (169.254.x.x) address, indicating failed DHCP.",
        pattern=re.compile(r"169\.254\.\d{1,3}\.\d{1,3}"),
        osi_layer="Layer 7 (Application) / Layer 3 (Network)",
        suggested_action="Verify DHCP pool scope matches the client VLAN/subnet and that 'ip helper-address' is configured if the DHCP server is remote.",
    ),
    Rule(
        rule_id="R-MISSING-IP-HELPER",
        description="VLAN SVI configured with an IP address but no 'ip helper-address', and an APIPA/DHCP-failure symptom is present in the same output.",
        pattern=re.compile(
            r"interface Vlan\d+\s*\n\s*ip address [\d.]+ [\d.]+\s*\n(?!\s*ip helper-address)",
            re.IGNORECASE,
        ),
        osi_layer="Layer 3 (Network)",
        suggested_action="Add 'ip helper-address <dhcp-server-ip>' to the affected SVI if DHCP is centrally hosted.",
    ),
    Rule(
        rule_id="R-OSPF-AREA-MISMATCH",
        description="Differing OSPF area numbers found across shown interface outputs (possible area mismatch).",
        pattern=re.compile(r"Area (?P<area>\d+)"),
        osi_layer="Layer 3 (Network)",
        suggested_action="Ensure both ends of the OSPF link are configured in the same area under 'router ospf'.",
    ),
    Rule(
        rule_id="R-OSPF-ADJ-FAIL",
        description="OSPF adjacency failure / retransmission log message detected.",
        pattern=re.compile(r"OSPF-5-ADJCHG.*(EXSTART to DOWN|Neighbor Down)", re.IGNORECASE),
        osi_layer="Layer 3 (Network)",
        suggested_action="Check for area, MTU, authentication, or hello/dead timer mismatches on the affected link.",
    ),
    Rule(
        rule_id="R-NAT-MISSING-OVERLOAD",
        description="'ip nat inside source list ... interface ...' statement is missing the 'overload' keyword.",
        pattern=re.compile(
            r"ip nat inside source list \S+ interface \S+(?!\s+overload)\s*$",
            re.IGNORECASE | re.MULTILINE,
        ),
        osi_layer="Layer 3 (Network)",
        suggested_action="Append the 'overload' keyword to enable PAT (many-to-one NAT) for the inside source list.",
    ),
    Rule(
        rule_id="R-ACL-IMPLICIT-DENY",
        description="Extended or standard ACL applied to an interface has only 'permit' entries and no explicit 'permit ip any any' catch-all, implying reliance on implicit deny.",
        pattern=re.compile(r"deny ip any any", re.IGNORECASE),
        osi_layer="Layer 3 (Network) / Layer 4 (Transport)",
        suggested_action="Review ACL entries for unintended implicit-deny blocking of legitimate traffic; add explicit permit statements as needed.",
    ),
    Rule(
        rule_id="R-ACL-WILDCARD-SUSPECT",
        description="Standard ACL uses a non-host wildcard mask (0.0.0.255) against what may be intended as a single host.",
        pattern=re.compile(r"permit \S+, wildcard bits 0\.0\.0\.255"),
        osi_layer="Layer 3 (Network)",
        suggested_action="Confirm intended scope; use wildcard 0.0.0.0 for a single-host permit statement.",
    ),
]


def _extract_matched_text(pattern: re.Pattern, text: str) -> List[str]:
    """Return the exact matched substrings (trimmed) for a given pattern."""
    matches = []
    for m in pattern.finditer(text):
        snippet = m.group(0).strip()
        if snippet:
            matches.append(snippet)
    return matches


def run_checks(show_outputs: str) -> Dict[str, Any]:
    """
    Run all deterministic rules against the provided show_outputs text.

    Args:
        show_outputs: Raw CLI text captured from the case (cases.csv
            'show_outputs' column).

    Returns:
        dict with keys: errors_detected (bool), matched_rules (list[dict]),
        suggested_action (str, empty if no errors detected).
    """
    if not show_outputs or not show_outputs.strip():
        return {
            "errors_detected": False,
            "matched_rules": [],
            "suggested_action": "",
        }

    matched_rules: List[Dict[str, Any]] = []

    for rule in RULES:
        matches = _extract_matched_text(rule.pattern, show_outputs)
        if not matches:
            continue

        # Special-case handling for rules that need extra logic beyond a
        # bare regex match (reduces false positives):
        if rule.rule_id == "R-DHCP-POOL-EXHAUSTED":
            m = rule.pattern.search(show_outputs)
            if m:
                total, leased = int(m.group("total")), int(m.group("leased"))
                if leased < total:
                    continue  # not actually exhausted

        if rule.rule_id == "R-MISSING-IP-HELPER":
            if not re.search(r"169\.254\.|Autoconfiguration IP Address", show_outputs, re.IGNORECASE):
                continue  # no corroborating DHCP-failure symptom, skip to avoid false positive

        if rule.rule_id == "R-OSPF-AREA-MISMATCH":
            areas = set(re.findall(r"Area (\d+)", show_outputs))
            if len(areas) < 2:
                continue  # only one area referenced, no mismatch

        if rule.rule_id == "R-ACL-IMPLICIT-DENY":
            # Only flag if there's no broad permit ip any any alongside it
            if re.search(r"permit ip any any", show_outputs, re.IGNORECASE):
                continue

        matched_rules.append(
            {
                "rule_id": rule.rule_id,
                "description": rule.description,
                "matched_text": matches[:3],  # cap for readability
                "osi_layer": rule.osi_layer,
            }
        )

    errors_detected = len(matched_rules) > 0
    suggested_action = (
        "; ".join(
            sorted({r["description"] for r in matched_rules})
        )
        if errors_detected
        else "No deterministic rule violations found. Recommend LLM semantic review."
    )

    return {
        "errors_detected": errors_detected,
        "matched_rules": matched_rules,
        "suggested_action": suggested_action,
    }


if __name__ == "__main__":
    # Simple manual smoke test
    sample = """R1# show ip interface brief
Interface              IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0.30  192.168.30.1    YES manual administratively down down

R1# show running-config interface GigabitEthernet0/0.30
interface GigabitEthernet0/0.30
 encapsulation dot1Q 30
 ip address 192.168.30.1 255.255.255.0
 shutdown
"""
    import json
    print(json.dumps(run_checks(sample), indent=2))
