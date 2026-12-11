# sessionstart-auto-arm — SessionStart auto-arms the event-loop listener

## Why

Live rc5 session (#1165): claims existed and convergence had work, but the
event loop was UNARMED and every dispatch was REJECTed ("check the
listener process") until somebody hand-ran a resident
`event_loop.py <ws> listen`. The control plane starved the work plane.

Root cause: `hooks/session_start.py` armed the completion gate and
re-injected strategy but never started the listener. Liveness is PROCESS
liveness: `armed` = a live listener pid registered AND refs non-empty;
`register` only stamps the calling process (a hook one-liner exits, so
its row is stale the moment it is written), and `listen` is the blocking
runner that self-registers. The only way to arm was a manual, resident,
detached process — undiscoverable and unrun in real sessions.

Owner ruling (2026-12-10): the SessionStart hook SHOULD auto-arm — at
analysis and resume time.

## What Changes

- `hooks/session_start.py` gains the auto-arm face in the registered
  payload path: when the resolved workspace is an analysis workspace
  (claim register present) and no live listener is registered, spawn a
  DETACHED `event_loop.py <ws> listen --session <session_id>` runner
  (own session/process group, stdin closed, stdout+stderr appended to
  `runs/event-loop-listener.log`). The child self-registers its pid —
  the liveness credential.
- Idempotent: a live listener (any session) is the skip condition; no
  duplicate runner is ever spawned.
- Fail-open: a spawn failure records one canonical warn and the hook
  still exits 0 — SessionStart never breaks.
- Disclosure: the analysis skill's loop-entry step and the resume face
  state that SessionStart auto-arms, keeping the manual
  `listen`/`register` command as the fallback.

## Non-goals

- No cron, timer, or tick-continuity mechanism — liveness stays process
  liveness.
- No new event-loop action, registry schema, or liveness credential file.
- No change to `register`/`listen` semantics or to the dispatch gate.
