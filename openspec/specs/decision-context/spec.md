# decision-context Specification

## Purpose
Defines the observable environment state for a chain decision — the bounded decision-context slice, its read-through construction, the write-back of verified deltas, and the explicit anchor dimension table.

## Requirements

### Requirement: A chain decision SHALL read a bounded decision-context slice

For a candidate claim, the loop SHALL construct a structured slice containing: the claim's hypothesis and verified evidence strength, its dependency closure readiness, negative knowledge (prior attempts and outcomes for this situation, most recent N plus aggregate counts), the method family posterior at the task-open anchor, and budget/in-flight state. Every field SHALL be derived read-through from existing stores; no second store SHALL be created. The slice SHALL be bounded by construction.

#### Scenario: A ready claim's slice shows satisfied dependencies

- **WHEN** the candidate claim's depends_on are all terminal
- **THEN** the slice marks the dependency closure ready

#### Scenario: A blocked claim shows what blocks it

- **WHEN** a dependency is not terminal
- **THEN** the slice lists the unmet dependency instead of offering the claim

#### Scenario: Negative knowledge is bounded and factual

- **WHEN** a claim/family pair has prior attempts in the experience ledger
- **THEN** the slice carries the most recent N outcomes with dispatch ids plus aggregate counts, and nothing beyond that

### Requirement: The decision and the worker SHALL read the same slice

`decide_chain` SHALL record the slice on the chain decision and the dispatch context SHALL carry it. No summary prose replaces the slice.

#### Scenario: The recorded decision carries the slice

- **WHEN** a chain decision is persisted
- **THEN** its record contains the bounded slice the decision was made from

### Requirement: Slice fields SHALL change only through verified deltas

Evidence strength changes only when facts land verified; negative knowledge changes only on settled outcomes or refusals; worker self-assessment SHALL NOT be a slice input.

#### Scenario: A settled failure becomes negative knowledge

- **WHEN** a (claim, family) attempt settles as failed/refuted
- **THEN** the negative knowledge query for that pair reflects it

### Requirement: The anchor dimension table SHALL be explicit

The state dimensions hashed by the task-open signature SHALL be documented and pinned by a test; changing them SHALL require a design change.

#### Scenario: The dimension pin

- **WHEN** a dimension is added to or removed from the signature inputs
- **THEN** the pin test fails, naming the dimension change
