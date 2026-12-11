# sessionstart-auto-arm — design

## Shape

The arm face is a side effect of the existing SessionStart payload hook
(`hooks/session_start.py::main_with_payload`), not a new process owner:

- resolve the workspace exactly as the rest of the payload face does
  (`ws_layout.resolve_payload_ws`);
- require an analysis workspace: the layout-aware claim register file is
  present (`env_manifest.layout_conventions`);
- skip when `event_loop.listening(ws)` reports a live listener — the
  idempotency guard is process liveness, not a marker file, so a crashed
  session can never suppress the next auto-arm;
- otherwise spawn the blocking runner detached and wait, bounded, for
  its self-registration.

Helper functions stay private in `hooks/session_start.py` (no new module,
no new wiring surface). The strategy-resume block was extracted to
`_inject_strategy` so the long-baselined `main_with_payload` does not
grow (the structure ratchet only fails NEW debt, not shrinks).

## Spawn shape

```
[sys.executable, <skill_root>/scripts/event_loop.py, <ws>, "listen",
 "--session", <payload session_id>]
```

- `sys.executable` is the uv-managed interpreter of the hook invocation
  (canonical `uv run --project <skill_root>` and deploy-mode
  `uv run --project <ws>/.claude` both resolve an environment that can
  import `event_loop`); `<skill_root>/scripts/` is the sibling `scripts/`
  tree in both install shapes because hooks and scripts deploy together.
- POSIX `start_new_session=True`; Windows
  `CREATE_NEW_PROCESS_GROUP` — the hook's exit never signals the runner.
- stdin `DEVNULL`; stdout and stderr append to
  `runs/event-loop-listener.log` (the runner's own diagnostics stay with
  the workspace).
- cwd = workspace.

## Credential and the bounded wait

`run_loop` calls `register_listener` before it enters the wait loop, so
the spawned pid on disk is the same liveness credential the dispatch
gate reads (`event_loop.listening`). Spawn returns before that write, so
the hook polls `listening(ws)` for up to 5 s (50 ms steps) and only
returns after the credential lands; this closes the session-start race
where the first dispatch could run before registration.

A child that exits with rc 0 without registering settled cleanly (the
loop's refs-empty exit — nothing to arm) and is not a warning. A child
that is still absent at the deadline (or exited nonzero) records the
canonical warn `session_start_listener_unregistered` naming the log; the
hook still exits 0.

## Fail-open

Every arm-face error (analysis probe, event-loop import, spawn, wait)
is caught at the face boundary and recorded through the canonical
`kunglao_log.warn` (`session_start_listener_*`). SessionStart never
breaks, and the rest of the hook (arm/renew/constitution/strategy/
compact-note delivery) is unaffected.

## Session identity

`--session` carries the Claude `session_id` from the SessionStart
payload; absent/blank falls back to `default`. The auto-armed runner is
the session's listener, so the manual `register` fallback should use a
distinct id when it is invoked beside it.
