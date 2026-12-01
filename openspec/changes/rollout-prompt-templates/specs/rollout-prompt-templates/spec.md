# Spec Delta

## Purpose

The rollout action space carries its prompt behavior as versioned,
parameter-rendered template GROUPS instead of prose: one artifact file
per action kind beside the parameter contract, rendered deterministically
at dispatch into the envelope the worker reads, with the rendered ref +
version recorded for audit.

## ADDED Requirements

### Requirement: Every action kind may declare a versioned template group

The templates face MUST load one versioned artifact per action kind from
`rlvr/templates/<kind>.yaml`; the artifact MUST carry an integer
`version >= 1` and a non-empty `nodes` list of unique-id prompt segments.
A kind with no artifact MUST refuse to load.

#### Scenario: The pinned probe group loads

- **WHEN** the face loads the `probe` kind
- **THEN** a group with kind `probe`, version 1, and at least one node
  is returned

#### Scenario: An unknown kind refuses

- **WHEN** the face loads a kind with no artifact on disk
- **THEN** the refusal names the kind

### Requirement: Rendering is deterministic and fail-closed

Params MUST pass through the single param wall before substitution; a
`{slot}` the effective params do not know MUST refuse naming the slot;
identical inputs MUST produce a byte-identical block; the input mapping
MUST NOT be mutated; the block MUST record the template ref, version,
and the effective params.

#### Scenario: Same inputs render byte-identical

- **WHEN** the same group renders at two mappings holding the same
  pairs in different insertion orders
- **THEN** the two rendered blocks are byte-identical

#### Scenario: An unknown slot refuses

- **WHEN** a template segment names a slot outside the kind's param
  spec
- **THEN** rendering refuses naming the slot

#### Scenario: A missing required param refuses

- **WHEN** a required param is absent at render time
- **THEN** the param wall's refusal names the param

### Requirement: The template_ref binds to the artifact and the declared action

A `<kind>/v<N>` reference MUST resolve only when the artifact on disk
carries that exact (kind, version); a declared block whose `action`
disagrees with its `template_ref` MUST refuse.

#### Scenario: A version mismatch refuses

- **WHEN** a ref names a version the artifact does not carry
- **THEN** the refusal names the ref

#### Scenario: A ref/action mismatch refuses

- **WHEN** the declared action and the ref name different kinds
- **THEN** the refusal names the disagreement

### Requirement: The declared template rides the dispatch envelope additively

The envelope's `prompt_template` block MUST render at the dispatch
gate's ALLOW tail into one additionalContext block plus one
`prompt_template_rendered` trace row; an envelope without the field
MUST leave the gate byte-identical; a declared-but-broken template MUST
take the format-class face (loud verdict + durable sidecar row, nothing
of the template injects).

#### Scenario: Declared template injects and records

- **WHEN** a dispatch declares a renderable `prompt_template` block
- **THEN** the gate allows, one additionalContext block carries the
  rendered segments, and one trace row records the template ref +
  version

#### Scenario: Absent field is byte-identical

- **WHEN** a dispatch declares no `prompt_template`
- **THEN** the gate output and its allow-tail rows are unchanged

#### Scenario: Declared broken template never half-injects

- **WHEN** the declared ref does not resolve
- **THEN** the gate names the offender, the sidecar row lands, and no
  template segment injects
