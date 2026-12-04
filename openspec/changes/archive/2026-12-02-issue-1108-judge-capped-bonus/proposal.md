# Proposal: issue-1108-judge-capped-bonus — script-primary reward + judge capped bonus

## Why

The reward paradigm ruling was REVISED the same day it was first made: the
issue body records "LLM-as-judge leads + scripts auxiliary"; the plan's
decisions entries supersede it — reward stays SCRIPT-PRIMARY (the ladder,
the step credit, the rails untouched), and the LLM judge pays an EXTRA
bonus only: capped, non-negative, mechanically fenced on three tests
(delta vs the already-banked evidence, direction judged over mission
context, truth via the citation wall). The measured defect the bonus
targets: a judge-led reward drifted off environment-anchored progress,
while pure-script credit under-pays genuinely new strategic information
(the exact call site + the full protocol algorithm). The saturation face
closes the loop: N consecutive zero-delta gradings mean the claim's
information is exhausted — the growth loop should mint a fresh claim, so
the face emits the signal (never mints itself).

## What Changes

- `scripts/rlvr/judge_bonus.py` (NEW) — the grading face: one frozen-model
  call per grading (the playbook_distill executor seam: stub-injectable,
  wall-capped, fail-closed — any fault banks nothing and warns once) over
  a `judge-bonus-verdict/1` doc the mechanical gate verifies:
  citation wall (fail-closed whole-doc refusal), mechanical novelty dedup
  (already-credited evidence ids force bonus 0), non-negative floor, cap
  clamp into the per-claim budget (scalar.ROUND_CREDIT_FULL, the value
  ladder's own full-credit face). The judge identity is required
  (maker-checker) and rides every row.
- `scripts/rlvr/q_cells.py` — the bank face: new `CREDIT_KIND_JUDGE_BONUS`
  + public `observe_judge_bonus` keyed on the dispatch's arm_key join;
  `banked_mass` skips judge_bonus rows (the terminal round-credit bank is
  never pre-empted by bonus mass); `step_credit_totals` INCLUDES them (the
  residual operand and the fold agree — the terminal lands on the ladder
  value exactly; bonus inside the cap cannot push the terminal past the
  oracle lock). Fold/coerce/EMA untouched (the default dense-observation
  path already admits the kind).
- `scripts/rlvr/consolidated_ledger.py` — telemetry schema registration for
  `judge-bonus-grading/1` (the saturation detector's only state) and
  `judge-bonus-saturated/1` (the growth loop's mint-claim trigger; the
  machine emits the signal only, never mints).
- Liveness fingerprint `judge-bonus-banked` registered
  (`devkit/liveness_fingerprints.json` + doc row) — the bonus bank face's
  real-run evidence.

## Non-goals

- No production wiring of the grading call into the stop hook — the faces
  + unit pins are this change's delivery; the mock-round acceptance runs
  later under the experimenter legs.
- No symmetric capped penalty from the judge (the non-negative ruling:
  negative signals stay script-owned; revisit only if mock-round data
  shows bad strategy cells not being avoided).
- The frozen trajectory layers stay frozen (no transitions/L1/Φ revival);
  the WP-R2 credit_keys module is not yet in dev, so the banking join rides
  the live q-cell credit_kind column and the arm_key the rows carry.
