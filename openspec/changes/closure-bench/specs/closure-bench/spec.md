# closure-bench — delta

## ADDED Requirements

### Requirement: A1 — init's oracle cases SHALL be armed and admitted

`kunglao-init` SHALL arm one oracle case per primary question, and every
compiled case SHALL be accepted by the `oracle_case_admission` lints (a
retired/refused compiled case makes the reward channel dead at birth).
Owner: P0 #1198.

#### Scenario: fresh init yields admitted cases

- **WHEN** init runs on a task_spec with primary questions and a success
  criterion
- **THEN** each compiled `oracle/cases/*.yaml` is in the armed set and the
  admission pass lists no refusal for it

### Requirement: A2 — the feeder SHALL write the weak multi-family prior

The intake/loop feeder SHALL write `runs/llm-prior.json` (`llm-prior/1`)
with at least two registered method families and weak total Beta mass.
Owner: #1168.

#### Scenario: the production feeder seeds the prior

- **WHEN** `pq_claims.seed_from_task_spec` runs on a task_spec workspace
  without a seed prior
- **THEN** `runs/llm-prior.json` exists with >= 2 families and weak mass

### Requirement: A3 — every dispatch SHALL pass the v2 admission battery

Each scheduled dispatch SHALL carry a v2 envelope and SHALL pass the full
worker_budget + dispatch_gate admission battery; the worker executor SHALL
start. Owner: #1197.

#### Scenario: the scripted worker starts behind the battery

- **WHEN** a v2 envelope is admitted for a dispatchable claim
- **THEN** both hooks allow, the claims transaction commits, and the
  scripted executor runs the worker's sanctioned writes

### Requirement: A4 — the arm key SHALL be the effective executed arm

The dispatch observation's `arm_key` SHALL be built from the effective
arm: the sampled recipe when the recipe sampler wins, the dispatch's real
tier, and the effective verification mode. Owner: P2 #1201.

#### Scenario: sampled recipe and real tier reach the arm key

- **WHEN** an observation row records a sampled recipe and a tier-1
  dispatch
- **THEN** the arm key's recipe dim equals the sampled recipe and its tier
  dim equals 1

### Requirement: A5 — a missing v2 field SHALL be loud

A dispatch missing a v2 action field SHALL either be refused or land an
observation row marked `arm_defaulted` with one warn. Silent defaults
SHALL NOT exist. Owner: P2 #1201.

#### Scenario: the missing field is visible

- **WHEN** a v2 envelope omits `verification_mode`
- **THEN** the battery refuses it or the observation row carries
  `arm_defaulted` (with a warn naming the gap)

### Requirement: A6 — credited rows SHALL carry cost and the family cost prior SHALL learn

After at least two settled rounds, credited q-cell rows SHALL carry a
finite non-negative `cost_t`, and `family_cost_prior` for a settled
family SHALL name `settled-median` as its source. Owner: P2 #1201.

#### Scenario: settled history reprices the family

- **WHEN** two rounds have settled with cost observations at the task-open
  anchor
- **THEN** the credited rows carry `cost_t` and the family cost prior's
  source is `settled-median`

### Requirement: A7 — credit SHALL vary across arms

Q-cell credit rows SHALL exist with variance across at least two arms.
Owner: P2 + #1168.

#### Scenario: success and failure rounds bank different arms

- **WHEN** the round schedule settles success and failure rounds under
  different drawn families
- **THEN** the settlement-source credit rows name >= 2 arms with >= 2
  distinct credit values

### Requirement: A8 — settlement credit SHALL move the Thompson policy

The production settlement event SHALL reach `ThompsonPolicy.observe` so
the policy's alpha/beta move after credits. Owner: P2.

#### Scenario: a settled round moves the posterior

- **WHEN** the loop consumes the round's settlement events
- **THEN** at least one credit-bearing observation moves the policy
  posterior

### Requirement: A9 — credit history SHALL change the selection

Given the same seed and state, the DTS selection replayed WITH credit
history and against a CREDIT-STRIPPED control SHALL choose a different
claim. Owner: #1168/P2.

#### Scenario: credit changes the chosen claim

- **WHEN** a credit observation banks on a still-dispatchable claim and
  `select_claims` runs with the workspace's sealed rows and with
  `rows=[]` under the same seed
- **THEN** the chosen claims differ, and the stripped control is stable
  across a replay

### Requirement: A10 — oracle cadence SHALL produce a verdict the settlement carries

The cadence SHALL run against the armed case set and write decisive
`oracle-status` case statuses; the settlement signal SHALL carry the
`oracle_verdict` word. Owner: P0 #1198.

#### Scenario: cadence answers and the signal carries it

- **WHEN** the case set is loadable and the fixture client runs
- **THEN** `runs/oracle-status.json` holds pass/fail statuses and the
  task settlement signal's `oracle_verdict` equals the status verdict

### Requirement: A11 — the terminal delivery path SHALL write the verdict

A production caller of `verdict_scorer.score_workspace` SHALL exist and
the terminal path SHALL write `evidence/verdict.json` (v11, source
`verdict-scorer`); the completion judge SHALL be invoked on the delivered
workspace and SHALL pass; the task rollout row SHALL carry
`oracle_verdict=pass`. Owner: P1 #1199.

#### Scenario: a converged run delivers

- **WHEN** the production terminal faces run on a terminal workspace with
  a passing oracle
- **THEN** `evidence/verdict.json` exists, the judge passes on the
  delivered workspace, and the task rollout row carries the pass signal

### Requirement: A12 — a stalled queue SHALL end in partial delivery, never silence

A claim scripted to stall SHALL end the run with a partial-delivery
verdict and a loud terminal record; the session SHALL NOT end silently at
"stalled 2". Owner: P1 #1199.

#### Scenario: the stalled queue is delivered loudly

- **WHEN** a dispatched claim never returns and the loop is terminal
- **THEN** a partial-delivery verdict exists and a durable terminal
  record names the stall

### Requirement: A13 — the guards SHALL hold

Expiry SHALL stay loud with no auto-renew (renewal is orchestrator-owned);
the deadline wake SHALL be one-shot; the experiment replay SHALL be
byte-identical under the fixed seed (ids/timestamps normalized). Owner:
#613 + wake contract.

#### Scenario: expiry is loud and renewal is explicit

- **WHEN** the activation state is expired
- **THEN** the strict check returns false, writes the one-shot sleep
  marker and warns, and the state file is not rewritten by the check

#### Scenario: the deadline wake fires once

- **WHEN** the armed deadline becomes due and the due timer fires
- **THEN** the wake file is consumed to `.fired` and is not due again

#### Scenario: the replay is byte-identical

- **WHEN** the experiment core runs twice with the same seed
- **THEN** the normalized structural digests are identical

### Requirement: A14 — the task reward SHALL be red/green aligned

When the oracle answered, the task rollout row's reward SHALL be positive
on pass and non-positive on fail; it SHALL NOT be NEUTRAL. Owner: P0+P1.

#### Scenario: the oracle verdict settles the band

- **WHEN** the task row is settled with `oracle_verdict=pass` and a
  passing terminal status
- **THEN** the reward is 1.0 / `SETTLED_GREEN`; with `fail` and a failing
  terminal status it is 0.0 / `SETTLED_RED`

### Requirement: v3 — the acceptance instrument SHALL run the real agent

The release-train acceptance SHALL be a headless Claude Code session
that loads the kunglao-agent plugin and runs the keygen-challenge fixture
against the real behavioral oracle. The scripted closure/learning
benches SHALL remain fast contract tests, not the acceptance criterion.

#### Scenario: the real skill drives the task

- **WHEN** the acceptance driver launches the session
- **THEN** the session loads the plugin's kunglao-agent skills and runs
  the task in a temp workspace

### Requirement: v3 — the driver SHALL launch the session under caps

The driver SHALL prepare a temp workspace with the real `kunglao-init`
and launch `claude -p` with a restricted allowlist, no bypassed
permissions, and a hard timeout, assistant-turn cap and budget cap. The
exact CLI line SHALL be recorded for reproducibility.

#### Scenario: the session starts under caps

- **WHEN** the driver launches the live session
- **THEN** the workspace is temp, the plugin is loaded, and every cap and
  the exact CLI line are recorded

### Requirement: v3 — the report SHALL carry the outcome and telemetry

The `live-bench/1` report SHALL carry the behavioral oracle outcome,
verdict delivery, wall time, tokens/cost (or the stream-based estimate
when the run was killed), dispatches/rejects/stalls, learning signals
and the transcript path. A run SHALL pass only when the oracle passes
AND the verdict is delivered.

#### Scenario: one informational live run is reported honestly

- **WHEN** the first live run completes, times out, or is capped
- **THEN** the report records the outcome, cost (or its estimate),
  telemetry and the transcript path, and a failed run is reported as a
  failed run
