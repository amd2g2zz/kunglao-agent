# issue-1105-trajectory-freeze — freeze the trajectory-credit layer

## Why

Owner ruling 2026-11-28 (issue #1105): this repo follows the
**training-free RL route** — frozen model; learning happens in the
selection layer (priors over (action, parameters)) and in
experience-library curation; reward is one polarity-bearing scalar per
decision. The trajectory-credit layer (transition recording, rollout
return, step-grain credit legs, mission A1 episode settlement) is a
different paradigm and is FROZEN. The ruling restores the 2026-09-27
triples pin (scripts/rlvr/triples.py header: learning samples are
triples (s, a, r) — no next-state/transition column, no bootstrap, no
critic); the "owner ruling" cited by #539 (2026-10-06) to authorize
transition recording has unverifiable provenance (authored by the
repo's own agent account, no owner-written record).

Freeze = cut power, not delete code: the frozen faces refuse service
explicitly, the frozen bodies stay reviewable verbatim, and the
mechanical step-record bookkeeping is unaffected.

## What Changes

- Four frozen faces get explicit refusals:
  - `rlvr/incremental_reward.py` `append_transition` — None + ONE warn
    (the module's fail-open telemetry posture, 1-F1/1-F2/1-F3
    precedent); no row, the launch stash left intact. The frozen body
    is preserved verbatim as `_frozen_append_transition`.
  - `rlvr/l1_value.py` `record_terminal_return` —
    `{"recorded": False, "reason": "frozen"}` (the face's own refuse
    structure); no observation row. Body preserved as
    `_frozen_record_terminal_return`.
  - `rlvr/step_grain.py` `settle_step` credit/transition legs — no
    step credit scored or banked (eval face included), no transition
    row closed; the MECHANICAL settle keeps running (step-record/2 row
    with its claim_ref mapping, stash lifecycle, attributed-waste
    pricing, barrier). The mechanical face consumes the dispatch
    launch stash itself (the consume was append_transition's side
    effect) so the settle->update->decide barrier lifts at the settle
    exactly as before.
  - `rlvr/episode_settle.py` `settle_mission` — raises
    `MissionSettleFrozen` before any register read (the module's
    Standard-11 loud posture). Body preserved as
    `_frozen_settle_mission`.
- Production call sites cut (any live caller of a frozen face is a
  Gate 8 violation):
  - `scalar._bank_l1_rollout_return` no longer calls
    record_terminal_return (no-op face; first-settlement tick shape
    and the repair no-refire pin unchanged).
  - `prediction_ledger.settle` writes its ledger history row only —
    the launch stash + transition close (and the ir import) are cut.
  - `settlement_scorer.record_settler_cost` returns None (the ir
    import is cut); `settle_blind` receipt shape unchanged
    (`settler_cost: None`).
  - `e2e/checkpoints.py`: the #539 PR-1 transition production block is
    cut (t_row None; phi_delta honest gap); the verify
    launch/settle chain is cut (its only consumer was the frozen
    verify settle); the dispatch record_launch stays (mechanical
    barrier subject + attempt ids).
- The four modules carry `DEPRECATED = True` — the mechanical registry
  input the retirement gate reads (scripts/retirement_gate.py via
  devkit/governance_binding.py).
- Mechanical faces stay live and unaffected: `record_launch` (the
  dispatch-launch stash write — barrier subject and settle claim
  mapping; its phi/a/s/propensity columns lose their consumer but stay
  byte-identical), pending_step/barrier_verdict, attributed-waste
  pricing, dispatch counters, cancel_step_open, the step-record
  aggregation, and the read faces (potential / incremental_reward /
  verify_credit / read_transitions / the l1 fold).
- Tests: `tests/test_trajectory_freeze_1105.py` pins the four
  refusals, the mechanical survival (step-record row, barrier, waste
  pricing, stash write), and the DEPRECATED registry; the legacy tests
  that pinned the frozen faces' old behavior are updated to the freeze
  (updated, not deleted).

## Capabilities

### New Capabilities

- `trajectory-freeze`: the trajectory-credit layer refuses service
  explicitly at its four faces while the mechanical step-record
  bookkeeping and the read faces stay live; the retirement registry
  marks the four modules and the Gate 8 binding flags any live caller.

### Modified Capabilities

- None. No schema, shipped-asset, or liveness change: the frozen
  ledger keeps its historical rows, no new rows are produced, and the
  dispatch path is unchanged (the stash step of commit_dispatch still
  succeeds).

## Impact

- Files: `scripts/rlvr/incremental_reward.py`, `scripts/rlvr/l1_value.py`,
  `scripts/rlvr/step_grain.py`, `scripts/rlvr/episode_settle.py`,
  `scripts/rlvr/scalar.py`, `scripts/rlvr/prediction_ledger.py`,
  `scripts/rlvr/settlement_scorer.py`, `scripts/e2e/checkpoints.py`,
  `hooks/round_closure.py` (docstrings), ~23 test files (updated to the
  freeze), and this change directory.
- Acceptance: `uv run python devkit/governance_binding.py` all green
  (any finding = violation; the baseline ratchet stays empty);
  `uv run pytest -q` green; frozen-surface call sites at zero in
  production (GitNexus detect_changes cross-check); openspec
  `--strict` passes.
- Owner ruling recorded 2026-11-28 in issue #1105; the live-wire plan
  (.claude/PRPs/plans/learning-loop-live-wire.plan.md) P2-P4 premises
  are invalidated by the freeze and must be rewritten separately
  (tracked in #1105).
- Behaviour-change class: developed and reviewed, merge waits for the
  baseline campaign K1 per the plan's protocol.md.
