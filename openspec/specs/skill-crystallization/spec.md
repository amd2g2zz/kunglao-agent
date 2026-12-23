# skill-crystallization Specification

## Purpose
Defines the lifecycle of a learned, executable skill in a kunglao workspace: where it lives, how it is admitted, how its recall is gated, how it is authored and retired, and the evidence that justifies the layer.

## Requirements

### Requirement: Learned skills SHALL live in the workspace skill surface

An admitted skill SHALL live at `<workspace>/.claude/skills/<name>/`. A candidate skill SHALL live at `<workspace>/.claude/skill-staging/<name>/` and SHALL NOT be loaded, described or invocable until promoted. The `subskill_store` prose store SHALL be retired; one representation of learned strategy may remain.

#### Scenario: A candidate is invisible and not invocable

- **WHEN** a skill exists only under `.claude/skill-staging/<name>/`
- **THEN** it is absent from the active skill list and a `Skill` invocation naming it is refused

#### Scenario: Sibling skills survive an upgrade

- **WHEN** `kunglao upgrade` runs against a workspace with an admitted skill at `.claude/skills/<name>/`
- **THEN** the skill directory and its files remain

### Requirement: Promotion SHALL be gated by an executable cue and independent evidence

A candidate SHALL be promoted only when its `SKILL.md` declares an executable `cue.check` that passes in the current workspace and it has at least two independent verified outcomes, deduplicated by workspace. Promotion SHALL NOT depend on rank, top-k, line budget or capacity.

#### Scenario: One workspace cannot supply both outcomes

- **WHEN** two verified outcomes for a candidate come from the same workspace
- **THEN** they count as one and the candidate is not promoted

#### Scenario: A failing cue blocks promotion

- **WHEN** the candidate's cue fails in the current workspace
- **THEN** the promotion is refused and the candidate remains staged

### Requirement: Skill invocation SHALL be cue-gated

A `PreToolUse` gate on the `Skill` tool SHALL evaluate the invoked skill's executable cue. It SHALL deny the invocation when the cue fails or cannot be evaluated, and SHALL refuse (abstain) when applicability is ambiguous or a conflicting applicable skill exists. It SHALL allow the invocation when the cue passes.

#### Scenario: A mis-recalled skill is denied

- **WHEN** the model invokes a skill whose description matches but whose cue fails in the current workspace
- **THEN** the gate denies the invocation and names the failed cue

#### Scenario: An unevaluable cue is not a pass

- **WHEN** the cue cannot be evaluated (missing command, timeout, non-boolean result)
- **THEN** the gate denies the invocation rather than allowing it

### Requirement: Authoring SHALL use the existing tool surface and staging only

Skill authoring SHALL be performed by tool use inside a chain through the existing `skill-create` capability; no policy action SHALL be added. Authored content SHALL land in staging. Promotion of a skill that touches gates, tools, credentials or the harness SHALL require owner approval.

#### Scenario: Authoring does not change the action space

- **WHEN** the loop decides what to do next
- **THEN** the action space is unchanged; skill authoring happens inside a chain, not as a new arm

### Requirement: Retirement SHALL be evidence-triggered

A failed or refuted use of an admitted skill SHALL demote it back to staging and record a tombstone row naming the evidence. Retirement SHALL NOT run by rank or capacity.

#### Scenario: A refuted skill leaves the active set

- **WHEN** a skill's use is followed by a refuted or failed settlement
- **THEN** the skill is demoted to staging, the active set no longer contains it, and a tombstone row is written

### Requirement: The layer SHALL be measured before it is enabled by default

The change SHALL record an adversarial mis-recall injection result and a held-out A/B (skills enabled vs disabled) with pass@1 and cost. A gain within noise SHALL be recorded as a negative result and the layer SHALL remain default-off.

#### Scenario: No measured gain means default-off

- **WHEN** the A/B gain is within noise
- **THEN** the layer ships disabled and the result is recorded
