# Tasks

## 1. RED

- [x] 1.1 Add a failing test in `tests/test_plan_drift_unverified.py`: a workspace with the three init scaffold claims (`status: PROVEN`, `claim_class: scaffold`, no `runs/verify-redteam-*`) and a plan/register in place reports **no** drift and exits 0. Show the current failure (3 × UNVERIFIED_EVIDENCE, exit 2).
- [x] 1.2 Add the guard case in the same module: a non-scaffold claim with `status: PROVEN` and no corroborated verifier dispatch still reports `UNVERIFIED_EVIDENCE` (the #241 guarantee). Confirm it fails for the right reason and cannot pass vacuously.

## 2. GREEN

- [x] 2.1 In `scripts/plan_drift_detector.py`, skip `claim_class == "scaffold"` (case-insensitive) inside the `UNVERIFIED_EVIDENCE` loop before the two evidence checks. Re-run 1.1 and 1.2: both green.
- [x] 2.2 Sweep every `UNVERIFIED_CHECK_STATUSES` consumer (`git grep -n "UNVERIFIED_CHECK_STATUSES|UNVERIFIED_EVIDENCE" -- scripts/ hooks/`) and record in the handoff whether any other site needs the same exemption or `check_auto` remapping adjustment.

## 3. Verification and registration

- [x] 3.1 Run the plan-drift suites (`tests/test_plan_drift_*.py`) plus `tests/test_convergence_check*.py` serially (`-n 1`); record counts.
- [x] 3.2 Run `uv run python scripts/deploy_manifest.py --write` and `--verify`; record the entry count.
- [x] 3.3 Update the handoff with: spec requirement ↔ test name, RED → GREEN excerpts, the sweep result, and any site deliberately left unchanged with the reason.

## Workflow follow-up

- Add a CHANGELOG bullet at the next release cut.
- Archive after merge.
