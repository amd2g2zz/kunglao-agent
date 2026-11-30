# issue-1105-trajectory-freeze — delta spec

## ADDED Requirements

### Requirement: The frozen transition close refuses service

`rlvr.incremental_reward.append_transition` SHALL return None with ONE
warn naming the freeze and SHALL leave the launch stash intact (a
refusal consumes nothing).

#### Scenario: a settle arrives at the frozen transition close

- **WHEN** `append_transition` is called with a live launch stash present
- **THEN** it returns None, the transition ledger gains no row, the
  stash file still exists, and exactly one warn names the freeze

### Requirement: The frozen rollout-return face refuses service

`rlvr.l1_value.record_terminal_return` SHALL return
`{"recorded": False, "reason": "frozen"}` without appending an
observation row.

#### Scenario: a terminal settlement reaches the frozen rollout-return face

- **WHEN** `record_terminal_return` is called with a valid signature
- **THEN** the returned receipt is `{"recorded": False,
  "reason": "frozen"}` and the L1 value log gains no observation

### Requirement: The settle_step credit/transition legs refuse service

`rlvr.step_grain.settle_step` SHALL score and bank no step credit (the
eval face included) and SHALL close no transition row, while the
mechanical settle keeps running.

#### Scenario: an explicit eval settle reaches the frozen credit leg

- **WHEN** `settle_step` runs with `blind=False` and a pending step
- **THEN** the receipt carries `transition=None`,
  `step_credit=None`, `credit_banked=False`, and no Q-cell step-credit
  observation lands

### Requirement: The mission settlement refuses service loudly

`rlvr.episode_settle.settle_mission` SHALL raise
`MissionSettleFrozen` before reading any workspace state.

#### Scenario: a terminal workspace reaches the frozen mission settlement

- **WHEN** `settle_mission` is called on a terminal register
- **THEN** `MissionSettleFrozen` is raised and no episode file is
  written

### Requirement: The mechanical step-record bookkeeping survives the freeze

The freeze SHALL NOT change the mechanical faces: the step-record/2
aggregation lands with its claim_ref mapped from the dispatch-launch
stash, the settle consumes the launch stash so the
settle->update->decide barrier lifts at the settle, a
branch_budget.wall_s overrun still lands in attributed-waste,
`record_launch` still writes the stash (the barrier's subject), and
the dispatch transaction's stash step still succeeds.

#### Scenario: a worker stop settles a dispatched step

- **WHEN** a dispatch launch stash and tool-call rows exist and
  `settle_step` runs
- **THEN** one step-record/2 row exists with `claim_ref` set, the
  stash file is consumed, `barrier_verdict` admits the next dispatch,
  and the transition ledger stays empty

#### Scenario: an overrun is priced

- **WHEN** a step's wall time exceeds its branch_budget wall_s
- **THEN** an attributed-waste row of kind `wall_s_overrun` lands and
  rides the settle receipt

### Requirement: No production caller reaches a frozen face

No module under `scripts/` or `hooks/` SHALL call
`append_transition`, `record_terminal_return`, the settle_step
credit/transition legs, or `settle_mission`. The four modules SHALL
carry `DEPRECATED = True` (the retirement-gate registry input), and
`devkit/governance_binding.py` SHALL pass with the baseline ratchet
empty — any finding is a violation.

#### Scenario: the governance binding runs on the frozen tree

- **WHEN** `uv run python devkit/governance_binding.py` runs
- **THEN** checks (a)/(b)/(c) pass with no deprecated live callers and
  an empty baseline

#### Scenario: the freeze is audited on the diff

- **WHEN** the branch diff is inspected for calls into the frozen
  faces
- **THEN** the only remaining `record_launch` callers are the
  mechanical stash write (`claims_store._txn_step_stash`, the e2e
  dispatch request) and no `append_transition` /
  `record_terminal_return` / `settle_mission` caller remains in
  production code
