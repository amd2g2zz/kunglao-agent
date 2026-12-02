# Issue 1104 — why terminal settlement and SubagentStop settlement never fire in production

Diagnostic note (2026-11-28, diagnostic leg on dev@530e8f39). Full evidence with
repro commands: `.claude/PRPs/relay/evidence/1104-terminal-trigger/findings.md`
(repo root, not tracked by this branch). This note records the two break chains and
the fix homes; no code changed in this branch.

## Reference run

`ws-tf-snake-trainer-v1-20261028T181831Z-89538` (experiment run `e2e-snake-loop-v3`)
is the only workspace of 36 that ever produced task settlement rows (8 rows, all
NEUTRAL via `task/pending`). Everything below is anchored there.

## Break 1 — the terminal rollup sweep is event-gated and its producer starves

The chain `claim status transition → claim_settled row → settlement event →
notes_rollup mech → rollup.py --sweep-terminal → run_rollup (steps 4.5/4.6) →
rlvr.reward.rollup_face → emit_unified_rows + settle_workspace` is fully wired and
works — the reference run executed every link (mech_run 10:39:23Z with
`events: ["settlement"]`, four `rollup_sweep` rows, eight task rows).

It never fires elsewhere for two reasons, both verified on sampled workspaces:

1. **Event starvation.** The settlement event class exists only if a
   `claim_settled` ledger row appears (`scripts/mechanism_scheduler.py:96`), and that
   row is produced only by a register write through an emission face
   (`scripts/ws_yaml.py:240-244`, `hooks/write_guard.py:811-822` →
   `register_proven_gate.emit_settlements`, `scripts/register_proven_gate.py:606`).
   Claims that are terminal without an in-session transition — scaffolded PROVEN
   claims, or transitions made before the emission faces existed — never emit, and
   the reconciliation sweep that would repair them (`scripts/rollup.py:578
   pending_terminal_claims`, "missed historical closures get repaired on the first
   post-upgrade tick") is itself behind the same event gate
   (`scripts/mechanisms.yaml:311-328`, `trigger: {type: event, ...}` — the H1
   autoresearch decision removed tick-cadence sweeps). Verified: p8-r1's
   ws-…-17037 (3 PROVEN claims, 98-minute run, zero `claim_settled` rows);
   e2e-snake-loop-v2's ws-…-68731 (three tick passes, `notes_rollup` skipped each
   pass with `events: []`).
2. **Tick discretion.** The mech pass runs only when the orchestrator model chooses
   to run the tick (the retired tick face; the event loop owns the wake now); nothing mechanical owns a
   cadence (`external_kicker.py` is dead-session recovery only, cron registration is
   a manual step). Verified: a 98-minute run with three PROVEN claims ran zero tick
   passes.

The NEUTRAL polarity of the reference run's rows is the separate #1103 rule gap
(DEFERRED not covered by `task/oracle-red`); reachability itself is not the defect.

Fix home: trigger topology / call chain. Requires an owner decision on H1
(e.g. first-tick-of-session reconciliation sweep) and/or a `claim_settled`
catch-up face for born-terminal claims. Not a pure-wiring change.

## Break 2 — SubagentStop settlement: the hook is sound; the sessions outlive the subagent

`hooks/round_closure.py` (registered identically to hooks that fire; replay on a
workspace copy returns rc 0 and writes its lifecycle row, drains t2-queue, prints the
digest) settles `step_grain.pending_step` → `settle_step` at each subagent stop
(`hooks/round_closure.py:340`, `scripts/rlvr/step_grain.py:263`). Production runs
show zero `subagent:stop` rows fleet-wide while interactive-era workspaces
(`/Users/mikenike/re-labs/`) show hundreds. The difference is session topology:

- The SubagentStop event fires when a subagent completes inside a live session.
  Positive control: the Oct 27 bare run where three redteam workers reached
  `status: done` shows `subagent:stop` rows; re-labs interactive sessions show 800+.
- In the e2e/p8 fleet every observed dispatch was still in flight when the session
  ended (reference run: dispatch 10:37:54Z, worker still `running` at 10:39:57Z,
  session ended ~10:41Z via PreCompact/wall; same shape in ws-68731). Teardown of a
  session kills its in-flight subagents without firing SubagentStop, so
  `round_closure` never runs, the dispatch-launch stash is never consumed, and no
  step-record/2 or transition row is ever written.
- The promised recovery cannot fire: the orphan sweep
  (`scripts/rlvr/incremental_reward.py:456`) is called only from the
  `decision == "CONVERGED"` branch of `scripts/convergence_check.py:2381-2396` and
  only warns; runs that die early never reach it.
- `pending_step`'s skip conditions are not the cause: the real stash
  (`runs/dispatch-launch-C-004.json`) passes every check (verified by replay).
- Post-2026-11-23 hazard: with the learning-seal key armed
  (`~/.claude/kunglao-learning.key`, provisioned 2026-11-23 23:31; see
  `scripts/rlvr/learning_seal.py:45`), legacy unsealed stashes are refused
  fail-closed at settle (`scripts/rlvr/incremental_reward.py:310-317`), so backfill
  of old workspaces stays silent too; stashes written after d33473ab (2026-10-23)
  are sealed at write and settle fine once the hook fires.

Fix home: hook topology / stop-path recovery. Options: a TTL-based settle face in the
tick's mech pass (the STEP_SETTLE_TTL_MINUTES constant already exists in
`liveness_policy.py`), and/or runner-teardown drain in the SDK session face; plus an
owner ruling on seal backcompat for legacy stashes (currently fail-closed by the
2026-09-01 "no backcompat window" ruling). Not a pure-wiring change.

## Secondary observation

`hooks/round_closure.py:82-101` reads the worker's outcome from
`runs/worker-status-<claim>.md`, but the dispatch face writes
`worker-status-<worker-id>.md` (reference run: `worker-status-w1.md` for claim
C-004). The lookup always misses and fail-opens to `completed`, so a failed worker's
outcome would settle wrong even after the hook fires again. Small, but it belongs in
whichever slice touches the settle face.
