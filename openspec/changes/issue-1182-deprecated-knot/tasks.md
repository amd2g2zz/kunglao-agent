# issue-1182-deprecated-knot — tasks

## 1. Evidence and decisions

- [x] 1.1 Read each retired module's docstring, the two README rows, and
  the deprecation history (the freeze ruling is the common origin).
- [x] 1.2 Trace every importer under every tracked Python home
  (`scripts/`, `hooks/`, `experiments/`, `tests/`); classify each use
  as live-mechanical, frozen-face, or dead path. Lesson recorded: the
  first pass missed `experiments/`, which is tracked and test-executed.

## 2. RED

- [x] 2.1 Write `tests/test_launch_stash_1182.py`, `test_transition_ledger_1182.py`,
  `test_l1_cells_1182.py`, and `test_step_settle_1182.py`; run them
  against the missing successors (collect errors = RED).
- [x] 2.2 Write the recursive-gate fixtures in
  `tests/test_retirement_gate_861.py` (subpackage DEPRECATED module with
  `from rlvr import x`, dotted imports, and the ratchet).

## 3. GREEN — successors

- [x] 3.1 `rlvr/launch_stash.py`: stash path/token wall, record_launch,
  current_dispatch_id, stash_identity, orphan sweep.
- [x] 3.2 `rlvr/transition_ledger.py`: sealed transition read,
  verify_credit.
- [x] 3.3 `rlvr/l1_cells.py`: store/fold/posterior/seed/value-table and
  the observation append face.
- [x] 3.4 `rlvr/step_settle.py`: mechanical settle, barrier,
  attributed waste, dispatch counter read.

## 4. GREEN — call-site migration

- [x] 4.1 `production_terminal`: move the register read/anchor helpers;
  host the mission-settlement refusal; delete the unreachable episode
  block.
- [x] 4.2 Migrate `claims_store`, `convergence_check`, `mock_round_harness`,
  `e2e/*`, `eval_matrix_report`, `hooks/round_closure`,
  `hooks/worker_budget_gates`, `hooks/write_guard`, `battery.yaml`.
- [x] 4.3 Migrate the read consumers (`policy_compare`, `refutation_fold`,
  `disposition_producer`, `expansion`, `settlement_wire`) and the L1
  planner.
- [x] 4.4 Cut the frozen call sites (`settlement_wire`'s rollout-return
  leg; no live `settle_mission` caller remains).
- [x] 4.5 Delete the four modules, their `__init__` exports, and their
  README rows.
- [x] 4.6 Migrate `experiments/learning-loop/sim/loop_sim.py` to the live
  settlement faces and a sim-owned episode builder; its two suites are
  green.

## 5. GREEN — tests

- [x] 5.1 Migrate live-face tests to the successors; delete tests whose
  subject was only a retired face.
- [x] 5.2 Rewrite the terminal refusal tests against
  `production_terminal.MissionSettleFrozen`.
- [x] 5.3 Successor suites green (20 tests).
- [x] 5.4 Φ-gain distribution calibration and step-reward zero-gate pins
  restored in `tests/test_reward_signal_1182.py` (2 tests).
- [x] 5.5 Broken learning-loop suites green: `test_learning_loop_harness.py`
  + `test_proof_battery.py` (14 passed).

## 6. Verification

- [ ] 6.1 Targeted suites green (`pytest` over every changed test file).
- [x] 6.2 Targeted suites green (`pytest` over every changed test file,
  including the two learning-loop suites).
- [x] 6.3 `uv run python devkit/quality_gates.py 1 3 4 5 6 7 8 9 10 --quiet`.
- [x] 6.4 `uv run python scripts/deploy_manifest.py --write` then
  `--verify`.
- [x] 6.5 `openspec validate issue-1182-deprecated-knot --strict`.
- [x] 6.6 `ruff check` the changed files; `git diff --cached --check`.

## 7. Governance

- [x] 7.1 Handoff with the Decisions-beyond-the-spec section.
- [x] 7.2 No commit, no mint, no push (integrator owns the PR).
