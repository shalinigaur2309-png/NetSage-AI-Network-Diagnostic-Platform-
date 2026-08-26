# NetSage AI — Automated Network Diagnostic Platform

NetSage AI is a hybrid diagnostic platform for Cisco Packet Tracer / network
lab troubleshooting. It combines **deterministic rule-based validation**
with **LLM-based semantic reasoning** and a **mandatory Human-in-the-Loop
(HITL) approval gate**, so no AI-generated remediation command is ever
accepted without an accountable human decision. The current Packet Tracer
prototype records the approved command set in the audit trail; it does not
claim to execute commands on a live device.

## Why Hybrid?

- Pure LLM solutions lack deterministic guarantees and can hallucinate
  commands not grounded in the actual CLI evidence.
- Pure rule engines lack the semantic reasoning needed for nuanced faults
  (routing policy, ACL intent, cross-referenced wildcard masks).
- NetSage AI runs both in parallel, surfaces where they **agree** or
  **diverge**, and puts the final decision in the hands of a network
  engineer.

## Architecture

```
DATA TIER            → data/cases.csv, data/system_config.json
DIAGNOSTIC CORE       → src/checker.py (deterministic), src/engine.py (orchestrator + LLM)
HITL GATE             → src/app.py (Streamlit dashboard)
AUDIT & LOGGING       → docs/model_audit_log.md, docs/audit_trail.json
```

See `NetSage_AI_Technical_Documentation.pdf` for the full system design,
flowchart, and use case walkthrough this implementation follows.

## Project Structure

```
netsage_ai/
├── data/
│   ├── cases.csv              # 30 structured Packet Tracer troubleshooting cases
│   └── system_config.json     # model, thresholds, execution params
├── prompts/
│   └── diagnose_prompt.md     # Tier-3 diagnostic system prompt + few-shot examples
├── src/
│   ├── checker.py             # deterministic rule engine
│   ├── engine.py              # orchestrator (checker + Anthropic API)
│   └── app.py                 # Streamlit HITL dashboard
├── docs/
│   ├── model_audit_log.md     # baseline evaluation + 5 override case studies
│   └── audit_trail.json       # generated at runtime by app.py
├── requirements.txt
├── .env.example
└── README.md
```

## Setup

```bash
cd netsage_ai
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Optional but recommended — enables live LLM diagnosis:
cp .env.example .env
# edit .env and set ANTHROPIC_API_KEY, then:
export ANTHROPIC_API_KEY=sk-ant-...   # Windows (PowerShell): $env:ANTHROPIC_API_KEY="sk-ant-..."
```

## Running the Dashboard

```bash
streamlit run src/app.py
```

Then open the URL Streamlit prints (typically `http://localhost:8501`).

> **No API key?** The dashboard still runs. Deterministic checker findings
> remain fully available; the LLM panel will show a clear "unavailable"
> notice instead of failing silently.

## Running the Modules Standalone (for testing/CI)

```bash
# Deterministic checker smoke test
python3 src/checker.py

# Full orchestrator smoke test (works with or without ANTHROPIC_API_KEY)
python3 src/engine.py
```

## Dashboard Features

The dashboard is organized as a small network-operations workflow:

- **Overview** — fleet KPIs, fault-category distribution, severity distribution, and recent incidents.
- **Diagnostics** — captured CLI evidence, deterministic rule findings, LLM root-cause analysis, confidence, evidence chain, and remediation proposal.
- **Topology** — a lightweight visual representation of the selected case context.
- **Analytics** — case-category, severity, and live operator-decision charts.
- **Incidents** — searchable case history with review status.
- **HITL approval gate** — operators can approve/record, edit, or reject proposed commands.
- **Audit trail** — every operator decision is written to `docs/audit_trail.json` and `docs/model_audit_log.md`.
- **Diagnostic report export** — the selected case can be exported as a plain-text incident report.

## Using the Dashboard

1. Select a Case ID from the sidebar (loaded from `data/cases.csv`).
2. Review the Symptom, Topology Note, and captured CLI output.
3. Click **Run Diagnostic Engine** to execute the checker + LLM pipeline.
4. Compare the **Deterministic Rule Checker** panel against the **LLM
   Diagnostic Output** panel — an agreement/divergence badge is shown.
5. In the HITL panel, review the proposed fix, optionally edit it, and
   choose one of:
   - **Approve & Record Fix** — records approval with the (possibly edited)
     commands. The current prototype does not directly execute Cisco commands.
   - **Edit Commands** — logs your corrected command set.
   - **Reject / False Positive** — logs a rejection with your note.
6. Every decision is appended to `docs/audit_trail.json` (structured) and
   `docs/model_audit_log.md` (human-readable), building a live audit trail
   on top of the documented baseline evaluation and case studies.

## Sample Use Case (from the technical documentation)

**UC-01: Inter-VLAN Routing Diagnosis and Verification**
1. Operator selects `NET-001` ("PC1 cannot reach Server1 in VLAN 30").
2. Deterministic checker flags `GigabitEthernet0/0.30` as administratively
   down (rule `R-ADMIN-DOWN` + `R-SHUTDOWN-CFG`).
3. LLM independently confirms the same root cause with High confidence and
   quotes the exact CLI evidence.
4. Operator reviews, clicks **Approve & Deploy Fix**; the decision (with
   `no shutdown` fix steps) is written to the audit trail.

## Responsible AI

See `docs/model_audit_log.md` for the full baseline agreement rate,
confusion matrix, confidence distribution, and five detailed case studies
where human review caught AI errors (misdirected ACL fixes, hallucinated
VTP commands, missed OSPF wildcard-mask cross-referencing, and more).
