# Tasks — issue 1061, the credit-key factory

## 1. Premise re-verification (done before code)

- [x] Re-verify the attributed anchors on dev 09352e0b (the freeze merge
      moved them): the fold read is `q_cells.cell_posterior` :749-751; the
      write side is `record_dispatch_observation` :2305-2382 (task-open
      frozen signature + envelope-dim arm key); the learner read was
      `reconcile_declaration` :1182 (live snapshot hash, no arm context);
      ALL settlement bank faces already thread the matched row's arm_key —
      the gap is the LEDGER signals (`settle_round_credit`'s single
      `round_credit_signal`) and the triples join.
- [x] GitNexus impact on the four named symbols (from the main checkout,
      `-r`): `observe_settlement` LOW/0-impacted — a tool blind spot, grep
      confirms three live callers; `cell_posterior` LOW; `warm_pools`
      LOW/5; `sample_method_family` LOW/3. No HIGH/CRITICAL.

## 2. The factory + the settlement wire

- [x] `scripts/rlvr/credit_keys.py`: `DispatchRowKey`/`WarmExclusion`/
      `SettlementKeyWitness` strict models, `dispatch_row_key`,
      `key_signals`, `settlement_witness`, `learner_draw`.
- [x] `q_cells.task_open_signature` public face (the private alias kept).
- [x] `scalar.settle_round_credit`: the join, the two additive signals, the
      witness pair.
- [x] `triples`: the round/episode action columns read the new signals.

## 3. The learner read alignment

- [x] `reconcile_declaration(..., arm_context=None)`: frozen anchor +
      keyed pass-through.
- [x] compose `method_lead` draws at the task-open anchor.
- [x] `_sample_reconciliation` builds `arm_context` from the parsed
      envelope meta.

## 4. Warm honesty

- [x] `warm_row_exclusion_reason` (the ONE predicate) + `warm_pools`
      exclusions + `warm_exclusions` (named refusals).
- [x] `eval_matrix_runner`: `WARM_ADMISSIBLE_FLOOR = 4` (rationale
      inline), `_admissible_warm_rows` through the real read face,
      `warm_source_fault` refuses below the floor.
- [x] The two existence-only ws5 pins updated to the admissible contract
      (the issue declares the old pins the defect).

## 5. The lint guard

- [x] `_lint_key_consistency` in `row_schema_lint` (witness/signal
      carriage, signal shape checks, drop-safe on legacy rows).

## 6. Gates

- [x] RED evidence: `red-runs.md` + `green-suite-run1.txt` under the
      pipeline evidence dir (outside the tree).
- [x] 12 contract tests in `tests/test_credit_keys_1061.py`, red → green.
- [x] Ruff clean on every touched file; comment-hygiene ratchet tightened
      (`strategy_store.py` 15 → 14) and the new test file clean.
- [x] Manifest regenerated + verified (`deploy_manifest.py --write`
      then `--verify`, 670 entries).
- [x] `openspec validate issue-1061-credit-keys --strict` rc 0.
