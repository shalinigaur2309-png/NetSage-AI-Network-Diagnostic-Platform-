"""
NetSage AI — polished Streamlit operations dashboard.

This version keeps the original hybrid diagnostic engine and HITL audit trail,
while adding portfolio/demo-focused views: Overview, Diagnostics, Topology,
Analytics, Incident History, evidence cards, confidence, a timeline, and a
plain-text incident report download.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

import engine

BASE_DIR = Path(__file__).resolve().parent.parent
CASES_PATH = BASE_DIR / "data" / "cases.csv"
CONFIG_PATH = BASE_DIR / "data" / "system_config.json"
AUDIT_JSON_PATH = BASE_DIR / "docs" / "audit_trail.json"
AUDIT_MD_PATH = BASE_DIR / "docs" / "model_audit_log.md"

st.set_page_config(
    page_title="NetSage AI — Network Operations",
    page_icon="🛰️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Styling
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
    .block-container { padding-top: 3.25rem; padding-bottom: 2.5rem; }
    h1, h2, h3 { scroll-margin-top: 2rem; }
    [data-testid="stMetricValue"] { font-size: 1.65rem; }
    .status-pill {
        display:inline-block; padding:0.25rem 0.65rem; border-radius:999px;
        font-size:0.82rem; font-weight:650; border:1px solid rgba(127,127,127,.25);
    }
    .muted { color: #6b7280; font-size: .88rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------
@st.cache_data
def load_cases() -> pd.DataFrame:
    return pd.read_csv(CASES_PATH)


@st.cache_data
def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_audit_trail() -> list:
    if AUDIT_JSON_PATH.exists():
        try:
            with open(AUDIT_JSON_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return []
    return []


def append_audit_trail(entry: dict) -> None:
    AUDIT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    trail = load_audit_trail()
    trail.append(entry)
    with open(AUDIT_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(trail, f, indent=2)


def append_audit_markdown(entry: dict) -> None:
    AUDIT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    header = "\n## Live Operator Decisions (Appended by app.py)\n\n"
    row_header = "| Timestamp | Case ID | Decision | Confidence | Agreement | Operator Note |\n|---|---|---|---|---|---|\n"
    row = (
        f"| {entry['timestamp']} | {entry['case_id']} | {entry['decision']} "
        f"| {entry['llm_confidence']} | {entry['agreement']} "
        f"| {entry.get('operator_note', '').replace(chr(10), ' ')[:120]} |\n"
    )
    if not AUDIT_MD_PATH.exists():
        AUDIT_MD_PATH.write_text("# Model Audit Log\n" + header + row_header + row, encoding="utf-8")
        return
    text = AUDIT_MD_PATH.read_text(encoding="utf-8")
    if "## Live Operator Decisions" not in text:
        text += header + row_header + row
    else:
        text += row
    AUDIT_MD_PATH.write_text(text, encoding="utf-8")


def compute_metrics(df: pd.DataFrame, trail: list) -> dict:
    severity_counts = df["severity"].value_counts().to_dict()
    decided = [e for e in trail if e.get("decision")]
    live_agreement = (
        round(100 * sum(bool(e.get("agreement")) for e in decided) / len(decided), 1)
        if decided else None
    )
    return {
        "total_cases": len(df),
        "severity_counts": severity_counts,
        "decisions_logged": len(decided),
        "approved": sum(e.get("decision") == "Approve & Record Fix" for e in decided),
        "rejected": sum(e.get("decision") == "Reject / False Positive" for e in decided),
        "edited": sum(e.get("decision") == "Edit Commands" for e in decided),
        "live_agreement": live_agreement,
    }


def category_from_tag(tag: str) -> str:
    t = str(tag).lower()
    if "acl" in t:
        return "ACL"
    if "ospf" in t or "route" in t or "gateway" in t:
        return "Routing"
    if "nat" in t:
        return "NAT"
    if "dhcp" in t or "helper" in t:
        return "DHCP"
    if "dns" in t:
        return "DNS"
    if "vlan" in t or "trunk" in t or "vtp" in t:
        return "VLAN / Switching"
    if "wireless" in t or "guest" in t:
        return "Wireless"
    if "interface" in t or "subinterface" in t or "physical" in t:
        return "Interface"
    return "Other"


def case_status(case_id: str, trail: list) -> str:
    entries = [e for e in trail if e.get("case_id") == case_id]
    if not entries:
        return "Unreviewed"
    decision = entries[-1].get("decision", "")
    if decision == "Approve & Record Fix":
        return "Approved"
    if decision == "Edit Commands":
        return "Edited"
    if decision == "Reject / False Positive":
        return "Rejected"
    return "Reviewed"


def render_kpis(df: pd.DataFrame, trail: list) -> None:
    metrics = compute_metrics(df, trail)
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Cases", metrics["total_cases"])
    c2.metric("High Severity", int(metrics["severity_counts"].get("High", 0)))
    c3.metric("Decisions Logged", metrics["decisions_logged"])
    c4.metric("Approved", metrics["approved"])
    c5.metric("Live Agreement", f"{metrics['live_agreement']}%" if metrics["live_agreement"] is not None else "—")


def render_sidebar(df: pd.DataFrame, trail: list) -> tuple[str, str]:
    st.sidebar.markdown("# 🛰️ NetSage AI")
    st.sidebar.caption("Intelligent Network Operations Platform")
    st.sidebar.markdown("### Navigation")
    page = st.sidebar.radio(
        "Go to",
        ["🔍 Diagnostics", "📊 Overview", "🗺️ Topology", "📈 Analytics", "📋 Incidents"],
        label_visibility="collapsed",
    )
    st.sidebar.divider()
    selected = st.sidebar.selectbox("Select Incident / Case", df["case_id"].tolist())

    st.sidebar.divider()
    st.sidebar.markdown("### Fleet Overview")
    metrics = compute_metrics(df, trail)
    a, b = st.sidebar.columns(2)
    a.metric("Cases", metrics["total_cases"])
    b.metric("High", metrics["severity_counts"].get("High", 0))
    a, b = st.sidebar.columns(2)
    a.metric("Approved", metrics["approved"])
    b.metric("Unreviewed", metrics["total_cases"] - len({e.get('case_id') for e in trail if e.get('case_id')}))

    st.sidebar.caption("Baseline LLM agreement: 76.6% (offline audit)")
    st.sidebar.divider()
    with st.sidebar.expander("⚙️ Runtime Configuration"):
        st.json(load_config())
    with st.sidebar.expander("🛡️ Safety Controls", expanded=True):
        st.success("Human approval required")
        st.caption("AI recommendations are reviewed and logged before they can be accepted.")
    return selected, page


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------
def render_overview(df: pd.DataFrame, trail: list) -> None:
    st.title("NetSage AI — Operations Dashboard")
    st.caption("Hybrid network diagnostics • deterministic checks + semantic reasoning + human oversight")
    render_kpis(df, trail)
    st.markdown("### Fleet Health")

    left, right = st.columns([1.2, 1])
    with left:
        counts = df["concept_tag"].map(category_from_tag).value_counts().rename_axis("Category").to_frame("Cases")
        st.bar_chart(counts)
    with right:
        sev = df["severity"].value_counts().rename_axis("Severity").to_frame("Cases")
        st.bar_chart(sev)

    st.markdown("### Recent Incidents")
    recent = df[["case_id", "concept_tag", "severity"]].copy()
    recent["Category"] = recent["concept_tag"].map(category_from_tag)
    recent["Status"] = recent["case_id"].map(lambda x: case_status(x, trail))
    recent = recent.rename(columns={"case_id": "Case ID", "concept_tag": "Fault Signature", "severity": "Severity"})
    st.dataframe(recent.head(10), use_container_width=True, hide_index=True)


def render_case_header(case_row: pd.Series) -> None:
    sev_icon = {"High": "🔴", "Medium": "🟠", "Low": "🟢"}.get(case_row["severity"], "⚪")
    st.title(f"{case_row['case_id']} · {case_row['concept_tag']}")
    st.markdown(
        f"**Severity:** {sev_icon} {case_row['severity']} &nbsp;&nbsp; | &nbsp;&nbsp; "
        f"**Expected OSI Layer:** {case_row['osi_layer']}"
    )
    st.markdown("### Symptom")
    st.info(case_row["symptom"])
    st.markdown("### Topology Context")
    st.write(case_row["topology_note"])
    with st.expander("🖥️ Captured CLI Output", expanded=True):
        st.code(case_row["show_outputs"], language="text")


def render_diagnostic_panel(report: engine.DiagnosticReport) -> None:
    st.markdown("### 🔍 Diagnostic Analysis")
    det, llm = st.columns(2)
    with det:
        st.markdown("#### ⚙️ Deterministic Rule Checker")
        d = report.deterministic
        if d["errors_detected"]:
            st.error(f"{len(d['matched_rules'])} deterministic rule(s) matched")
            for rule in d["matched_rules"]:
                with st.container(border=True):
                    st.markdown(f"**{rule['rule_id']}** — {rule['description']}")
                    st.caption(rule["osi_layer"])
                    for line in rule["matched_text"]:
                        st.code(line, language="text")
        else:
            st.info("No deterministic rule matched. Semantic review is required for this case.")
        st.caption(f"Checker recommendation: {d['suggested_action']}")

    with llm:
        st.markdown("#### 🧠 LLM Semantic Diagnosis")
        x = report.llm
        if x.get("_status") == "ok":
            icon = {"High": "🟢", "Medium": "🟠", "Low": "🔴"}.get(x["confidence"], "⚪")
            st.markdown(f"**Root Cause**  \n{x['root_cause']}")
            st.markdown(f"**OSI Layer:** {x['osi_layer']} &nbsp; **Confidence:** {icon} {x['confidence']}")
            st.markdown("**Evidence grounded in CLI:**")
            for ev in x["evidence"]:
                st.code(ev, language="text")
            st.markdown(f"**Next Diagnostic / Remediation Command:** `{x['next_command']}`")
        else:
            st.warning("LLM semantic diagnosis unavailable")
            st.caption(x.get("_error", "Unknown error"))

    st.markdown("### Signal Status")
    if report.llm.get("_status") != "ok":
        st.warning("⚠️ Deterministic-only mode — LLM result unavailable.")
    elif report.deterministic.get("errors_detected") and report.agreement:
        st.success("✅ Independent signals agree — deterministic evidence and LLM reasoning point to the same fault.")
    elif report.deterministic.get("errors_detected"):
        st.error("⚠️ Signals diverge — human review is strongly recommended before accepting remediation.")
    else:
        st.info("🧠 LLM semantic-only case — the deterministic checker did not have a matching signature.")


def render_evidence_summary(report: engine.DiagnosticReport) -> None:
    st.markdown("### 🧩 Explainable Diagnosis")
    llm = report.llm
    if llm.get("_status") != "ok":
        st.info("Explainable semantic output becomes available when the LLM is configured.")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Diagnostic Confidence", llm.get("confidence", "Low"))
    c2.metric("Evidence Items", len(llm.get("evidence", [])))
    c3.metric("Proposed Fix Steps", len(llm.get("fix_steps", [])))
    with st.container(border=True):
        st.markdown("**Why NetSage reached this conclusion**")
        st.write(llm.get("root_cause", "No root cause returned."))
        st.markdown("**Evidence chain**")
        for i, ev in enumerate(llm.get("evidence", []), 1):
            st.write(f"{i}. `{ev}`")


def render_timeline(report: engine.DiagnosticReport) -> None:
    st.markdown("### ⏱️ Diagnostic Workflow")
    steps = [
        ("1", "Evidence captured", "CLI output + topology + symptom loaded"),
        ("2", "Deterministic scan", f"{len(report.deterministic.get('matched_rules', []))} rule(s) matched"),
        ("3", "Semantic reasoning", "LLM diagnosis requested and schema-validated" if report.llm.get("_status") == "ok" else "LLM unavailable"),
        ("4", "Human review", "Operator must review proposed remediation"),
        ("5", "Audit trail", "Decision is recorded for accountability"),
    ]
    cols = st.columns(len(steps))
    for col, (num, title, detail) in zip(cols, steps):
        with col:
            st.markdown(f"### {num}")
            st.markdown(f"**{title}**")
            st.caption(detail)


def render_hitl_panel(report: engine.DiagnosticReport, case_row: pd.Series) -> None:
    st.markdown("### 🧑‍💻 Human-in-the-Loop Approval Gate")
    if report.final_confidence == "Low":
        st.warning("Low-confidence diagnosis: review evidence carefully before accepting any command.")

    fix_steps_text = "\n".join(report.unified_fix_steps)
    st.markdown("**Proposed Remediation**")
    st.code(fix_steps_text, language="text")

    edited_commands = st.text_area(
        "Review / edit proposed commands",
        value=fix_steps_text,
        height=150,
        key=f"edit_area_{case_row['case_id']}",
    )
    operator_note = st.text_input(
        "Operator note (recommended for edits/rejections)",
        key=f"note_{case_row['case_id']}",
    )

    c1, c2, c3 = st.columns(3)
    decision = None
    with c1:
        if st.button("✅ Approve & Record Fix", use_container_width=True, type="primary"):
            decision = "Approve & Record Fix"
    with c2:
        if st.button("✏️ Edit Commands", use_container_width=True):
            decision = "Edit Commands"
    with c3:
        if st.button("❌ Reject / False Positive", use_container_width=True):
            decision = "Reject / False Positive"

    if decision:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "case_id": case_row["case_id"],
            "decision": decision,
            "llm_confidence": report.llm.get("confidence", "Low"),
            "llm_root_cause": report.llm.get("root_cause", ""),
            "deterministic_errors_detected": report.deterministic["errors_detected"],
            "agreement": report.agreement,
            "deployed_commands": edited_commands.splitlines() if decision != "Reject / False Positive" else [],
            "operator_note": operator_note,
        }
        append_audit_trail(entry)
        append_audit_markdown(entry)
        st.success(f"Decision recorded for **{case_row['case_id']}**.")
        st.rerun()


def make_report(report: engine.DiagnosticReport, case_row: pd.Series) -> str:
    llm = report.llm
    evidence = "\n".join(f"- {x}" for x in llm.get("evidence", [])) or "- LLM evidence unavailable"
    fixes = "\n".join(f"{i}. {x}" for i, x in enumerate(report.unified_fix_steps, 1))
    return f"""NETSAGE AI — NETWORK DIAGNOSTIC REPORT\n{'=' * 48}\n\nCase ID: {case_row['case_id']}\nFault Signature: {case_row['concept_tag']}\nSeverity: {case_row['severity']}\nExpected OSI Layer: {case_row['osi_layer']}\n\nSYMPTOM\n{case_row['symptom']}\n\nROOT CAUSE\n{llm.get('root_cause', 'LLM diagnosis unavailable.')}\n\nCONFIDENCE\n{llm.get('confidence', 'Low')}\n\nEVIDENCE\n{evidence}\n\nNEXT COMMAND\n{llm.get('next_command', '')}\n\nRECOMMENDED REMEDIATION\n{fixes}\n\nSIGNAL STATUS\n{'AGREE' if report.agreement else 'DIVERGE / LLM-ONLY'}\n\nHITL POLICY\nHuman review is required before accepting remediation.\n"""


def render_incident_history(df: pd.DataFrame, trail: list) -> None:
    st.title("📋 Incident History")
    table = df[["case_id", "concept_tag", "severity", "osi_layer"]].copy()
    table["category"] = table["concept_tag"].map(category_from_tag)
    table["status"] = table["case_id"].map(lambda x: case_status(x, trail))
    table.columns = ["Case ID", "Fault Signature", "Severity", "OSI Layer", "Category", "Status"]
    search = st.text_input("Search cases", placeholder="e.g. VLAN, OSPF, NET-008")
    if search:
        mask = table.astype(str).apply(lambda col: col.str.contains(search, case=False, na=False)).any(axis=1)
        table = table[mask]
    st.dataframe(table, use_container_width=True, hide_index=True)


def render_analytics(df: pd.DataFrame, trail: list) -> None:
    st.title("📈 Network Analytics")
    render_kpis(df, trail)
    c1, c2 = st.columns(2)
    with c1:
        cats = df["concept_tag"].map(category_from_tag).value_counts().rename_axis("Fault Category").to_frame("Cases")
        st.markdown("#### Fault Category Breakdown")
        st.bar_chart(cats)
    with c2:
        sev = df["severity"].value_counts().rename_axis("Severity").to_frame("Cases")
        st.markdown("#### Severity Distribution")
        st.bar_chart(sev)

    if trail:
        tdf = pd.DataFrame(trail)
        st.markdown("#### Operator Decisions")
        decisions = tdf["decision"].value_counts().rename_axis("Decision").to_frame("Count")
        st.bar_chart(decisions)
    else:
        st.info("No live operator decisions yet. The baseline evaluation is documented in docs/model_audit_log.md.")


def render_topology(case_row: pd.Series) -> None:
    st.markdown("### 🗺️ Network Topology — Case Context")
    st.caption("Conceptual topology view for the selected troubleshooting scenario.")
    a, b, c = st.columns([1, 1, 1])
    with a:
        st.container(border=True).markdown("**🖥️ End Hosts**\n\nClient / Server\n\nTraffic originates here")
    with b:
        st.container(border=True).markdown("**🔀 Switch / Trunk**\n\n802.1Q / VLAN path\n\nLayer 2 forwarding")
    with c:
        st.container(border=True).markdown("**🛜 Router / L3 Gateway**\n\nSub-interface / routing\n\nLayer 3 decision point")
    st.markdown("#### Selected Case")
    st.info(f"**{case_row['case_id']}** — {case_row['symptom']}")
    st.markdown(f"**Topology note:** {case_row['topology_note']}")
    st.markdown(f"**Expected fault layer:** {case_row['osi_layer']}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    df = load_cases()
    trail = load_audit_trail()
    selected_case_id, page = render_sidebar(df, trail)
    case_row = df[df["case_id"] == selected_case_id].iloc[0]

    if page == "📊 Overview":
        render_overview(df, trail)

    elif page == "🔍 Diagnostics":
        st.markdown("## 🔍 Network Diagnostic Workspace")
        st.caption("Select a case, inspect the evidence, then run the hybrid diagnostic engine.")
        render_case_header(case_row)
        st.divider()
        run_key = f"report_{selected_case_id}"

        # Keep the diagnostic action explicit and reliable. The previous build
        # auto-ran on first page load, which made the button appear to do
        # nothing and could also wait on an unavailable LLM connection.
        st.info("Run the engine to analyze this case. The deterministic checker works even without an API key.")
        run_clicked = st.button("▶️ Run Diagnostic Engine", type="primary", use_container_width=True, key=f"run_{selected_case_id}")

        if run_clicked:
            with st.spinner("Running deterministic checks..."):
                try:
                    # Always run the local deterministic checker.
                    # Only call the remote LLM when an API key is actually configured.
                    import os
                    api_key = os.environ.get("ANTHROPIC_API_KEY")
                    st.session_state[run_key] = engine.run_diagnosis(
                        case_id=case_row["case_id"],
                        symptom=case_row["symptom"],
                        topology_note=case_row["topology_note"],
                        show_outputs=case_row["show_outputs"],
                        api_key=api_key,
                    )
                    st.success("Diagnostic engine completed successfully.")
                except Exception as exc:
                    st.error("The diagnostic engine encountered an error.")
                    st.exception(exc)
                    st.stop()

        report = st.session_state.get(run_key)
        if report is None:
            st.warning("No diagnosis has been run yet. Click **Run Diagnostic Engine** above.")
            st.stop()

        render_diagnostic_panel(report)
        render_evidence_summary(report)
        render_timeline(report)
        st.divider()
        render_hitl_panel(report, case_row)
        st.divider()
        st.download_button(
            "📄 Download Diagnostic Report",
            data=make_report(report, case_row),
            file_name=f"{case_row['case_id']}_diagnostic_report.txt",
            mime="text/plain",
            use_container_width=False,
        )

    elif page == "🗺️ Topology":
        render_topology(case_row)

    elif page == "📈 Analytics":
        render_analytics(df, trail)

    elif page == "📋 Incidents":
        render_incident_history(df, trail)


if __name__ == "__main__":
    main()
