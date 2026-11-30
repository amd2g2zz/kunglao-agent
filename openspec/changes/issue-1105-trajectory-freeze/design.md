# issue-1105-trajectory-freeze — design

## Context

Issue #1105 (owner ruling 2026-11-28) freezes the trajectory-credit
layer and restores the 2026-09-27 triples pin. The layer spans four
modules whose faces interleave with MECHANICAL bookkeeping the owner
explicitly kept: the step-record aggregation in `round_closure`'s
SubagentStop face, the settle->update->decide sync barrier, and the
dispatch transaction in `claims_store`. The design question was where
to cut so the credit dies and the mechanics live.

## Goals / Non-Goals

- Goals: zero production transition rows / rollout returns / step
  credits / mission episodes from the frozen faces; explicit refusal
  behavior pinned by tests; Gate 8 binding green with an empty
  baseline; mechanical bookkeeping byte-compatible.
- Non-Goals: deleting the frozen bodies (cut power, not delete code);
  rewriting the live-wire plan premises (separately tracked in #1105);
  touching the triples producer or the selection layer.

## Decisions

### D1 — record_launch stays; append_transition freezes

Measured evidence forced the split of the "append_transition /
record_launch production chain" named by the slice:

- `claims_store.commit_dispatch` treats a stash-step failure as
  `step-stash-failed` and rolls the whole dispatch transaction back
  (scripts/claims_store.py:663-683) — a refusing record_launch makes
  dispatch impossible.
- `settle_step`'s step-record/2 row maps claim_ref/attempt_id/ts/
  branch_budget from the launch stash via `pending_step` — a dead
  stash write kills the mechanical aggregation the owner's red line
  protects.

So the stash write stays (barrier subject + settle mapping), the
trajectory close freezes, and the stash's trajectory columns
(phi/a/s/propensity) become unconsumed dead weight (byte-identical,
harmless).

### D2 — refusal posture per module (most consistent with each face)

- `incremental_reward.append_transition`: None + ONE warn (the
  module's own refusal precedent 1-F1/1-F2/1-F3). A refusal consumes
  nothing — the stash is left intact; ownership of the stash lifecycle
  moves to the mechanical settle face.
- `l1_value.record_terminal_return`: `{"recorded": False,
  "reason": "frozen"}` (the face's existing refuse structure).
- `step_grain.settle_step` legs: the transition leg returns None +
  ONE warn and the mechanical face consumes the stash (the barrier
  must lift at the settle — otherwise every post-first dispatch waits
  out the STEP_SETTLE_TTL fail-open); the credit leg refuses scoring
  AND banking with ONE warn, keeping the evidence window (the derived
  belief leg reads it) and passing the honest gap (None) to the
  crystallize leg, which already handles `no-credit`.
- `episode_settle.settle_mission`: raises `MissionSettleFrozen` before
  any register read — the module's Standard-11 posture (zero telemetry
  points, refusals raise to the caller).

### D3 — frozen bodies preserved verbatim

`_frozen_append_transition` / `_frozen_record_terminal_return` /
`_frozen_settle_mission` hold the original bodies byte-for-byte,
never called — the #861 retirement shape (code stays, reachability
gone). Call-site cuts carry a `#1105` comment naming the ruling; the
`ir` imports die where the last caller went (prediction_ledger,
settlement_scorer).

### D4 — e2e replay harness follows the freeze

`checkpoints.py` produced transitions through the same frozen faces;
the harness's trajectory production is cut too (the #539 PR-1 block,
the verify launch/settle chain). The dispatch record_launch stays: the
attempt_id feeds DispatchRequest and the stash is the mechanical
barrier subject. `settle_matching` keeps calling prediction_ledger —
the cut lives inside the ledger module, so callers need no edits.

## Risks / Trade-offs

- The l1 fold starves (no new terminal observations) — intended: the
  value cells keep folding existing history for the selection layer.
- Crystallize broadcasts stop (their credit gate never opens) —
  intended: broadcasts were credit-gated by design.
- `DEPRECATED = True` on modules that keep living faces
  (step_grain, l1_value) overstates the retirement in the registry;
  accepted because the gate's detection (stem imports) has no live
  matches and the module docstrings scope the freeze precisely.

## Migration Plan

No data migration: the frozen ledgers keep their historical rows and
stay readable through the unchanged read faces. The refusal lands with
its tests; legacy tests that pinned the frozen behavior are updated in
the same change.

## Open Questions

- None for this change. The group-relative comparison question in
  #1105 is owner-held and does not affect the freeze mechanics.
