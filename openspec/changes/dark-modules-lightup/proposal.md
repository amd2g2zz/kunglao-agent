## Why

The four analysis-critical rlvr modules — settlement_scorer (the blind
settlement scorer), rollout_timer (budget/timeout), pool_scheduler
(dispatch slot policy) and triples (the (s, a, r) learning read view) —
import no logging: a settlement refused, a rollout killed at budget, a
dispatch refused a slot, and a join miss that empties a_arm were all
silent. Diagnosing them meant re-running code with print statements.

## What Changes

- One registered emit face per decision point, additive only:
  - settlement_scorer.settle_blind leaves one `settlement_ruled` row per
    ruling (settled or refused) carrying the verdict tier, the
    deterministic rail states and the settler identity; a refusal names
    WHICH rail stopped it.
  - rollout_timer arm / fire / cancel leave `rollout_budget_armed` /
    `rollout_budget_expired` / `rollout_budget_canceled` rows carrying
    the claim and the remaining budget.
  - pool_scheduler.select_batch accepts an optional workspace and leaves
    one `slot_decision` row per call (granted / occupied / queued +
    per-task refusal reasons); without a workspace it stays the pure
    selection.
  - triples.extract leaves one `triples_regenerated` row per regen with
    the extracted row count and drop counts per drop reason.
- All rows ride the controlled emit vocabulary (six new EMIT_ACTIONS
  words, registered in the same change) and the fail-open envelope: a
  logging failure never changes a score, a timer state, a slot decision,
  or the triples CSV.
- Liveness fingerprints for the new faces (devkit/liveness_fingerprints.json
  + devkit/docs/liveness_fingerprints.md).
