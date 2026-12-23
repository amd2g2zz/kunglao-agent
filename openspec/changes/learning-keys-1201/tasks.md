# learning-keys-1201 — tasks

## 1. Effective arm key

- [x] 1.1 `q_cells.record_dispatch_observation` keys the recipe dim with
  the executed recipe arm id (sampled or declared), falling back to the
  envelope context recipe only for the none gap.
- [x] 1.2 The arm key's tier dim is the dispatch's real tier (receipt),
  with the envelope tier as fallback; the verif dim is the envelope's
  effective verification mode.
- [x] 1.3 `scripts/rlvr/settlement_feed.py` hosts the effective-dim
  resolver (`effective_arm_dims`) so the dispatch face stays within its
  structure budget.
- [x] 1.4 `scripts/rlvr/__init__.py` carries the package line (not in
  `__all__`; the consumer is inside the package).

## 2. Loud missing v2 fields

- [x] 2.1 A defaulted arm dim marks the row `arm_defaulted: true`.
- [x] 2.2 One canonical warn names the defaulted dims.
- [x] 2.3 The silent v1 back-fill defaults are deleted from the dispatch
  observation face.

## 3. Cost writer

- [x] 3.1 `settle_cost` reads dispatch usage, worker terminal status
  (`tokens:`/`duration_s:`), and step-ledger wall time, in that order.
- [x] 3.2 `observe_settlement` and `_bank_matched` write `cost_t` +
  `cost_source` on credited rows (finite, non-negative, 6 dp).
- [x] 3.3 Absent spend leaves the columns absent with one canonical warn;
  an explicit caller cost is the fixture override (`source: caller`).
- [x] 3.4 With two settled rounds, `family_cost_prior` reports
  `settled-median`.

## 4. Policy observation feed

- [x] 4.1 A successful terminal bank emits a credit-bearing
  `settle.appended` receipt (quiet without an event-loop document).
- [x] 4.2 The loop's `_observation_of` consumes the receipt unchanged;
  `ThompsonPolicy.observe` moves the posterior.

## 5. Tests and verification

- [x] 5.1 `tests/test_learning_keys_1201.py` covers A4/A5/A6/A8 and the
  selection/bank key-space replay.
- [x] 5.2 Superseded pins updated (action-space dual-write, credit-key
  fixtures) to the effective-arm contract.
- [x] 5.3 Targeted suites green; closure bench shows A4/A5/A6/A8 PASS.
- [x] 5.4 `devkit/quality_gates.py 1 3 4 8 9 11 --quiet` ALL-PASS.
- [x] 5.5 `openspec validate learning-keys-1201 --strict` passes.
