---
name: kunglao-agent:resume
description: >-
  Crash/reboot breakpoint recovery for a kunglao-agent workspace: a
  READ-ONLY brief of where the analysis stood (health, open claims,
  partial facts, in-flight workers, breakpoint timeline) plus the next
  action taken from convergence_check. Use after a system reboot, a
  crashed session, or any "where was this analysis?" moment. The CLI never
  writes; the command renews an expired activation TTL and then executes
  the decision's next step after the documented preconditions.
arguments: [workspace]
argument-hint: <workspace> — no args → guided workspace prompt
---

# kunglao-agent:resume — crash/reboot breakpoint recovery

## Stale-workspace gate (machine-checkable)

Before producing the brief, the CLI runs the stale-workspace gate
automatically (it is part of `scripts/kunglao.py resume`, not a separate
call). If the gate refuses:

- `status="stale"` + `rc=5` → workspace template stamp trails the active
  skill version. **Direct the operator to**
  `/kunglao-agent:upgrade <workspace>` and stop. The user must explicitly
  act — there is no auto-fix per user ruling.
- `status="no-stamp"` + `rc=5` → workspace has no version stamp at all;
  direct to `/kunglao-agent:init <workspace>` first.

Only when the gate passes does the resume brief render. The gate is
machine-checkable and cannot be skipped by the slash command.

Run after a crash, reboot, or dead session to rebuild the breakpoint from
mechanical state — never from the dying session's narrative. The brief is
produced by `scripts/kunglao_resume.py` (also `uv run --project <SKILL_DIR> python scripts/kunglao.py
resume <workspace> [--json]`) and covers:

- **health** — claim-register presence, loop-armed liveness
  (`runs/.event-loop.json` listener rows + refs — process liveness,
  no heartbeat credential file), activation TTL (`.hook_state.json`),
  blockers
- **state summary** — open claims / PARTIAL facts / in-flight workers /
  last ledger snapshot; the decision comes VERBATIM from
  `convergence_check.decide` (the state machine — resume never
  recomputes it)
- **data age** — every state source with a per-class STALE rule
  (worker 20 min, claim 24 h via claim_expiry, plan 2 days; the
  loop-armed verdict is process liveness + refs, not a clock)
- **breakpoint timeline** — oldest datable signal → newest, the newest
  labelled the crash point
- **next step** — a lookup of the decision (dispatch / verify / poll /
  self-recover / deliver), plus manual reasons when present

## Exit codes

| rc | verdict | meaning |
|---|---|---|
| 0 | RESUMABLE | state coherent, loop armed (live listener + refs non-empty) — the COMMAND follows through after the safe preconditions (see Handoff contract); the CLI itself only reads |
| 1 | NEEDS-MANUAL | a manual step first: loop not armed (SessionStart auto-arms a detached listener; if it is still unarmed, register manually: `event_loop.py <ws> register --session <id>`), missing claim-register, or BLOCKED/INVALID decision |
| 2 | NO-STATE | nothing to resume — initialize with `/kunglao-agent:init` |

## Handoff contract — read-only CLI, follow-through command

Two faces, one contract:

- **The CLI** (`scripts/kunglao_resume.py`) is READ-ONLY: it registers
  no listener, renews no TTL, dispatches nothing, and writes no file. The
  brief is diagnosis; the CLI never follows through on the decision.
- **The command** (`/kunglao-agent:resume`) owns the follow-through. On
  rc 0 it applies the safe preconditions IN ORDER:
  1. activation TTL expired (`.hook_state.json` `expires_at` in the past)
     → run `hook_activation.py <ws> --renew` first, then continue;
  2. loop not armed, stale-workspace gate (rc 5), or rc 1/2 → STOP and
     surface the documented manual path; never auto-dispatch;
  3. otherwise execute the decision's next step from the brief:
     `DISPATCH_VERIFIER` → dispatch an independent verifier for the named
     partial facts; `DISPATCH` → the priority top claim; `SATURATED` →
     poll the active workers; `CONVERGED` → run the handoff checklist;
     `BLOCKED` → the self-recovery ladder; `INVALID` → fix
     `task_spec.primary_questions` first.
  When the command cannot execute the step itself it hands off explicitly
  to `/kunglao-agent analysis <workspace>` — it never silently stops.
- The dead-session split stands: the event-loop listener
  (`scripts/event_loop.py` — `loop_stalled` / `self_check`) recovers the
  DYING session and writes; resume diagnoses the CRASHED workspace, and
  only the command acts on it.

The regression fixture for this split is the observed `RESUMABLE` state
with an expired activation TTL plus a `DISPATCH_VERIFIER` decision: the
command renews the TTL first, then dispatches the verifier.

## No arguments

An empty `$ARGUMENTS` never guesses the cwd and never dumps a bare
argparse error: print the guided workspace prompt and WAIT — one
question, enumerate known candidate workspaces (recent `~/cases/*`
paths) if available, and only proceed on an explicit answer. A cwd
candidate may be PROPOSED but must be explicitly confirmed — never
silently run against it. Never guess.

- Ask for the workspace path (one question; enumerate candidates when
  known).
- Consume `$ARGUMENTS` when present: `/kunglao-agent:resume <workspace>`.
- With the workspace known, run
  `uv run --project <SKILL_DIR> python scripts/kunglao_resume.py <workspace>` (add `--json` for the
  machine-readable brief) and relay the brief, its exit code, and the
  next step. rc 0 → follow the Handoff contract (preconditions first, then
  the decision's next step); rc 1 → surface the manual reasons and the
  re-arm advice BEFORE any other action. rc 2 → point the operator at
  `/kunglao-agent:init <workspace> [--type ...]`.

## Boundaries

- resume does not repair: missing/corrupt sources are flagged in the
  degradation matrix, never silently defaulted.
- The global_plan active-pointer fix belongs to the analysis loop; resume
  only warns when plan variants coexist.
- `analysis_state.txt` / `progress.txt` are data-age rows only — LLM
  self-descriptions are never events.
