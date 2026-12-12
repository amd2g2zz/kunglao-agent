# process-artifact-sweep — delta spec

## ADDED Requirements

### Requirement: Process artifacts are absent from the tree

The repository SHALL NOT carry documents whose content is a record of
past decisions or completed work with no current-behavior consumer.
The deleted set SHALL include the agent-tooling migration matrix, the
milestone issue drafts, the distillation wave log, the completed RL
program plans and wiring census, the completed design plans, the
retired verdict-scorer rubric, and the migration-era PROVEN audit CLI.

#### Scenario: a deleted artifact does not resolve

- **WHEN** a reader tests any deleted path for existence
- **THEN** the path does not exist

#### Scenario: a living artifact stays

- **WHEN** a document states current behavior or is a sanctioned,
  live-consumed artifact
- **THEN** it remains, and the disposition is recorded with a rationale

### Requirement: No live surface names a deleted artifact

Scripts, hooks, tools, devkit, references, agents, skills, templates,
tests and the manifests SHALL NOT reference a deleted artifact path or
its registry name. Git history, the changelog and the archived
openspec change records are exempt: they record the past by design.

#### Scenario: the instruction surfaces resolve

- **WHEN** the instruction-surface retirement scan runs
- **THEN** it reports no missing script, deprecated module or retired
  skill name caused by the sweep

#### Scenario: a deleted CLI is not taught

- **WHEN** an agent definition lists the registered tools it may cite
- **THEN** the deleted audit CLI is not in the list

### Requirement: Deletions carry their registry and test updates

Every deletion SHALL update the surfaces that declared or pinned it: the
tools registry and human indexes, the release and deploy manifests, the
references index and pins, the deterministic lint ledgers, the test tier
registry, and the tests and comments whose subject was the deleted
artifact. A ledger entry for a vanished file is a failure, not debt.

#### Scenario: a vanished tool leaves no registry row

- **WHEN** the tools registry is parsed
- **THEN** no entry names the deleted CLI, and the human index row count
  matches the machine registry

#### Scenario: a vanished file leaves no pin or manifest row

- **WHEN** the references pins, release manifest and deploy manifest are
  verified
- **THEN** none names a deleted file

### Requirement: The removal is guarded against reintroduction

A committed guard test SHALL list the deleted paths, assert their
absence, and assert that no live surface or registry references them.

#### Scenario: a reintroduced artifact fails the guard

- **WHEN** any deleted path is recreated or re-referenced in a live
  surface
- **THEN** the guard test fails and names the path
