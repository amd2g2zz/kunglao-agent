# Proposal: plan-drift-scaffold-exempt — the detector stops flagging init's scaffold seeds

## Why

`kunglao-init` closes its three structural seed claims at the success point as
`status: PROVEN, claim_class: scaffold` (`scripts/kunglao-init.py:853-879`): init
verified each identity fact by construction, and leaving them OPEN made the
statusline lie "analyzing" forever on an idle workspace.

`scripts/plan_drift_detector.py:1112-1136` (class `UNVERIFIED_EVIDENCE`, #241)
checks only the status (`UNVERIFIED_CHECK_STATUSES = {"PROVEN"}`, `:103`) and
requires a hook-attributed verifier dispatch. A freshly initialized workspace
has none, so all three seeds drift: `check()` exits 2 at the 3-drift HARD_PAUSE
threshold and `check_auto()` (`:1172`) remaps to 2 = BLOCKED for the dispatch
gate. Plan drift is reported before any real claim exists.

The rest of the code already distinguishes scaffold claims:
`scripts/convergence_check.py:556`, `scripts/register_proven_gate.py:428-430`,
and `scripts/rollup.py:172`. The drift detector is the missing site.

## What Changes

- In the `UNVERIFIED_EVIDENCE` loop, skip claims whose `claim_class` is
  `scaffold` (case-insensitive) before the two evidence checks, matching
  `convergence_check.py:556`.
- Add a RED/GREEN test: an init-shaped register (three PROVEN scaffold claims,
  no runs) reports no drift; a genuine non-scaffold PROVEN claim without a
  verifier dispatch still reports `UNVERIFIED_EVIDENCE`.
- Sweep the other `UNVERIFIED_CHECK_STATUSES` consumers for the same missing
  exemption instead of fixing only this site.
- Regenerate the deploy manifest (the detector's content changes).

## Capabilities

### New Capabilities

- `plan-drift-detection`: the drift classes the detector reports, and the
  exemption rule that keeps init's construction-verified scaffold claims out of
  the evidence-verification class.

### Modified Capabilities

- (none)

## Impact

- `scripts/plan_drift_detector.py` — scaffold exemption in the
  `UNVERIFIED_EVIDENCE` loop.
- `tests/test_plan_drift_unverified.py` — the RED/GREEN cases.
- `deploy-manifest.yaml` — regenerated content pin.
