## ADDED Requirements

### Requirement: Terminal conditions SHALL deliver the task verdict

When the loop reaches a terminal judgment (CONVERGED / budget exhausted /
all refs empty) the production code SHALL run the terminal delivery without
LLM judgment: run the mechanical oracle cadence, write
`evidence/verdict.json` from `verdict_scorer.score_workspace` (schema v11,
source `verdict-scorer`), invoke the completion judge, record the task
rollout rows so `task_signals` carries `oracle_verdict`, and write the
durable terminal record `runs/terminal-delivery.json`.

#### Scenario: A converging mission delivers a full verdict

- **WHEN** the decide face's terminal judgment fires on a workspace whose
  claims are terminal
- **THEN** `evidence/verdict.json` exists with `_meta.source ==
  "verdict-scorer"` and the per-PQ entries, the completion judge is invoked
  and its rc recorded, and the task rollout row carries `oracle_verdict`
  from the machine oracle status
- **AND** `runs/terminal-delivery.json` records `status: delivered`

#### Scenario: Every refs-empty loop exit delivers the terminal state

- **WHEN** a decide or listener loop exit finds no refs left and the
  register is fully terminal, but no completed delivery exists
- **THEN** that exit runs the same terminal delivery: `evidence/verdict.json`
  and `runs/terminal-delivery.json` (`status: delivered`) are written
- **AND** an already-delivered mission is not delivered twice, and a
  register still showing non-terminal claims is left to the Stop
  interlock's partial delivery

#### Scenario: Delivery failures are loud, never silent

- **WHEN** the verdict cannot be scored or written
- **THEN** the terminal record carries `status: blocked`/`failed` with the
  cause and one stderr line is emitted; the loop exit still returns its
  terminal code

### Requirement: A stalled queue SHALL end in a partial delivery

A session that cannot settle all claims SHALL NOT end silently. The Stop
interlock SHALL write a schema-valid partial verdict whose per-PQ entries
keep the answered/unresolved split (`analysis_verdict.unresolved`,
`delivery.partial: true`) and a loud terminal record naming every claim.

#### Scenario: Undelivered claims at Stop

- **WHEN** the Stop hook fires with non-terminal claims in the register
- **THEN** the partial verdict and `runs/terminal-delivery.json`
  (`status: partial`) are written and one unified-log row per claim names
  the partial state

### Requirement: The completion interlock SHALL be TTL-independent for queued work

With non-terminal claims, the Stop hook SHALL refuse the stop with a loud
block (registered exit code `UNDELIVERED = 8`) regardless of whether the
hook activation is active or expired. Expiry SHALL keep its #613 semantics:
one-shot slept marker + warning, no auto-renew, no state write.

#### Scenario: Expired activation with queued work

- **WHEN** the activation is expired and the register still holds
  non-terminal claims
- **THEN** the shim writes the partial delivery, emits the expiry warning,
  leaves `.hook_state.json` byte-identical, and blocks with
  `UNDELIVERED`

#### Scenario: Active hook with queued work

- **WHEN** the activation is active and the register still holds
  non-terminal claims
- **THEN** the shim blocks with the same partial delivery

#### Scenario: Delivered mission or explicit pause

- **WHEN** the mission is fully delivered with an expired activation, or the
  operator explicitly paused the gate (even when the activation window has
  since expired)
- **THEN** the Stop passes through as before
