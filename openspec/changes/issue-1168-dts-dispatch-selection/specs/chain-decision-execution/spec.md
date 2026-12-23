# chain-decision-execution — delta

## ADDED Requirements

### Requirement: The dispatch claim SHALL be chosen by the DTS selection law

For every dispatchable claim the decision SHALL draw one value from the
claim's own `(task-open anchor, method family)` posterior cell and
SHALL choose the claim with the highest drawn value / cost. A fresh
claim's cell SHALL be the wide `Beta(1,1)` (optimism under
uncertainty). The choice SHALL be deterministic for a given seed and
state. `priority_ratio` SHALL NOT be the selection law.

#### Scenario: a flat tie explores the candidate set

- **WHEN** several fresh claims share one posterior cell and the
  decision is replayed across different seeds
- **THEN** the chosen claim varies with the DTS draws instead of always
  being the register head

#### Scenario: failure mass lowers the draw

- **WHEN** one claim's cell at the anchor holds settled failure mass
  and another claim's cell at the same address is untried
- **THEN** the failed claim's posterior is lower and, under a fixed
  seed, it is drawn below the untried claim

#### Scenario: same seed and state replay the same choice

- **WHEN** the selection runs twice with the same seed over the same
  workspace state
- **THEN** the candidate receipt and the chosen claim are identical

### Requirement: The dispatch cost SHALL be a family cost prior, never a flat 1.0

The cost SHALL be the median actual cost of the method family over
settled observations at the task-open anchor when such observations
exist, else the family cost table's cold value. The decision record
SHALL carry the drawn value and the cost per candidate and for the
chosen claim.

#### Scenario: the family table prices a cold workspace

- **WHEN** the workspace has no settled cost observation for the family
- **THEN** the cost comes from the family cost table and differs across
  cost classes

#### Scenario: settled history reprices the family

- **WHEN** settled observations carrying the family and a cost exist at
  the task-open anchor
- **THEN** the cost is their median and the record names the
  `settled-median` provenance

### Requirement: The selection read SHALL stay within the task anchor

The selection SHALL read only the workspace's own observations at the
task-open anchor; observations at another anchor and the cross-task
warm pool SHALL NOT enter the selection read.

#### Scenario: foreign-signature observations do not score a claim

- **WHEN** a claim has a failure observation at a different signature
- **THEN** its cell at the task-open anchor stays untried

### Requirement: The real intake path SHALL seed the candidate-support prior

When the workspace has a `task_spec.yaml`, the real intake path SHALL
write the weak multi-family seed prior (`runs/llm-prior.json`, total
mass 0.5, at least two registered families) once, through the existing
`rlvr.priors.seed_intake_prior` writer. The mock harness SHALL NOT be
the only caller.

#### Scenario: a confirmed intake seeds the support prior

- **WHEN** the intake draft is confirmed for a workspace with a task
  spec and no seed prior
- **THEN** `runs/llm-prior.json` exists with at least two families and
  weak Beta mass

#### Scenario: the loop seam seeds the support prior

- **WHEN** the loop's claim-seeding seam runs on a real workspace with
  a task spec and no seed prior
- **THEN** the seed prior is written; a second run leaves it unchanged
