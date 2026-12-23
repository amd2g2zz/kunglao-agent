# issue-1182-deprecated-knot — retire the frozen four, keep their live mechanics

## Why

The owner ruling forbids backward compatibility and compat layered on
compat. Four modules under `scripts/rlvr/` carried `DEPRECATED = True`
with live production importers:

- `episode_settle` was imported by `production_terminal` (the live Stop
  path) and called its frozen `settle_mission` face, which raises.
- `incremental_reward` was imported by the dispatch transaction, the
  stop hooks, the orphan sweep, and five readers — but only through
  mechanical faces (launch stash, launch sweep, frozen-history reads).
- `l1_value` fed the live L1 planner with its value-cell fold while the
  frozen rollout-return recorder sat in the same module.
- `step_grain` hosted the live mechanical step settlement (stop face,
  barrier, dispatch counter, waste pricing) alongside the frozen
  credit/transition legs.

The retirement gate scanned only top-level `scripts/*.py`, so none of
these was governed. This change resolves the knot: the retired
trajectory-credit semantics leave the tree, the live mechanical
capabilities move to successor modules wired to their real production
callers, and the gate governs the whole tree recursively.

## What Changes

- Delete `scripts/rlvr/episode_settle.py`, `incremental_reward.py`,
  `l1_value.py`, `step_grain.py` and their `__init__` exports.
- Add successor modules:
  - `rlvr/launch_stash.py` — the mechanical dispatch-launch stash
    (write, current-dispatch read, token wall, orphan sweep).
  - `rlvr/transition_ledger.py` — the frozen transition-history read
    face plus the verdict-to-credit mapping.
  - `rlvr/l1_cells.py` — the L1 value-cell store/fold/posterior/seed
    read face consumed by the planner.
  - `rlvr/step_settle.py` — the mechanical step settlement (step-record
    aggregation, barrier, stash lifecycle, waste pricing, counter read).
- Migrate every production and test importer to the successors; cut the
  remaining calls into frozen faces (the mission-episode settlement,
  the rollout-return recording).
- `production_terminal` hosts the standing mission-settlement refusal
  (the terminal keeps its retried checkpoint and writes no episode) and
  the claim-register read/anchor helpers it consumed from
  `episode_settle`.
- Extend `scripts/retirement_gate.py` to scan every tracked Python home
  (`scripts/**`, `hooks/**`, `experiments/**`) recursively and to detect
  package import forms (`import rlvr.x`, `from rlvr.x import ...`,
  `from rlvr import x`).
- Migrate the tracked experiment driver
  `experiments/learning-loop/sim/loop_sim.py` off the retired module:
  its terminal-settle step now chains the live settlement faces
  (`reward`, `disposition_producer`, `disposition_reward`, the
  production-terminal register helpers, `episode_schema`,
  `reward_signal`) and owns its synthetic episode builder as fixture
  construction (the production A1 orchestrator stays frozen).
- Tests: delete the pins whose subject is only a retired face; migrate
  live-face tests to the successors; add successor contract tests and
  the recursive-gate fixture.

## Capabilities

### New Capabilities

- `deprecated-module-retirement`: the live mechanical faces of the
  retired modules have named successors, the frozen trajectory-credit
  semantics are gone from the tree, and the retirement gate flags a
  DEPRECATED module with a live importer in any tracked Python home
  (`scripts/`, `hooks/`, `experiments/`), including package
  subdirectories.

### Modified Capabilities

- None. No schema, ledger-row, or shipped-asset contract changes: the
  frozen ledgers keep their historical rows and stay readable; no new
  transition/rollout-return rows are produced.

## Impact

- Files: the four deleted modules; `scripts/rlvr/production_terminal.py`,
  `settlement_wire.py`, `l1_planner.py`, `orphan_resolver.py`,
  `refutation_fold.py`, `expansion.py`, `policy_compare.py`,
  `disposition_producer.py`, `step_ledger.py`, `__init__.py`;
  `scripts/claims_store.py`, `scripts/convergence_check.py`,
  `scripts/mock_round_harness.py`, `scripts/e2e/*`,
  `scripts/eval_matrix_report.py`, `hooks/round_closure.py`,
  `hooks/worker_budget_gates.py`, `hooks/write_guard.py`,
  `hooks/battery.yaml`, `scripts/retirement_gate.py`;
  `experiments/learning-loop/sim/loop_sim.py`; the affected tests and
  the two READMEs.
- Acceptance: targeted suites green; quality gates 1/3-10 ALL-PASS with
  Gate 8(a) accepting the cleaned tree; deploy manifest regenerated and
  verified; openspec `--strict` passes.
- Behaviour-change class: the frozen mission-settlement refusal and the
  mechanical stop/barrier behaviour are unchanged; the deleted faces
  were already refusing service or had no production writer.
