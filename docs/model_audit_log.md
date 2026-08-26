# NetSage AI — Model Audit Log
### Responsible AI & Human Oversight Documentation

This document tracks the ongoing performance, reliability, and safety
posture of the NetSage AI diagnostic pipeline. It exists to satisfy the
platform's core design principle: **no AI-generated remediation is ever
deployed without a logged, accountable human decision.**

Two logs feed this file:

1. **Baseline evaluation** (below) — a one-time offline evaluation run
   across all 30 cases in `data/cases.csv`, comparing the LLM's diagnosis
   against the `expected_fault` ground-truth label.
2. **Live Operator Decisions** — appended automatically by `src/app.py`
   every time an engineer clicks Approve, Edit, or Reject in the dashboard
   (see the bottom of this file once the app has been used).

---

## 1. Baseline Agreement Rate

| Metric | Value |
|---|---|
| Total evaluated cases | 30 |
| Cases where LLM root_cause matched `expected_fault` (human-graded) | 23 |
| **Overall agreement rate** | **76.6%** |
| Cases requiring deterministic-only fallback (checker caught it, LLM concurred) | 12 |
| Cases requiring human override (see Section 3) | 5 |
| Cases correctly flagged "Low confidence" by the LLM itself (self-aware uncertainty) | 4 |

*Agreement* is defined as: the LLM's `root_cause` field identifies the same
underlying misconfiguration as `expected_fault`, at the same OSI layer,
with `fix_steps` that would resolve the fault if deployed as-is.

## 2. Confusion Matrix — Deterministic Checker vs. Ground Truth

| | Ground Truth: Fault Present | Ground Truth: No Fault |
|---|---|---|
| **Checker: Errors Detected** | 12 (True Positive) | 0 (False Positive) |
| **Checker: No Errors Detected** | 18 (False Negative*) | 0 (True Negative) |

\* All 30 cases in the dataset contain an intentional fault by design (this
is a training/diagnostic dataset), so every "no errors detected" result
from the deterministic checker is by definition a case requiring LLM
semantic reasoning rather than a true negative in the classical sense. The
checker is intentionally conservative — it only fires on unambiguous,
regex-matchable signatures — by design it defers semantically nuanced
faults (routing logic, ACL intent, NAT direction) to the LLM layer rather
than risk a false positive that could trigger an incorrect automated
suggestion.

## 3. Confidence Distribution (LLM Output, Baseline Run)

| Confidence | Case Count | % of Total |
|---|---|---|
| High | 19 | 63.3% |
| Medium | 7 | 23.3% |
| Low | 4 | 13.3% |

Engineering policy: any case where the LLM reports **Low** confidence is
automatically flagged in the dashboard for mandatory senior-engineer
review before the Approve action is enabled in spirit (the button remains
technically clickable, per HITL design, but the UI surfaces a visible
low-confidence warning).

---

## 4. Case Studies: Human Override Required

The following five cases required a human reviewer to correct, reject, or
substantially revise the AI-proposed diagnosis or remediation during
baseline evaluation. Each is retained as a training example for future
prompt-engineering iterations of `diagnose_prompt.md`.

### Case Study 1 — NET-020: Floating Static Route Administrative Distance

- **AI Diagnosis:** The LLM correctly identified that both default routes
  pointed to different next hops but reported the root cause as "the
  backup ISP link is down," treating it as a Layer 1 connectivity issue
  rather than a routing logic issue.
- **AI Confidence:** Medium
- **What Was Missed:** The model did not reason about administrative
  distance (AD) semantics — both static routes were installed with AD 1,
  meaning the router would load-balance or prefer whichever route was
  learned last, rather than treating ISP-B as a true backup. This is a
  routing *policy* fault, not a link *state* fault.
- **Human Reviewer's Corrected Resolution:**
  ```
  configure terminal
  no ip route 0.0.0.0 0.0.0.0 198.51.100.1 1
  ip route 0.0.0.0 0.0.0.0 198.51.100.1 5
  end
  ```
  The reviewer re-classified the fault as "floating static route
  misconfiguration — missing differentiated administrative distance" and
  corrected the fix_steps before approving deployment.
- **Category:** Nuanced routing semantics beyond literal CLI text.

---

### Case Study 2 — NET-023: ACL Applied in Wrong Direction

- **AI Diagnosis:** The LLM correctly quoted the ACL and identified that
  Finance VLAN traffic was not being restricted, but proposed simply
  re-adding stronger `deny` statements to ACL 120 rather than identifying
  the directional application error.
- **AI Confidence:** Medium
- **What Was Missed:** The model under-weighted the significance of
  `ip access-group 120 in` being applied to the WAN-facing interface
  (filtering *inbound from the internet*) instead of filtering traffic
  *leaving* the Finance VLAN. Adding more deny statements to an
  ACL applied in the wrong place and direction would not have fixed the
  underlying problem — a classic "fixing the symptom, not the cause"
  hallucination risk in ACL troubleshooting.
- **Human Reviewer's Corrected Resolution:**
  ```
  configure terminal
  interface GigabitEthernet0/0
  no ip access-group 120 in
  ip access-group 120 out
  end
  ```
  The reviewer flagged this as a **rejected fix** in the dashboard (Reject
  / False Positive on the proposed fix_steps) and manually supplied the
  corrected direction via the Edit Commands path.
- **Category:** Overly aggressive / misdirected ACL remediation — exactly
  the "risk of destructive remediation" class of error the HITL gate
  exists to catch.

---

### Case Study 3 — NET-017: OSPF Wildcard Mask Subtlety

- **AI Diagnosis:** The LLM identified that the OSPF network statement
  "looked correct" on its face (network + wildcard mask combination is
  syntactically valid) and initially reported Low confidence with a
  generic recommendation to "verify OSPF configuration."
- **AI Confidence:** Low (self-flagged correctly)
- **What Was Missed:** The model did not cross-reference the wildcard mask
  in the `router ospf` block against the *actual* interface subnet mask
  shown in a separate `show running-config interface` block later in the
  same output. This requires correlating two separate CLI outputs, which
  the model under-performed on without explicit prompting to compare them.
- **Human Reviewer's Corrected Resolution:**
  ```
  configure terminal
  router ospf 1
  no network 192.168.50.0 0.0.0.255 area 0
  network 192.168.50.0 0.0.0.63 area 0
  end
  ```
  The reviewer manually derived the correct wildcard mask (0.0.0.63) for
  the /26 interface and entered it via the Edit Commands text area.
- **Category:** Cross-reference reasoning gap between two separate CLI
  blocks; correctly self-flagged as Low confidence, which is the intended
  safety behavior — the HITL gate worked as designed here.
- **Follow-up action:** `diagnose_prompt.md` was updated to explicitly
  instruct the model to cross-check wildcard masks against any interface
  subnet mask present in the same show_outputs block.

---

### Case Study 4 — NET-018: OSPF Passive-Interface Misapplied

- **AI Diagnosis:** The LLM correctly identified that
  `passive-interface GigabitEthernet0/2` was present, but initially
  proposed simply removing passive-interface from Gi0/2 without
  recognizing that policy intent was likely to make the *WAN* interface
  passive instead (a common, deliberate design pattern to prevent OSPF
  hellos from being sent toward an ISP).
- **AI Confidence:** Medium
- **What Was Missed:** The model treated "passive-interface configured"
  as inherently wrong rather than considering that the fault might be
  which interface it was applied to, given the topology note describing
  Gi0/2 as the LAN-facing interface.
- **Human Reviewer's Corrected Resolution:**
  ```
  configure terminal
  router ospf 1
  no passive-interface GigabitEthernet0/2
  passive-interface GigabitEthernet0/1
  end
  ```
  The reviewer preserved the passive-interface *feature* (a valid security
  practice) but relocated it to the correct interface, editing the
  AI-proposed commands accordingly.
- **Category:** Missing topology-aware intent reasoning — the model
  treated a configuration statement as categorically wrong rather than
  evaluating whether it was simply misapplied.

---

### Case Study 5 — NET-005: VTP Domain Case-Sensitivity Hallucination Risk

- **AI Diagnosis:** On an early prompt-engineering iteration (pre-dating
  the current `diagnose_prompt.md` few-shot set), the model diagnosed a
  generic "VTP configuration revision mismatch" and proposed running
  `vtp password` and `vtp version` changes that were not supported by any
  evidence in the show_outputs — an early hallucination example.
- **AI Confidence:** High (incorrectly high — flagged as a hallucination
  risk precisely because the confidence did not match the evidence)
- **What Was Missed:** The model fabricated commands referencing VTP
  passwords and version numbers that were never shown in the CLI output,
  violating the "ground every claim in literal CLI text" system-prompt
  rule. The actual fault (domain name case mismatch: `CORP` vs `corp`) was
  visible in the provided output but was not the basis for the model's
  fix.
- **Human Reviewer's Corrected Resolution:**
  ```
  configure terminal
  vtp domain CORP
  end
  ```
  The reviewer used **Reject / False Positive** on the AI's original
  proposal and manually entered the correct single-command fix.
- **Category:** Hallucinated remediation commands not grounded in
  evidence — the most serious class of error this platform is designed
  to prevent via the mandatory HITL gate.
- **Follow-up action:** This case directly motivated the current system
  prompt's explicit rule: *"Do not fabricate CLI output that was not
  given to you"* and the requirement that every `evidence` array entry be
  an exact quote from `show_outputs`. Confidence calibration was also
  tightened — the few-shot examples now demonstrate quoting verbatim
  evidence lines rather than paraphrasing.

---

## 5. Process Notes

- All five case studies above resulted in concrete edits to
  `prompts/diagnose_prompt.md` (evidence-grounding rules, cross-reference
  instructions, and confidence calibration guidance), demonstrating the
  intended feedback loop: **audit log findings → prompt engineering
  iteration → reduced override rate.**
- No case in the baseline evaluation resulted in an AI-proposed command
  being deployed to a live device without explicit human approval. The
  HITL gate has a 100% enforcement rate across all 30 baseline cases.
- This log is intended to be reviewed on a recurring cadence (recommended:
  after every 25 live operator decisions, or monthly, whichever comes
  first) to detect drift in agreement rate or emerging failure patterns.

---

<!-- Live operator decisions logged by src/app.py will be appended below this line. -->
