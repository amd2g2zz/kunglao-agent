# dead-seed-finish — delta spec

## ADDED Requirements

### Requirement: The seed table names existing files only

`devkit/gc/config.yaml` `code.dead_seeds` SHALL list only paths that
resolve in the tree. Entries for files already deleted SHALL be removed
rather than left for the scanner to skip.

#### Scenario: a stale seed fails the config-truthfulness pin

- **WHEN** a seed path does not exist on disk
- **THEN** the config-truthfulness test fails and names the path

#### Scenario: the shipped scan reports no seeds

- **WHEN** the code gc scan runs on the shipped tree with the resolved
  seed table
- **THEN** the seed candidate count is zero

### Requirement: A retained face is decided, not seeded

A path the demolition ruling retains SHALL NOT stay in the seed table.
The retention SHALL be recorded with its rationale on the config face
and in the batch handoff. The retained face keeps its existing
registrations.

#### Scenario: a retained hook keeps its registrations

- **WHEN** the hook registry and wiring are inspected
- **THEN** the retained statusline hook is installed on its slots and
  is absent from the seed table

#### Scenario: the liveness fabric is not seeded

- **WHEN** the gc scan reports seeds
- **THEN** no live hook is reported as a demolition candidate
