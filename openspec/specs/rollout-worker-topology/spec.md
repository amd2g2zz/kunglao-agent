# rollout-worker-topology Specification

## Purpose
Defines the single-worker execution topology: one rollout-chain executor performs all analysis work, method guidance lives as playbooks, and specialist claim routing is retired.

## Requirements

### Requirement: One analysis worker SHALL execute every rollout chain

All analysis work SHALL be executed by `kunglao-worker`; no stage-specialist analysis agent SHALL exist or be dispatched. Role agents (kunglao-redteam, kunglao-settler, kunglao-init-worker, verdict-scorer) SHALL remain available only at their own protocol gates, never for claim execution.

#### Scenario: A chain's work goes to the single worker

- **WHEN** a rollout chain is executed
- **THEN** its work targets `kunglao-worker` and no specialist analysis agent exists in the roster

#### Scenario: Role agents are gate-only

- **WHEN** a role agent is dispatched
- **THEN** it acts at its own gate (verification, settlement, init, verdict) and never as the chain's analysis executor

### Requirement: Method guidance SHALL live as playbooks

The retired specialists' method guidance SHALL live under `references/methods/` as playbooks indexed by one `_INDEX.md`. The worker's plan SHALL name the playbook its chain's method family selects, and one chain SHALL follow one family.

#### Scenario: The plan names its playbook

- **WHEN** the worker writes its plan for a chain
- **THEN** the plan names the `references/methods/` playbook matching the chain's family

#### Scenario: One chain does not fan out across methods

- **WHEN** a different approach is needed mid-chain
- **THEN** it is a new chain (a new decision), not a fork inside the current one

### Requirement: Specialist claim routing SHALL be retired

The capability router SHALL emit no worker recommendation (`agent_type` absent/None), and the agenttype gate SHALL be dormant: role agents SHALL be excluded from the routing table and a dispatch SHALL never be rejected for choosing `kunglao-worker`.

#### Scenario: The router recommends no worker

- **WHEN** the capability router evaluates any claim and feature set
- **THEN** it returns no agent type

#### Scenario: The agenttype gate admits the single worker

- **WHEN** a dispatch names `kunglao-worker`
- **THEN** the agenttype gate passes it (no specialist table, nothing to deviate from)

### Requirement: The init role table SHALL mirror the roster

The workspace role table SHALL be derived from the agent roster and SHALL refuse initialization when a dispatch-table entry has no agent definition (the existing fail-closed check keeps the table honest after this retirement).

#### Scenario: A stale role-table entry refuses init

- **WHEN** a `ROLE_DISPATCH` entry names an agent with no `agents/<name>.md`
- **THEN** init refuses with a template-defect error instead of rendering a table hole
