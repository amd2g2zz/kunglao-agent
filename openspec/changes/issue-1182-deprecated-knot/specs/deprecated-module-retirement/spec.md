# deprecated-module-retirement — delta spec

## ADDED Requirements

### Requirement: No DEPRECATED module carries a live importer

No file under `scripts/` or `hooks/` SHALL carry module-level
`DEPRECATED = True` while another `scripts/` or `hooks/` module imports
it. The four retired modules (`episode_settle`, `incremental_reward`,
`l1_value`, `step_grain`) SHALL be deleted with their package exports
and README rows.

#### Scenario: the retirement gate scans the cleaned tree

- **WHEN** `scripts/retirement_gate.py` scans the repository
- **THEN** it reports no deprecated live caller and no baselined debt

### Requirement: The mechanical launch stash has a named successor

`rlvr.launch_stash` SHALL own the dispatch-launch stash: the single-token
path wall, `record_launch` (fresh attempt id, learning-channel seal),
`current_dispatch_id` (seal-checked), `stash_identity`, and
`sweep_orphan_launches` (a stash with no committed transition row for its
(claim, action_type) is an orphan). The dispatch transaction, the stop
hooks, and the orphan sweep SHALL consume this successor.

#### Scenario: a dispatch commits its launch stash

- **WHEN** `claims_store.commit_dispatch` runs the stash step
- **THEN** `rlvr.launch_stash.record_launch` writes one schema-stamped
  doc and the response carries a fresh attempt id

#### Scenario: an orphan stash is named

- **WHEN** a launch stash has no transition row for its pair
- **THEN** `sweep_orphan_launches` returns it and emits one warn

### Requirement: The frozen transition history stays readable

`rlvr.transition_ledger` SHALL expose `read_transitions` (sealed
`transition/1` rows from the consolidated experience family, oldest
first) and `verify_credit` (verified/CONFIRMED -> 1.0, else 0.0). No
writer SHALL exist.

#### Scenario: a reader hydrates the frozen history

- **WHEN** a consumer calls `read_transitions` on a workspace with
  transition rows
- **THEN** only `transition/1` rows are returned, and an armed channel
  returns only seal-valid rows

### Requirement: The L1 value-cell read face has a named successor

`rlvr.l1_cells` SHALL own the observation store, the DTS-discounted fold,
the Beta posteriors and draws, the seed source, and the offline table.
The L1 planner SHALL consume this successor. No production face SHALL
record new rollout returns.

#### Scenario: the planner folds existing history

- **WHEN** the planner plans a claim over a workspace with observation
  rows
- **THEN** `rlvr.l1_cells.fold` produces the cells the planner samples

### Requirement: The mechanical step settlement has a named successor

`rlvr.step_settle` SHALL own the step-record/2 aggregation with its
claim mapping, the settle -> update -> decide barrier, the launch-stash
lifecycle, the attributed-waste pricing, and the dispatch counter read.
The SubagentStop hook and the battery SHALL consume this successor. The
settle SHALL bank no step credit and SHALL close no transition row.

#### Scenario: a worker stop settles a dispatched step

- **WHEN** a launch stash and session tool rows exist and
  `settle_step` runs with `blind=True`
- **THEN** one step-record/2 row lands with `claim_ref`, the stash is
  consumed, the barrier admits the next dispatch, and the transition
  ledger stays empty

### Requirement: The mission-settlement refusal stays with the terminal

`rlvr.production_terminal` SHALL host the frozen mission-settlement
refusal: `settle_stop` on an eligible mission SHALL record a retried
checkpoint naming `MissionSettleFrozen`, write no episode, and leave the
ledger untouched. The terminal SHALL own the claim-register read and
anchor used by its evidence gate.

#### Scenario: an eligible Stop meets the refusal

- **WHEN** the production Stop reaches an eligible mission
- **THEN** the checkpoint is `retry` with `MissionSettleFrozen` in the
  reason, no episode exists, and a second Stop leaves the ledger
  byte-identical

### Requirement: The retirement gate is recursive

`scripts/retirement_gate.py` SHALL scan every tracked Python home —
`scripts/**`, `hooks/**`, and `experiments/**` — recursively and SHALL flag a DEPRECATED module in a package subdirectory
whose import appears in another scanned module, in any of the forms
`import rlvr.x`, `from rlvr.x import ...`, or `from rlvr import x`. The
baseline ratchet SHALL accept a qualified finding key.

#### Scenario: an rlvr subpackage DEPRECATED module with a live importer

- **WHEN** the gate scans a fixture with
  `scripts/rlvr/legacy_mod.py` carrying `DEPRECATED = True` and
  `scripts/rlvr/caller.py` importing it
- **THEN** the gate reports
  `deprecated_live_caller:rlvr.legacy_mod<-scripts/rlvr/caller.py`

#### Scenario: a tracked experiments consumer is flagged

- **WHEN** the gate scans a fixture with a DEPRECATED package module and
  `experiments/loop/consumer.py` importing it
- **THEN** the gate reports the qualified finding with the experiments
  path as the caller

#### Scenario: the qualified debt rides the baseline

- **WHEN** the qualified finding key is present in the baseline
- **THEN** the scan passes with no new finding
