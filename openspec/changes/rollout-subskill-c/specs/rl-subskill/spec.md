# rl-subskill

## ADDED Requirements

### Requirement: the per-family sub-skill store
The sub-skill store SHALL hold at most ONE markdown file per task family
(schema `rollout-subskill/1`, operator-local root, byte-stable
parse/serialize round trip), reusing the family-playbook entry shapes,
the hard line budget (60) and the lowest-evidence-first eviction, and
SHALL degrade to "no file" (never an error) on absent or unreadable
files.

#### Scenario: round trip is byte stable
- **WHEN** a sub-skill doc is serialized, parsed, and serialized again
- **THEN** the two serializations are byte-identical and the canonical form carries the rollout-subskill/1 stamp

#### Scenario: hostile family names have no path
- **WHEN** a family name is empty, whitespace, or contains a path separator or `..`
- **THEN** the store resolves no file path for it (fail-closed)

### Requirement: the admission funnel
A sub-skill file SHALL be created only for a family holding at least two
independent settled terminal observations (one terminal of one mission
workspace = one observation, deduped by workspace); below the floor every
gate-clean op SHALL be held whole (no partial landing, nothing
accumulates); an existing file SHALL take adjustments without re-passing
the floor.

#### Scenario: below the floor nothing lands
- **WHEN** a family has one recorded observation and gate-clean ops arrive
- **THEN** every op is held with reason below-admission-floor and the store stays empty

#### Scenario: the floor admits creation
- **WHEN** a family reaches two independent observations and gate-clean add ops arrive
- **THEN** the sub-skill file is created with the admitted entries

#### Scenario: the floor constant is the shared fixed constant
- **WHEN** the funnel floor is read
- **THEN** it equals the experience-curation floor constant (2) — no tunable parameter

### Requirement: the one-call dual-target contract
The terminal distillation SHALL spend exactly ONE frozen-model call per
rollout terminal even when both faces are armed; the call's output MAY
carry per-op target fields routing ops to the sub-skill store; each share
SHALL be gated against its own store's sections; outputs without target
fields SHALL keep the exact pre-Card-C playbook behavior; every fault
SHALL leave both store files byte-untouched.

#### Scenario: one call with both shares
- **WHEN** the single call's output carries a playbook op and a sub-skill op
- **THEN** the executor is invoked exactly once and each store receives its own gated share

#### Scenario: the shares address their own docs
- **WHEN** the output modifies a section that exists only in the sub-skill file
- **THEN** the sub-skill share gates against the sub-skill doc and applies

#### Scenario: a fault leaves both stores untouched
- **WHEN** the executor faults after the terminal was recorded
- **THEN** the observation survives, both store files are byte-unchanged, and the run continues (fail-closed stores, fail-open run)

### Requirement: the init injection and display faces
The family sub-skill SHALL ride the init session block as an additive
section under the same switch as the playbook block (whole file or
nothing, empty when the family has no file), and the store SHALL expose a
stable content-version token for display consumers.

#### Scenario: the block stays byte-identical without a sub-skill
- **WHEN** the family has no sub-skill file
- **THEN** the injection block equals the pre-Card-C playbook-only block

#### Scenario: the sub-skill section is additive
- **WHEN** both a playbook and an admitted sub-skill exist for the family
- **THEN** the block carries the playbook section first and the labeled sub-skill section after it

### Requirement: the admitted-write audit row
An admitted sub-skill write SHALL emit ONE telemetry audit row carrying
the family, the admitted op count, the observation count and the version
token; the row's schema stamp SHALL be pre-seeded in the telemetry
schema registry and joined by a liveness fingerprint, so a dead face
reads zero rather than absent.

#### Scenario: an admitted write is visible in the workspace ledger
- **WHEN** the funnel admits content at a terminal
- **THEN** exactly one rollout-subskill-distill/1 row lands in the workspace telemetry file with the family and version token

#### Scenario: a dead face reads zero
- **WHEN** the liveness registry runs against a workspace
- **THEN** the subskill-bank-admitted fingerprint counts its stamp in runs/telemetry.jsonl (0 when the face never fired — visible, never absent)
