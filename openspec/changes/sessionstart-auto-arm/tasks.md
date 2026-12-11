# sessionstart-auto-arm — tasks

## 1. RED

- [x] 1.1 `tests/test_session_start_auto_arm_1165.py`: the payload
      matrix (startup / resume / clear / compact) spawns exactly one
      listener with the payload session id; a live listener is never
      duplicated; non-analysis and unresolved workspaces never spawn;
      the spawn argv is `[sys.executable, scripts/event_loop.py, <ws>,
      listen, --session, <id>]` with detached flags, stdin closed, and
      stdout+stderr appended to `runs/event-loop-listener.log`; a spawn
      failure is fail-open rc 0 through the canonical warn; after the
      spawn's self-registration `armed` is true and the dispatch gate's
      heartbeat probe admits dispatch (the starvation state cannot recur
      at session start). One real-spawn smoke is opt-in
      (`KUNGLAO_REAL_SPAWN_SMOKE=1`), skipped in CI.

## 2. GREEN — hook arm face

- [x] 2.1 `hooks/session_start.py::_auto_arm_listener`: analysis
      workspace probe (layout claim register), live-listener idempotency
      guard, detached spawn, bounded registration wait, clean-exit
      tolerance, canonical-warn fail-open.
- [x] 2.2 `_spawn_listener` / `_await_listener` / `_listener_session`
      helpers; `_inject_strategy` extraction keeps `main_with_payload`
      from growing.

## 3. Disclosure

- [x] 3.1 `skills/analysis/SKILL.md` loop-entry step states
      SessionStart auto-arms and keeps the manual listener as fallback.
- [x] 3.2 `skills/resume/SKILL.md` rc-1 row states the same fallback.

## 4. Verification

- [x] 4.1 The new suite plus the existing session/hook/event-loop and
      skill/doc pin suites pass.
- [x] 4.2 `devkit/quality_gates.py 1 3 4 8 9 --quiet` ALL-PASS;
      `devkit/wiring_gate.py check --base origin/dev` clean;
      `deploy_manifest.py --write` then `--verify`; openspec strict
      validation; ruff; staged whitespace check.
