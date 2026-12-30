# loop-engineering.md — v3, the event-loop engineering document

The loop's engineering face after the demolition ruling: the heartbeat /
cron wake chain (tick runner, wake-gate wrapper, /loop prompt, durable
/loop registrar, the OS cron line, the tick-continuity standard) is
RETIRED. The event loop (`scripts/event_loop.py`) is the only wake face.
This document pins its mechanics for maintainers.

## 1. The loop is a process

The event loop lives exactly as long as its listener process. There are
no timers, no OS cron line, no tick-continuity window, and no file-mtime
liveness standard. The liveness verdicts:

- `listening(ws)` — a LIVE listener process is registered in
  `runs/.event-loop.json`. This is the DISPATCH-GATE face: a live
  orchestrator may dispatch even with refs empty (a verifier remediation
  after the last claim went terminal is exactly that).
- `armed(ws)` — listening AND refs non-empty (pending workers or open /
  in-flight claims). This is the LOOP-EXIT face: an empty ref set with an
  empty queue exits immediately (Node empty-set semantics — nothing left
  can wake it).

Killing the process IS the unregister. No teardown protocol exists.

## 2. The loop body is an MDP step

    while True:
        event = await queue.get()
        state.update(event)            # events only update state
        policy.observe(obs)            # settlement credit (mechanical)
        action = policy.sample(state)  # ONE Thompson step per turn
        if terminal(action, state): break
        execute(action)                # declared action space only

- The formal event taxonomy (`EVENTS`) is defined before the loop
  listens; `emit()` refuses unknown kinds; `register_extension` is the
  explicit escape.
- Dispatch of events goes through the declared `HANDLERS` table (input
  face). Handlers receive a read-only `HandlerContext` — they have NO
  dispatch capability by construction.
- Actions go through the declared `ACTIONS` table (output face):
  dispatch / probe / reanchor / env_repair / wait. Dispatch exists only
  as a policy-step action.
- State is a derivation-closed projection of the existing ledgers
  (experience rows, claim register, worker-status files). It never
  persists; crash recovery = rebuild the projected view + re-judge armed.
- Terminal is the only stop condition: converged / exhausted / budget /
  refs-empty.

## 3. The wake topology (who produces, who consumes)

| producer | event kinds |
|---|---|
| `scripts/eval_loop_runner.py` | run.*, dispatch.*, gate.* |
| `hooks/round_closure.py` (`emit_loop_events`) | settle.appended, worker.completed |
| `hooks/worker_budget_sinks.py` | dispatch.rejected |
| `scripts/event_loop.py` itself | loop.listener-registered / loop.listener-gone |
| monitors (stage 2) | monitor.* |

Consumption: the orchestrator session runs
`event_loop.py <ws> listen`; monitors consume
`event_loop.consume(ws, kinds="monitor.")`. The retired scheduler-events
stream (`runs/scheduler/events.jsonl` + the drain face + the staged wake
artifact) is gone — a producer with no consumer must not ship.

## 4. The gates read the loop

- dispatch gate (`check_heartbeat_alive`, kept name) —
  `event_loop.listening(ws)`; a live listener is the credential.
- analysis entry (`kunglao.py analysis`) — `event_loop.armed(ws)`,
  rc 6 on unarmed.
- kicker / scheduler session-dead gates — `not listening(ws)`.
- E2E C3 — the armed verdict must MATCH process reality (computed from
  live pids), never vouch from the registry file alone.

The legacy `runs/.heartbeat.json` credential, its continuity core
(`scripts/rlvr/liveness.py`), the tick report
(`runs/.heartbeat-tick.json`), the THINK-seat cron host and the
durable `/loop` registrar are all retired faces; their readers were
rewired in the demolition round.

## 5. Policy semantics (unchanged by the demolition)

Thompson sampling over the action space; posteriors move ONLY on
mechanically-settled credit (consecutive zero-credit settlement rows in
`runs/experience.jsonl` drive sampling toward the unstick arms — that IS
the arm-switch mechanism; no thresholds, no separate tuning face).
Budget is a ledger projection vs the spend-limit switch. Same seed +
same state = same action sequence (mechanical replay). Rewards are
mechanically triggered at settlement — zero LLM judgment anywhere in
the loop.
