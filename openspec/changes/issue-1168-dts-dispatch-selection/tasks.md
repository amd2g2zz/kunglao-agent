# issue-1168-dts-dispatch-selection — tasks

## 1. RED

- [ ] 1.1 Write `tests/test_dts_dispatch_selection_1168.py`: the
  flat-tie exploration matrix, the failure-mass draw, the cost prior
  (family table + settled median), the replay pin, the selection
  receipt, the two feeder paths, and the within-task anchor filter.
- [ ] 1.2 Capture the red run (the module and the feeder do not exist).

## 2. GREEN — the selection law

- [ ] 2.1 `scripts/rlvr/dispatch_selection.py`: `dispatchable_claims`,
  `claim_cell_mass`, `family_cost_prior`, `valuation_factors`,
  `select_claims` (Beta draw per claim, value/cost argmax, seeded
  determinism, `dispatch-selection/1` receipt).
- [ ] 2.2 `scripts/rlvr/__init__.py`: the package line and `__all__`
  entry.

## 3. GREEN — the chain decision

- [ ] 3.1 `event_loop.chain_decision`: replace the register-head pick
  with `select_claims`, add the optional session seed, attach the
  receipt to the decision-context slice.
- [ ] 3.2 `event_loop.decide_chain`: thread the optional seed.
- [ ] 3.3 `decide_face.decide_once`: pass `--seed` into the chain
  decision.

## 4. GREEN — the feeder

- [ ] 4.1 `rlvr.priors.ensure_intake_prior`: the write-once production
  feeder.
- [ ] 4.2 `intake_draft._confirm_task_spec`: seed after the task_spec
  merge.
- [ ] 4.3 `pq_claims.seed_from_task_spec`: seed on the loop seam.

## 5. Verification

- [ ] 5.1 Targeted suites: event_loop, decide, q_cells/strategy_store,
  priors/intake, l1 faces, the new suite.
- [ ] 5.2 `devkit/quality_gates.py 1 3 4 8 9 --quiet`;
  `devkit/wiring_gate.py check --base origin/dev`;
  `scripts/deploy_manifest.py --write` LAST then `--verify`.
- [ ] 5.3 `openspec validate issue-1168-dts-dispatch-selection
  --strict`; ruff; staged whitespace check.
