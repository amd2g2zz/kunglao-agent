# Tasks

## 1. Anchors (verify before writing)

- [x] 1.1 Inspect `q_cells.task_open_signature`: record exactly which state dimensions it hashes, in the handoff.
- [x] 1.2 Inventory the slice inputs on this tree: facts attach point (claim refs in facts/ frontmatter), claim_deps readiness, experience-ledger outcome fields (claim, family, outcome, dispatch id), strategy_store posterior face, budget/in-flight (analysis_state + rollout relay). Record file:line for each.

## 2. O(c) slice construction (RED first)

- [x] 2.1 RED: `scripts/rlvr/decision_context.py` — tests pinning a constructed slice for a synthetic workspace: hypothesis + evidence strength (verified facts only), dependency closure readiness (ready / blocked-by list), negative knowledge (prior attempts per (claim, family): most recent N + counts, read from the experience ledger), posterior at the anchor (from strategy_store), budget/in-flight. Bounded sizes asserted.
- [x] 2.2 GREEN: implement the module; no second store — every field read-through; invalid names refuse loudly.

## 3. decide_chain integration

- [x] 3.1 RED: `decide_chain` records the slice on the chain decision (plan detail carries the bounded slice) and the dispatch context block exposes it.
- [x] 3.2 GREEN: implement; the decision prompt/executor output names the slice fields.

## 4. Anchor dimension table

- [x] 4.1 RED: a test pinning the documented dimension list against `task_open_signature`'s actual inputs (signature changes when a dimension changes).
- [x] 4.2 GREEN: the dimension table documented in the module (and the openspec design); the pin green.

## 5. Integration

- [x] 5.1 Suites: slice tests + `tests/test_event_loop.py` + `tests/test_rollout_chain.py` + strategy_store/q_cells suites + ledger suites, serial `-n 1`; record counts.
- [x] 5.2 `deploy_manifest.py --write` + `--verify`; lint trio; `openspec validate decision-context-slice`.

## Workflow follow-up

- CHANGELOG bullet at the next cut; archive after merge.
