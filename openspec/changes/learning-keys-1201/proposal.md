# learning-keys-1201 — the dispatch arm key records the executed arm

## Why

The learning keys disagree with execution: the recipe-arm sampler draws a
tool-chain recipe (recorded on the row as `recipe_id` with
`recipe_source: sampled`), while `q_cells.record_dispatch_observation`
builds the four-dim `arm_key` from the envelope's `context_recipe`
default (`facts_snapshot`) and the envelope tier, not the dispatch's
real tier. Execution and accounting address different cells, so credit
never reaches the executed arm. Two further gaps ride the same seam:

- a missing v2 action field silently serves a default, so the arm key hides
  envelope defects (the last silent back-fill of this face);
- `cost_t` has readers in the selection, planner and budget faces but no
  writer, so family cost priors can never learn from settled history;
- the settlement credit event reaching the event loop carries no credit
  or arm, so `ThompsonPolicy.observe` never receives a settlement
  observation.

Issue #1201 (P2) verified all four defects against the live data; the
closure-bench experiment pins them as A4, A5, A6 and A8.

## What Changes

- **`scripts/rlvr/q_cells.py`** — the dispatch observation's `arm_key` is
  built from the EFFECTIVE arm: the recipe view's executed arm id keys
  the recipe dim; the envelope's verification mode keys the verif dim;
  the dispatch's real tier keys the tier dim. Missing v2 action fields
  serve the schema default but mark the row `arm_defaulted` with one
  canonical warn. The settlement bank records `cost_t` on credited rows
  and emits a credit-bearing `settle.appended` receipt.
- **NEW `scripts/rlvr/settlement_feed.py`** — the settlement spend
  reader (dispatch usage, worker terminal status tokens/duration, step
  ledger wall time; absence is named, never fabricated) and the loop's
  credit-event carrier. Also hosts the effective-arm-dim resolver shared
  by the write face.
- **`scripts/rlvr/__init__.py`** — the package line for the new
  submodule (not in `__all__`: the only consumer is inside the package).
- **`tests/test_learning_keys_1201.py`** — the acceptance pins: sampled
  recipe == arm-key recipe, real tier == key tier, missing field is
  loud, credited rows carry `cost_t`, the family cost prior reaches
  `settled-median`, and the settlement event reaches the policy.
- **Superseded pins updated** — the action-space and credit-key tests
  now assert the effective-arm contract instead of the envelope-recipe
  literal.

## Non-goals

- No change to the claim-level DTS selection law (it consumes the family
  projection of the same key, pinned by the replay test).
- No new spend capture mechanism: the writer reads the usage surfaces
  that exist at settle and names the source; a workspace without one
  leaves `cost_t` absent.
- No change to the recipe-arm sampling policy or the fold admission.

## Acceptance

- `uv run pytest tests/test_learning_keys_1201.py` passes.
- The closure-bench report shows A4, A5, A6 and A8 PASS.
- `uv run python devkit/quality_gates.py 1 3 4 8 9 11 --quiet` passes.
- `openspec validate learning-keys-1201 --strict` passes.
