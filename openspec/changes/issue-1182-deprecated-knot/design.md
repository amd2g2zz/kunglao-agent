# issue-1182-deprecated-knot — design

## Context

The trajectory-credit freeze left four modules marked `DEPRECATED = True`
while their mechanical faces stayed live. The freeze also left frozen
call sites behind: `production_terminal` called the refusing
`settle_mission`, and `settlement_wire` called the refusing
`record_terminal_return`. The retirement gate could not see any of it
because it scanned only direct children of `scripts/` and `hooks/`.

## Goals / Non-Goals

- Goals: no `DEPRECATED = True` module with a live importer; no live
  caller of a frozen face; the live mechanical capabilities preserved
  and wired; the gate recursive.
- Non-Goals: changing the freeze ruling, changing ledger schemas, or
  deleting mechanical bookkeeping the owner kept.

## Decisions

### D1 — split each module by its live/frozen boundary

The retired modules mixed two populations. The successor modules carry
only the live population:

| retired module | live capability | successor |
|---|---|---|
| `incremental_reward` | launch stash write/read/sweep | `rlvr.launch_stash` |
| `incremental_reward` | frozen transition history read + verdict credit map | `rlvr.transition_ledger` |
| `l1_value` | store/fold/posterior/seed/value-table | `rlvr.l1_cells` |
| `step_grain` | step-record aggregation, barrier, stash consume, waste, counter | `rlvr.step_settle` |
| `episode_settle` | claim-register read + anchor; frozen mission refusal | `rlvr.production_terminal` helpers |

The frozen write surfaces (`append_transition`, its policy math,
`record_terminal_return`, `compute_rollout_return`, the mission episode
body, the step credit/transition legs) are deleted, not preserved:
their power was already cut by the freeze ruling and the demolition
program supersedes verbatim-body preservation.

### D2 — the mission-settlement refusal moves to the terminal

`production_terminal.settle_stop` was a live caller of the frozen
`settle_mission`. The tested production behaviour (a retried checkpoint
naming `MissionSettleFrozen`, no episode) is preserved by hosting the
refusal in `production_terminal` itself. The unreachable post-refusal
episode block is deleted (the episode writer no longer exists; requiring
an episode would deadlock every terminal). The register read/anchor
helpers move with it — they are the terminal's own admission logic.

### D3 — the launch stash's phi default

`record_launch` used to compute Φ when the caller omitted `phi`. The Φ
composition was part of the frozen credit layer and has no consumer now,
so the default becomes `0.0`; the column stays in the doc shape as
frozen residue. No production caller passes or reads it.

### D4 — successor names, no aliases

The old names are gone. New code imports the successor modules directly;
the tests use the same names only as local import aliases where a file
keeps both faces (`launch_stash as ir` is avoided in rewritten files).
No compat re-export is added.

### D5 — deleted frozen-face tests

Tests whose only subject was a retired face (transition close,
rollout-return recording, mission episode body, step credit/transition
legs, Φ potential) are deleted with their subject, including the
freeze-pin file. Tests covering live mechanics are migrated to the
successor imports; none is weakened. The two-stores contract and the
seal/read-wall coverage survive on the successor faces.

### D6 — recursive retirement gate over every tracked Python home

`retirement_gate._py_files` now walks `scripts/**`, `hooks/**`, and
`experiments/**`. The experiments tree is tracked and executed by the
test suite (`tests/test_learning_loop_harness.py`,
`tests/test_proof_battery.py`), so it is a consumer home exactly like
`scripts/` and `hooks/`; the r2 review caught `loop_sim.py` importing
the retired module after the first pass had only scanned the two
production roots. Deletion checklists MUST sweep all tracked homes
(production, experiments, tests) before removing a public symbol.
`_module_name` yields the import identity (`foo` for a top-level script,
`rlvr.foo` for a package submodule), and `_import_res` matches the three
real import forms. Baseline keys keep their existing shape for top-level
modules and use the qualified name for package modules, so the ratchet
file remains meaningful.

### D7 — the experiment driver lands its own synthetic episodes

`experiments/learning-loop/sim/loop_sim.py` is a tracked experiment
driver, not production. Its landing step previously reused the frozen
module's internals. With the production A1 orchestrator frozen and its
builder deleted, the driver now chains the live faces
(`reward.settle_workspace`, `disposition_producer.produce`,
`disposition_reward.settle_workspace`, the production-terminal register
helpers, `episode_schema`, `reward_signal.episode_reward`) and owns
its synthetic episode document + trust-mirror + spend-window as
experiment fixture construction. No production module re-powers the
frozen settlement; the subjects the harness proves (pool/memory/
scheduler learning) stay on live faces.

### D8 — calibration coverage restored

The retired mission-settlement test file also carried live-face pins
that did not target the deleted module. The Φ-gain distribution
calibration gate and the step-reward zero-gate/cost-bill pins move to
`tests/test_reward_signal_1182.py`; the live q_cells/strategy_store/
scalar seal pins stay in `tests/test_seal_799.py`. The step settle's
frozen-refusal warn is not restored: the frozen face is gone, the
successor banks nothing by construction, and no consumer read that
warn op.

## Risks / Trade-offs

- The L1 fold starves without the retired recorder — intended by the
  freeze; the planner keeps folding existing history.
- Deleted frozen bodies lose their reviewable copies; the freeze ruling
  and this change record the semantics. Git history retains the code.
- The terminal still refuses completion (the standing freeze); no
  behaviour change is introduced by the demolition.

## Migration Plan

No data migration: the consolidated ledgers are untouched and the read
face is byte-identical. Caller migration is mechanical (imports and
attribute names); the deploy manifest is regenerated last.

## Open Questions

- None. The `disposition_producer` mission-boundary host was already
  unreachable behind the frozen settlement; its library face stays.
