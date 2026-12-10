# chain-decision-execution Specification

## Purpose
Defines how a recorded rollout-chain decision binds to the dispatch that executes it: the pending-decision lifecycle, the authoritative-family rule, decision-attributed chain rows, and the completion requirement that follows the decision rather than any chain.

## Requirements

### Requirement: The decision SHALL be persisted before its dispatch step executes

A chain decision SHALL be written as a pending decision record carrying the claim, the method family, the prior-chain evidence, a `decision_id`, and the task-open signature, before the dispatch step runs. The record SHALL be the decision's only hand-off to execution.

#### Scenario: The decision exists before the dispatch

- **WHEN** the loop produces a chain decision for a dispatchable claim
- **THEN** a pending decision record with its `decision_id` and task-open signature is on disk before the dispatch step starts

#### Scenario: A dispatch without a pending decision keeps the legacy path

- **WHEN** a dispatch is made for a claim with no pending decision
- **THEN** the existing declared/sampled family resolution applies unchanged

### Requirement: The pending decision's family SHALL be the authoritative declared family

When a pending decision matches the dispatched claim, its family SHALL be the declared family and the executed family SHALL equal it. Sampler disagreement SHALL be recorded as a deviation, never override the decision. An envelope declaring a different family SHALL be recorded as a conflict and the decision SHALL win.

#### Scenario: The planned family executes

- **WHEN** a pending decision names family F and its claim is dispatched
- **THEN** the dispatch's executed method family is F and the record carries the decision's `decision_id`

#### Scenario: Sampler disagreement is visible but not authoritative

- **WHEN** the dispatch-time sampler's draw differs from the decision's family
- **THEN** the deviation is recorded with both values and the executed family remains the decision's family

#### Scenario: Envelope conflict resolves to the decision

- **WHEN** the dispatch envelope declares a family different from the pending decision's
- **THEN** the decision's family executes and a conflict row records the envelope value

### Requirement: The decision draw SHALL use the task-open signature

The decision's family draw SHALL address the task-open frozen signature (the same face the learning bank keys), never a fresh state snapshot hash, so the decision reads a cell the bank can write.

#### Scenario: The decision reads the banked cell

- **WHEN** the decision samples a family
- **THEN** the signature used is the task-open frozen anchor for the workspace

### Requirement: A pending decision SHALL have a bounded lifecycle

A pending decision SHALL expire when its claim leaves the dispatchable set, when a newer decision for the same claim supersedes it, or when its chain reaches terminal. An expired decision SHALL NOT be consumed by a later dispatch.

#### Scenario: Superseded decision is not consumed

- **WHEN** a newer decision exists for the same claim
- **THEN** the older pending decision is marked stale and the dispatch consumes only the newest

#### Scenario: Non-dispatchable claim expires the decision

- **WHEN** the decision's claim is no longer dispatchable at dispatch time
- **THEN** the pending decision expires and no family is bound

### Requirement: Chain rows SHALL carry the decision id

A chain opened by a dispatch that consumed a pending decision SHALL carry that `decision_id` on its open row. Chains opened without a decision SHALL carry no decision id.

#### Scenario: The chain names its decision

- **WHEN** a dispatch consumes decision D and opens a chain
- **THEN** the chain row carries `decision_id: D`

### Requirement: Completion SHALL be attributed to the recorded decision's chain

When a chain decision has been recorded, the completion requirement SHALL be satisfied only by the chain carrying that decision id (complete: terminal, at least one step, settled credit or censored). A recorded decision with no dispatched chain SHALL be refused as unexecuted, distinct from a dispatched chain that is unsettled.

#### Scenario: Decision recorded but never dispatched

- **WHEN** a decision is recorded and no chain carries its decision id
- **THEN** completion is refused with an unexecuted-decision reason

#### Scenario: Settled decision chain satisfies completion

- **WHEN** the chain carrying the recorded decision id is terminal, has a step and is settled (or censored)
- **THEN** the completion requirement is satisfied

#### Scenario: An unrelated complete chain does not satisfy the decision

- **WHEN** a complete chain exists whose decision id does not match the recorded decision
- **THEN** it does not satisfy the completion requirement

### Requirement: A chain SHALL continue through a rollout relay keyed by rollout id

An open chain SHALL carry one relay record at `runs/rollouts/<rollout-id>.json` (schema `rollout-relay/1`) that holds the chain's segment handoffs. The loop SHALL consult the relay before producing a new chain decision: an open chain yields a relay step (continue / verify / settle) instead of a second decision. The relay SHALL be the only continuation path — no orchestrator channel carries the handoff. Settlement SHALL mark the relay settled.

#### Scenario: The next segment resumes from the relay

- **WHEN** an open chain's latest worker segment ends without a terminal
- **THEN** the relay names the next step (continue) and the handoff file the next segment must read, addressed by the rollout id

#### Scenario: A completed chain goes to verification, then settlement

- **WHEN** the chain's work is complete and unverified
- **THEN** the relay step is verify; once verification is recorded, the relay step is settle

#### Scenario: One relay per rollout id

- **WHEN** a second relay is opened for the same rollout id
- **THEN** the open is refused and the existing record is returned

#### Scenario: Settlement marks the relay settled

- **WHEN** the chain's round credit settles
- **THEN** the relay reaches its done state and the loop no longer emits a relay step for it
