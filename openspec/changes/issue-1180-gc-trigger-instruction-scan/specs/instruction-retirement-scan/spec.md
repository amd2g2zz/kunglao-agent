# instruction-retirement-scan — delta spec

## ADDED Requirements

### Requirement: Instruction pointers resolve

The scan SHALL read `skills/`, `agents/` and `references/` markdown and
SHALL fail when a backticked inline-code path under `scripts/` or
`hooks/` ending in `.py` does not resolve in the tree.

#### Scenario: a nonexistent script in a SKILL.md fails

- **WHEN** a skill file teaches `` `scripts/ghost_tool.py` `` and no
  such file exists
- **THEN** the scan reports a missing-script finding naming the file
  and the path

#### Scenario: a resolvable pointer passes

- **WHEN** the referenced script exists on disk
- **THEN** the scan reports no finding for that line

### Requirement: Deprecated modules are not taught

The scan SHALL derive the deprecated-module registry mechanically from
module-level `DEPRECATED = True` declarations under `scripts/`,
`hooks/` and `experiments/`, and SHALL fail when an instruction file
names such a module.

#### Scenario: a deprecated module reference fails

- **WHEN** `scripts/old_face.py` declares `DEPRECATED = True` and an
  instruction file names `` `scripts/old_face.py` ``
- **THEN** the scan reports a deprecated-reference finding

### Requirement: Retired skill names are not taught

When a skill-tombstone registry is available, the scan SHALL fail when
an instruction file contains a retired skill name as a whole token.

#### Scenario: a tombstoned skill name fails

- **WHEN** the tombstone registry names `probe-skill` and an
  instruction file contains `probe-skill`
- **THEN** the scan reports a retired-skill finding

#### Scenario: no registry is not a pass claim

- **WHEN** no tombstone registry exists
- **THEN** the scan still runs the pointer and deprecated-module rules

### Requirement: Explicit tombstone wording is intent, not rot

A line carrying explicit absence wording ("never shipped", "removed
in", "retired", "deleted in", "no longer exists", "historical mention")
SHALL be exempt from the dangling-pointer rule for that line.

#### Scenario: a documented non-shipment passes

- **WHEN** a reference says a `` `scripts/old_face.py` `` design "never
  shipped"
- **THEN** the scan reports no finding for that line

### Requirement: The scan is wired into the Governance Binding gate

The Governance Binding gate SHALL run the instruction scan as a
sub-check, so the release-check quality-gate step and the resident
pre-commit battery execute it without a new gate or workflow.

#### Scenario: Gate 8 reports the instruction sub-check

- **WHEN** the Governance Binding gate runs
- **THEN** the instruction scan runs and its violations fail the gate
