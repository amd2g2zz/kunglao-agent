# issue 1061 + 1088 — the single-point credit-key factory (WP-R2)

## Why

One entity (the dispatch/rollout) carried a different learning key on every
face, so settled reward could not be attributed to the cell it belongs to:

- The settlement ledger signals carried NO key: `scalar.settle_round_credit`
  wrote one `round_credit_signal` and nothing else, the triples extractor's
  action columns joined a telemetry file by claim id (which misses whenever
  the dispatch id is not a claim id) and hard-coded `a_choices` empty —
  `runs/triples.csv` read `a_arm`/`a_choices` empty on every real-shape
  workspace (the adopted method families never get a real observation row,
  so the sampler stays capped).
- The learner read keyed its cells at a live snapshot hash while the bank
  keyed its rows at the task-open frozen signature and a 4/5-dim arm key —
  the draw could never hit the cell the bank wrote (the misalignment that
  made retrieval noise).
- The warm store counted rows the fold itself refuses (unkeyed, censored,
  attribution-inconsistent) as warm value, and the eval matrix's warm-source
  refusal predicate checked file EXISTENCE only — a store of unadmissible
  rows launched a cold arm labelled warm and read as learning value.

## What Changes

- New module `scripts/rlvr/credit_keys.py` — the ONE join face
  (`dispatch_row_key`), the ledger signal builders (`key_signals`), the
  settlement witness (`settlement_witness`), and the production sampler
  entry (`learner_draw`, keyed at the task-open frozen signature). Contract
  shapes are pydantic strict models (`strict=True, extra="forbid"`).
- `scalar.settle_round_credit` joins the dispatch row and rides the key on
  the ledger row: an `arm_key` + `method_choices` signal, plus the explicit
  `arm_key`/`arm_key_none_reason` witness pair in the settlement doc. A
  missed join is the explicit none-witness, never a fabricated key.
- `triples` reads the new signals first (the strategy-log join stays the
  fallback) — the round triples' action columns carry the dispatch row's
  key and the sampler's choice set.
- The learner read (`strategy_store.reconcile_declaration`, compose's
  `method_lead`) draws at `q_cells.task_open_signature` — the SAME freeze
  face the dispatch write side keys with — and accepts the envelope's
  `arm_context` so the propensity lands on the keyed cell.
- `warm_pools` excludes unattributable rows and names every refusal
  (`warm_exclusions`); the eval matrix's `warm_source_fault` counts
  ADMISSIBLE rows through the child's own read face and refuses below
  `WARM_ADMISSIBLE_FLOOR`.
- `ledger.row_schema_lint` refuses a settlement whose dispatch carried a
  key (the witness) the signals dropped or mismatched.

## Impact

- Specs: `credit-keys` (new capability delta).
- Code: `scripts/rlvr/{credit_keys,q_cells,scalar,strategy_store,triples,ledger,compose,__init__}.py`,
  `scripts/eval_matrix_runner.py`, `hooks/worker_budget_sinks.py`.
- Behavior change class (relay README): developed and reviewed, merged when
  the wave permits; the draw's cell read moves from live-sig/bare-family to
  frozen-sig/keyed — the intended fix.
