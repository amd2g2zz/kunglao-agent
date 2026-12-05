# Spec Delta — growth-loop (issue #1106)

## ADDED Requirements

### Requirement: init SHALL arm the oracle case set only behind a validated client

Init MUST produce `<ws>/oracle/client.py` implementing the
`compute(params) -> dict` contract through the producer, and the case-set
arming MUST run only after the staged source loads through the runner's
own faces (the loader and the probe quality gate). A refused source MUST
land nothing and arm nothing (fail-closed), and the refusal MUST be loud.
An existing client.py MUST never be clobbered.

#### Scenario: a fresh workspace gets a runnable instrument before arming

- **WHEN** init runs on a workspace whose anchors compile
- **THEN** `oracle/client.py` exists, the loader admits it, the quality
  gate is clean, and the compiled case set is armed

#### Scenario: a broken instrument arms nothing

- **WHEN** the produced source exposes no callable compute
- **THEN** no `oracle/client.py` lands and no case files are armed

#### Scenario: hand extensions survive re-production

- **WHEN** the producer runs on a workspace with an existing client.py
- **THEN** the existing bytes are unchanged and reported as not written

### Requirement: the mint-claim action SHALL mint un-minted situational unknowns idempotently

The machine face MUST mint a proposed situational unknown as an OPEN
epistemic claim carrying its promotion gate and the entropy fields at
mint time, seeding the posterior question, idempotent by pq_id. A
proposal with fewer than two candidates MUST be refused with the reason
named, writing nothing. The trigger surface MUST be computable and a
pure read: no unknowns pending means zero minting; recomputing the
surface never mints.

#### Scenario: growth RED mints with a gate

- **WHEN** the workspace records a target-class unknown and the mint
  face runs
- **THEN** an OPEN epistemic claim with a non-empty promotion gate and
  positive standing entropy lands, and the posterior question is seeded

#### Scenario: re-mint is a no-op

- **WHEN** the mint face runs again on the same workspace
- **THEN** nothing is minted (pq_id idempotent)

#### Scenario: one-candidate questions are refused

- **WHEN** a proposed unknown carries a single candidate
- **THEN** the mint is refused with the reason named and the register is
  unchanged

### Requirement: the mint-oracle action SHALL be model-authored and machine-validated

The machine MUST NOT author oracle cases: the trigger surface
(judgeable sub-goals whose question no case targets) is a pure read.
`mint` MUST validate one model-authored case doc through the production
admission chain (the admission legality lint inside the runner's own
per-case admission) and arm only on a clean verdict; an armed case id
MUST be refused on re-mint (never clobbered), a refusal MUST name its
class and write nothing, and a successful arming MUST emit
`oracle_case_minted`.

#### Scenario: a legal authored case arms and runs

- **WHEN** a case doc carrying the quantified verification contract, a
  live hypothesis link, an update map, mutations and resolvable
  evidence refs is minted
- **THEN** the case file lands in the bank, the runner's loader admits
  it, and one `oracle_case_minted` row fires

#### Scenario: the counterfeit class is refused

- **WHEN** the authored clause matches the category-existence class
- **THEN** the mint is refused with the class named and nothing lands

#### Scenario: the trigger alone never authors

- **WHEN** the pending surface is recomputed any number of times
- **THEN** no case file is created

### Requirement: a decisive-failure settlement SHALL feed the class-level dead-end pools

A claim transition to NEGATIVE or REFUTED MUST record one class-level
dead end attributed to the claim (method family resolved from its
dispatch observations), deduped per (class, family, claim,
claim-terminal), fail-open (the emit never moves the applied
transition). A claim that never dispatched MUST record nothing.

#### Scenario: the refuted claim lands in the pool

- **WHEN** a dispatched claim settles REFUTED
- **THEN** one negative row carries the claim ref and the dispatch's
  method family, and the family's dead-end pool gains failure mass

#### Scenario: replay writes one row

- **WHEN** the claim-terminal face runs twice for the same claim
- **THEN** exactly one negative row exists

#### Scenario: the undispatched honest gap

- **WHEN** a claim that never dispatched settles REFUTED
- **THEN** no negative row is written and the transition still applies

### Requirement: candidate cards and lessons SHALL promote only with two independent observations

A card group holding fewer than two settled observations MUST be held
back from the injection bank (named in the refresh summary); a lesson
signature holding fewer than two independent analyses MUST queue for
the reflect loop with reason `single-observation` instead of promoting
into the library. The floor is the fixed constant two — no tunable
parameter enters.

#### Scenario: a one-observation card stays a candidate

- **WHEN** one settled task row backs a card group
- **THEN** no card is minted and the held-back group is named

#### Scenario: a single-analysis lesson queues

- **WHEN** one closed-loop analysis with complete trigger precision
  aggregates alone
- **THEN** no library lesson is written and the queue carries the
  single-observation entry
