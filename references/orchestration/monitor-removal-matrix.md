# Monitor-stack removal matrix (Issue 1001)

Audit tree: `dev b08b98ad` (worktree `.worktrees/issue-1001`).
Scope: the monitor/heartbeat/watchdog/kicker candidates named in Issue 1001
section C, after the event-loop topology replaced the heartbeat stack.

## Method

`git grep -n "<name>" -- scripts/ hooks/ tests/ devkit/ skills/ references/
tools/ templates/ agents/ .claude/` plus a full-tree sweep, then each
non-test hit classified:

- **production consumer** — an import/call, a `mechanisms.yaml` registry
  entry, a hook-registration path (`hook_activation.py`,
  `wire_up_settings.py`, `hooks_selfcheck.py`), or a CLI/deploy target;
- **descriptive** — comments, README/docs prose, and baseline ledgers.

A module is removable only with **zero production consumers**, including the
dispatch surfaces (`.claude/agents`, skills, `tools/`, `templates/`,
`mechanisms.yaml`) that bind by path rather than by import. Time-based
liveness was the old stack's premise; the event loop's premise is process
liveness, so a watchdog with no event-first consumer is dead by construction.

## Matrix

| Candidate | State on this tree | Production consumers (audited) | Verdict / replacement |
|---|---|---|---|
| `heartbeat_loop_prompt.py` | removed (`5a8a8f20`) | none (deleted with the topology) | one-shot rollout deadline wake: `scripts/rollout_timer_wake.py` → `rlvr.rollout_timer_host.deadline_wake_face` |
| `heartbeat_tick.py` | removed (`5a8a8f20`) | none | event loop beat faces (`scripts/event_loop.py`: `_settle_beat_faces`, `_poll_faces`) + the due-timer wake |
| `heartbeat_touch.py` | **script** removed (`5a8a8f20`); **hook retained** at `hooks/heartbeat_touch.py` | hook: `hook_activation.py:1138,1272`, `wire_up_settings.py:73`, `hooks_selfcheck.py:64`, `mechanisms.yaml:108` | retained: event-driven per-tool-use liveness refresh; never wakes the model |
| `heartbeat.py` (continuity) | removed (`84e8320b`) | none | `event_loop.py register/listening/armed`; `hook_activation.py --renew` keeps the 30-min TTL |
| `rlvr/liveness.py` (tick window) | removed (`84e8320b`) | none | `event_loop.listening()` / `armed()` (process liveness + refs) |
| `external_kicker.py` | removed (`98dcfd2c`) | none | event-loop wake queue; dispatch gate `check_heartbeat_alive` |
| `heartbeat_wake_gate.py` | removed (`5a8a8f20`) | none (doc refs corrected in this change) | listener registration (`event_loop.py register`); no OS cron |
| `scheduler_events.py` | removed (`84e8320b`) | none | `event_loop.py` taxonomy + registry + `WakeQueue` |
| `scheduler_watch.py` | removed (`84e8320b`) | none | `event_loop.py` `consume()` / `WakeQueue` |
| `loop_watchdog.py` | **removed in this change** | zero: no import, registry entry, hook path, or CLI; only tests, README/docs prose, the deploy manifest, and baseline ledgers referenced it | event-first wake queue (no polling predicate) + learned rollout timer |
| `watchdog_interval.py` | **removed in this change** | zero: its only consumer was `loop_watchdog.py`; the `WATCHDOG_*` derivation constants in `liveness_policy.py` were used only by these two files and are removed with them | learned timer budget (`rlvr.rollout_timer`, clamp 15–480 min) |
| `slot_monitor.py` | retained | `mechanisms.yaml:205` (registered mechanism, tick/parked, zero-LLM pass), `intelligent_scheduling.py:192-193` (`scan` feeds the wake-decision action) | retained: advisory verdicts only ("recommends, never kills"); emits slot signals; no model wake |
| `kunglao-monitor.py` | retained | `mechanisms.yaml:153-164` (`workspace_monitor`, event-gated on settlement/stall/plan_review) | retained: advisory drift record; event-triggered, never a polling wake |
| `cadence_advisor.py` | retained | `mechanisms.yaml:188-198`, `mechanism_scheduler.py:603-604` (`active_workers`), `intelligent_scheduling.py:200-201` (`current_interval_min`) | retained: interval priors + advice feed the wake-decision action; the retired cron it originally advised is gone |
| `worker_budget_sinks.check_heartbeat_alive` | retained (name kept) | gate chain `hooks/worker_budget_sinks.py:1408`, `hooks/battery.yaml:144` | retained, implementation rewritten: probes `event_loop.listening(ws)` (`hooks/worker_budget_sinks.py:516-536`) |
| `experiments/scheduler/quiet_day_replay.py` | **re-pointed in this change** | imported the deleted `scheduler_events`/`scheduler_watch` (`ModuleNotFoundError`) | now drives the live loop faces (`emit`/`consume`/`iter_pending`); pinned by `tests/test_quiet_day_replay.py` (quiet_tokens = 0) |

## Registration/baseline accounting for the two deletions

- `scripts/README.md`: inventory rows removed; the mechanism-registry count
  corrected to 19.
- `deploy-manifest.yaml`: regenerated (`deploy_manifest.py --write`), both
  entries gone; `--verify` green.
- `scripts/hygiene_baseline.yaml` and `scripts/formal_code_baseline.yaml`:
  entries for the two modules and the deleted test file removed (both lints
  fail on a stale entry).
- `scripts/liveness_policy.py`: the `WATCHDOG_*` derived window block removed
  (consumed only by the deleted modules).
- `scripts/action_space.py`: the `wake_on` reference now names the event-loop
  wake queue.
- Tests deleted with the modules: `tests/test_loop_watchdog_434.py`,
  `tests/test_watchdog_interval_770.py`.

No production consumer of any removed module remains on this tree. A full
sweep for the two module names additionally finds only descriptive hits in
the as-built snapshot `docs/architecture/kunglao-technical-doc.md` and the
historical `openspec/changes/issue-685-intelligent-scheduling/design.md`
record — no code, registry, hook, CLI, or dispatch-surface path.

The same retirement took the last self-check consumer of the dead
heartbeat credential: `hooks_selfcheck.check_component_scheduler` read
`runs/.heartbeat.json` (no writer after the cron teardown), so the
scheduler-freshness component and its statusline probe/dot were removed
with their tests. The component-source staleness budget
(`SCHEDULER_STALE_TICKS`) stays — it grades the self-check artifact, not a
heartbeat tick.
