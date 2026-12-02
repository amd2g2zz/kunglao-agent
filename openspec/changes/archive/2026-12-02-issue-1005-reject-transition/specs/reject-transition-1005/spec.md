# Spec Delta

## Purpose

Defines the worker_budget reject seam: a hard reject from the
worker_budget hook (the chokepoint that refused the audited beike
dispatches) lands the same durable `dispatch-reject/1` refusal row the
dispatch-gate seam writes, plus the scheduler wake event, so the
decision machine's existing feedback face transitions the state
machine (backoff below the pinned retry max, terminal at the max)
instead of re-emitting the verifier verdict forever.

## ADDED Requirements

### Requirement: A worker_budget reject lands the shared refusal row

A hard rc=2 reject from any worker_budget gate MUST append exactly one
`dispatch-reject/1` row (reason token `worker_budget.<gate>`) and one
`gate-reject` wake event, durable row first.

#### Scenario: The snapshot gate refuses a dispatch

- **WHEN** a dispatch on a live claim lacks the checkpoint marker and
  the gate hard-rejects with rc=2
- **THEN** exactly one ledger row carries `claim_ref` equal to the
  dispatched claim, `o.status` equal to `rejected`, and
  `o.class` equal to `worker_budget.snapshot`

#### Scenario: The row vocabulary is shared, not a second shape

- **WHEN** any worker_budget gate hard-rejects a dispatch
- **THEN** the row's key set is byte-identical to the dispatch-gate
  seam's reference row

#### Scenario: The telemetry face is unchanged

- **WHEN** a worker_budget gate hard-rejects a dispatch
- **THEN** the gate-telemetry row (gate `worker_budget.<gate>`, rc=2)
  still lands next to the new ledger row

#### Scenario: An allowed dispatch writes no refusal row

- **WHEN** a dispatch passes every tooth (rc=0)
- **THEN** no `dispatch-reject/1` row lands for it

#### Scenario: A failed append never changes the verdict

- **WHEN** the ledger cannot accept the row during a hard reject
- **THEN** the gate still returns rc=2 and one loud warn is recorded

### Requirement: The refusal is visible to the decision face

The feedback face MUST count the hook's rows per claim + reason, and
MUST scope a reject whose dispatch never parsed to a claim to an audit
marker that never reaches the active or exhausted sets.

#### Scenario: The namespaced reason is a plain count key

- **WHEN** the hook lands three rows with the reason
  `worker_budget.snapshot` for one live claim
- **THEN** the face reports that claim exhausted with that reason

#### Scenario: The audit marker never fires the feedback

- **WHEN** a claim-less dispatch is hard-rejected
- **THEN** the row lands under the audit marker, visible in the
  per-claim map but absent from the active and exhausted sets

### Requirement: The repeated verdict escalates instead of repeating

A fresh hook refusal MUST park the loop naming claim + refusing gate;
the same claim + reason at the pinned retry max MUST go terminal
BLOCKED; an allowed dispatch after the rejects MUST quiet the
feedback (recovery by evidence, not timeout).

#### Scenario: One refusal parks instead of re-emitting

- **WHEN** the hook has refused one dispatch on the live claim since
  the last allowed dispatch
- **THEN** the decision is PARK, the action names the claim and the
  refusing gate, and the verifier verdict is not re-emitted

#### Scenario: The retry max goes terminal

- **WHEN** the hook row plus repeats reach the pinned retry max for
  the same claim + reason
- **THEN** the decision is terminal BLOCKED whose action carries the
  disposition word and names the refusing gate

#### Scenario: A repaired gate resumes

- **WHEN** an allowed dispatch flows after the recorded rejects
- **THEN** the feedback quiets and the loop can dispatch again
