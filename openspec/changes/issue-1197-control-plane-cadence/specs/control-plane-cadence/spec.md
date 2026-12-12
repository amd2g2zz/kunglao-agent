# issue-1197-control-plane-cadence — delta spec

## ADDED Requirements

### Requirement: A worker completion or fired deadline SHALL consume exactly one wake

The decision loop SHALL record exactly one decision turn for each
consumed one-shot wake event (`settle.appended` / `worker.completed` from
the SubagentStop closure, `worker.reap-window` from the fired deadline),
and a duplicate delivery of the same row SHALL NOT produce a second
decision.

#### Scenario: a subagent stop produces the next decision

- **WHEN** the SubagentStop closure emits `settle.appended` and the loop
  consumes it
- **THEN** exactly one `decision_turn` metric row is appended with
  `source = settle.appended`, and a re-delivery of the same row appends
  none

#### Scenario: no periodic mechanism is introduced

- **WHEN** the wake instrument is inspected
- **THEN** it schedules nothing (no cron, no tick, no auto-renew); the
  only wake sources remain the existing event bus and the one-shot
  deadline

### Requirement: An inter-turn gap over five minutes while work exists SHALL alarm loudly

The decision loop SHALL append a `wake_gap_alarm` metric row and a
canonical klog row when the gap since the prior decision turn exceeds
five minutes while dispatchable work exists, or when a consumed wake
event reaches its decision later than five minutes after the event.

#### Scenario: a six-minute gap with a dispatchable claim

- **WHEN** the prior decision was six minutes ago and a claim is
  dispatchable
- **THEN** the turn asserts `alarm=true`, appends the alarm metric row,
  and emits the `wake_gap_alarm` klog row naming the gap and the
  dispatchable count

#### Scenario: a quiet loop with no dispatchable work stays silent

- **WHEN** the gap exceeds five minutes while no claim is dispatchable
- **THEN** no alarm row is written

### Requirement: Analysis-side cost SHALL count worker spend, never report 0 while workers ran

The cockpit analysis side SHALL be the worker transcripts' input tokens
plus cache-read tokens plus output tokens; the machine:analysis ratio
SHALL be machine input over that total. A sample with no analysis-side
row SHALL be marked `analysis_blind` and SHALL NOT alarm.

#### Scenario: worker input spend makes the analysis side non-zero

- **WHEN** a session's worker transcript carries input and output usage
  rows but no output-only sample yet
- **THEN** `analysis_total_tokens` is non-zero and the ratio is the
  machine input over the worker spend

#### Scenario: the pre-worker window is blind, not a 1e7 ratio

- **WHEN** no worker transcript exists yet
- **THEN** the face carries `analysis_blind=true`, `alarm=false`, and no
  cockpit alarm row is emitted

### Requirement: The control-plane cost breaker SHALL refuse dispatch by name

Dispatch admission SHALL enforce `machine <= analysis × k` as a runtime
-switched policy whose constant `k` is recorded (default 2.0). A tripped
breaker SHALL refuse the dispatch with the named reason
`worker_budget.costbreaker` and a durable dispatch-reject row; disabling
the switch SHALL be the recorded escape.

#### Scenario: overhead beyond the breaker bound

- **WHEN** a fresh cockpit sample shows machine input greater than
  `analysis_total × k`
- **THEN** the next dispatch is refused with `REJECT costbreaker`, the
  refusal is recorded, and the repair guidance names the switch and the
  cockpit face

#### Scenario: cold start and stale samples fail open

- **WHEN** the cockpit face is absent, stale, or analysis-blind
- **THEN** admission proceeds (no fabricated trip)

### Requirement: Every lawful envelope emitter SHALL emit the v2 action tuple

Every lawful dispatch-emitter path SHALL emit a version-2 envelope
carrying non-empty `action_type`, `context_recipe`, `verification_mode`
and `control` (plus `tier` / `agent` where the path dispatches an agent).
The path set SHALL be pinned per path, and an end-to-end
decide → dispatch → worker-start scenario SHALL pass the real admission
battery without an `envelope_v1_shape` defect.

#### Scenario: the decide-face run_chain plan names the v2 tuple

- **WHEN** a chain plan is authored
- **THEN** its dispatch action carries the version-2 action tuple

#### Scenario: dispatch_act and remediation emitters carry the tuple

- **WHEN** the worker, verifier, redteam, distill, expand or
  `DispatchRequest` emitter builds an envelope
- **THEN** all four v2 action fields are non-empty

#### Scenario: decide to worker start passes the battery

- **WHEN** the decide face produces a chain plan, the plan's dispatch
  envelope is used as the prompt, and admission runs
- **THEN** the battery allows, registers the worker, and no
  `gate_error:envelope_v1_shape` warning is emitted
