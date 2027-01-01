# rollout-chain-contract Specification

## Purpose
Defines the orchestrator-facing contract for rollout chains — the unit of decision and work — and the obligation that the shipped instruction surface states that contract consistently with the mechanism that enforces it.

## Requirements

### Requirement: The decision unit SHALL be one rollout chain

A convergence decision SHALL produce one rollout chain plan carrying the claim, the method family and the prior-chain evidence (`prior_chains`). The chain SHALL execute as one `run_chain` step by the single worker (dispatch is its internal first step), never as a bare dispatch decision. A chain plan SHALL be recorded as a `chain-decision/1` row before its execution.

#### Scenario: A dispatchable claim yields a chain plan, not a bare action

- **WHEN** the loop has a dispatchable claim and no open chain
- **THEN** the recorded decision names the claim, the method family and the prior-chain evidence, and the `run_chain` step executes with that claim and family

#### Scenario: A session with in-chain work does not mint a second decision

- **WHEN** a chain is open and its step is still in flight
- **THEN** no new chain plan is produced; the step-action policy handles the turn

### Requirement: At most one chain SHALL be open at a time

The loop SHALL refuse to bind a new chain while any chain is open; a new chain decision becomes legal only after the open chain reaches a terminal status and its settlement obligation is satisfied.

#### Scenario: Open chain blocks the next decision

- **WHEN** an earlier chain is still open
- **THEN** the chain-decision path returns no plan and the loop continues on the step-action path

#### Scenario: A closed chain reopens the decision path

- **WHEN** the open chain reaches a terminal status
- **THEN** the next turn may bind a new chain to the next dispatchable claim

### Requirement: Chain completion SHALL require a terminal, a step and settled credit

A chain SHALL count as complete only with a non-open terminal status, at least one executed step, and either a censored terminal or a settled `task/<claim>` ruling row for its claim. A session that recorded a chain decision but produced no complete chain SHALL be refused at the Stop boundary.

#### Scenario: Stepless or unsettled chain refuses completion

- **WHEN** a chain decision is recorded and the only chain is open, stepless or unsettled
- **THEN** the Stop boundary blocks with a retry reason instead of certifying completion

#### Scenario: A censored terminal is a legitimate settle

- **WHEN** a chain terminates censored after at least one step
- **THEN** the completion requirement is satisfied without a solved credit row

### Requirement: Next-chain selection SHALL be conditioned on prior settled chains

The method family of a new chain SHALL be drawn by the experience sampler conditioned on settled credit of prior chains, never by mean-argmax. With no declared candidate support the draw SHALL fall back to the registered method-family vocabulary and mark the source `cold_registry`.

#### Scenario: Settled credit moves the next family draw

- **WHEN** prior chains have settled credit for a situation signature
- **THEN** the next chain's family is drawn from the posterior that those settlements updated

#### Scenario: Cold start samples the registry under the flat prior

- **WHEN** no declared candidate support exists
- **THEN** the family is drawn from the registered vocabulary under the Beta(1,1) prior and the decision records `prior_source: cold_registry`

### Requirement: Chain evidence SHALL be sealed

Chain rows SHALL carry the learning seal; rows that are unsealed or fail seal verification SHALL NOT be consumed as evidence by the decision, settlement or completion faces.

#### Scenario: A forged or unsealed row is not evidence

- **WHEN** the chain ledger contains a row whose seal does not verify
- **THEN** the decision and completion faces ignore it and the chain does not satisfy any completion requirement

### Requirement: The instruction surface SHALL state the chain contract

The shipped orchestrator instructions SHALL state the decision unit, the one-open-chain bound, the `run_chain` execution rule (the single worker executes the chain; dispatch is internal), the completion requirement, the next-chain conditioning and the seal boundary, and SHALL direct the session to consume recorded chain decisions.

#### Scenario: The analysis flow names the chain decision

- **WHEN** an orchestrating session follows the analysis flow
- **THEN** the flow tells it to read the recorded chain decision and execute that claim and method family, not to dispatch a bare action

### Requirement: The instruction surface SHALL be drift-checked against the mechanism

A mechanical check SHALL fail when the instruction surface and the enforcing code disagree on the chain vocabulary or contract constants, so the documentation cannot silently fall behind the mechanism again.

#### Scenario: Vocabulary drift fails the check

- **WHEN** the code's chain decision schema, action space or completion condition changes without the instruction surface being updated
- **THEN** the check fails and names the missing or stale term

#### Scenario: The check passes on a consistent surface

- **WHEN** the instruction surface names the same schema, action set and completion condition as the code
- **THEN** the check passes without requiring edits
