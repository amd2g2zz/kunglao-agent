# sessionstart-auto-arm — delta spec

## ADDED Requirements

### Requirement: SessionStart SHALL spawn a detached listener for an unarmed analysis workspace

When the SessionStart hook resolves an analysis workspace (the layout
claim register file is present) and no live listener is registered, it
SHALL spawn a detached `event_loop.py <workspace> listen --session
<session_id>` runner, where `session_id` is the Claude session id from
the hook payload.

#### Scenario: An unarmed analysis session starts

- **WHEN** SessionStart fires for a workspace carrying a claim register
  and `event_loop.listening` reports no live listener
- **THEN** exactly one `listen --session <session_id>` runner is spawned
  in its own session/process group, with stdin closed and
  stdout+stderr appended to `runs/event-loop-listener.log`

### Requirement: The hook SHALL wait, bounded, for the listener credential

The hook SHALL NOT return while the spawned runner's self-registration
is still landing: it SHALL poll `event_loop.listening` for a bounded
window. A runner that exits cleanly without registering (refs-empty
settle) SHALL NOT warn; an absent runner at the deadline or a nonzero
exit SHALL record the canonical degrade warn.

#### Scenario: The listener self-registers

- **WHEN** the spawned runner registers its live pid within the wait
  window
- **THEN** the hook reports the auto-arm and returns 0

#### Scenario: The dispatch gate admits after the auto-arm

- **WHEN** the auto-armed listener has registered its live pid and the
  workspace has pending refs
- **THEN** the dispatch gate's heartbeat probe (`event_loop.listening`)
  admits dispatch — the UNARMED-with-pending-work starvation cannot
  recur at session start

### Requirement: Auto-arm SHALL never duplicate a live listener

The live-listener probe SHALL be the skip condition: a workspace with
any live registered listener SHALL NOT spawn another runner and SHALL
leave the existing listener rows untouched.

#### Scenario: A session starts with a live listener

- **WHEN** SessionStart fires and a live listener is already registered
- **THEN** no runner is spawned and the listener registry is unchanged

### Requirement: Auto-arm SHALL be analysis-workspace only

A resolved workspace without a claim register SHALL NOT spawn a
listener, and an unresolved payload SHALL keep the payload face's
silent exit-0 behavior.

#### Scenario: A non-analysis kunglao workspace starts

- **WHEN** SessionStart resolves a workspace through `.hook_state.json`
  but no claim register exists
- **THEN** no listener is spawned

### Requirement: Auto-arm SHALL be fail-open

A spawn or arm-face failure SHALL record one canonical
`kunglao_log.warn` naming the failure and SHALL leave the SessionStart
hook at rc 0; the remaining hook faces SHALL still run.

#### Scenario: The listener spawn fails

- **WHEN** the spawn raises an error
- **THEN** the canonical warn `session_start_listener_spawn` is recorded,
  no listener row is fabricated, and the hook returns 0 with the rest
  of its faces applied

### Requirement: The instruction surfaces SHALL state the auto-arm

The analysis skill's loop-entry step and the resume face SHALL state
that SessionStart auto-arms the listener and SHALL keep the manual
`listen`/`register` command as the fallback.

#### Scenario: An operator reads the loop-entry guidance

- **WHEN** the analysis or resume skill instruction surface is read
- **THEN** it names SessionStart auto-arm and the manual listener
  fallback
