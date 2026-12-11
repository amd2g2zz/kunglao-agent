---
name: kunglao-agent:analysis
description: >-
  Enter the kunglao-agent convergence loop on an initialized workspace:
  dispatch specialist workers, verify evidence byte-by-byte, and drive the
  fact base to PROVEN convergence. The workspace must already be initialized
  (see /kunglao-agent:init).
arguments: [workspace]
argument-hint: <workspace> (alias analyze) — no args → guided workspace prompt
---

# kunglao-agent:analysis — convergence loop

Enters the convergence-driven reverse-engineering loop on an initialized
workspace. The loop dispatches specialist workers (static first), has an
independent verifier re-derive every fact blind from raw evidence, and uses
mechanical gates to decide when the analysis is done. The deliverable is a
fact base where every claim is byte-anchored, independently verified, and
evidence-indexed.

The workspace must already exist and be initialized (see
`/kunglao-agent:init`); a workspace that is not initialized is refused work.

## Stale-workspace gate (machine-checkable)

Before entering the loop, run:

```
kunglao check-stale <workspace>
```

This emits a JSON envelope `{status, rc, workspace_stamp, skill_version, advice}`.
Three terminal outcomes:

- `status="current"` + `rc=0` → proceed with the loop.
- `status="stale"` + `rc=5` → **refuse**. The workspace's template stamp is
  older than the active skill version, so the hooks the current version
  registers (`completion_gate`, `violation_capture`, `_path_hygiene`,
  `orchestrator_tool_guard`) would silently not load — every gate the
  loop relies on would be missing. **Direct the operator to**
  `/kunglao-agent:upgrade <workspace>` and **stop**. The user must
  explicitly run upgrade; do not auto-fix.
- `status="no-stamp"` + `rc=5` → refuse and direct to
  `/kunglao-agent:init <workspace>` first.
- `status="deploy-drift"` + `rc=5` → refuse. The workspace carries deployed
  framework copies (`.claude/hooks`) whose digest no longer matches the
  skill package's deployment manifest — hand-edited copies, a missing
  digest carrier, or content deployed by an older skill build. Same
  remediation: `/kunglao-agent:upgrade <workspace>` (its refresh restores
  the copies and re-stamps the carrier), then re-run the gate.

The gate runs in <50ms and produces a parseable contract — call it once at
entry rather than reasoning about stamps yourself.

## Event-loop liveness self-check (machine-checked)

After the stale gate passes — and before any dispatch — run:

```
kunglao analysis <workspace>
```

One command, two machine steps: the stale gate → the event-loop liveness
verify. Exit contract (never proceed on failure):

- `rc=0` — entry is clear: the event loop is ARMED — a LIVE listener
  process is registered in `<workspace>/runs/.event-loop.json` AND the
  ref set is non-empty (pending workers or open claims). Liveness is
  process liveness: the loop dies with its process; there is no cron
  and no tick continuity. Register the listener at every analysis
  entry. Enter the loop.
- `rc=5` — identical to check-stale refusal : stale or missing stamp.
- `rc=6` + stderr `event loop UNARMED — monitoring is not verifiably
  alive` — the loop-armed acceptance failed (no live listener, or no
  refs left to act on). Direct to `/kunglao-agent:resume`; do not
  hand-wave a dispatch through. A freshly confirmed workspace whose
  `task_spec.primary_questions` have no answering claims reads
  refs-empty BY DESIGN: mint them with the sanctioned writer —
  `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/pq_claims.py
  <workspace> mint-pq` (see the "Claim creation (PQ seeding)" face in the
  kunglao-agent skill) — never by hand-editing `claim-register.yaml`
  (the single-writer guard refuses hand-typed YAML and direct Bash
  writes, and `ws_yaml.py` is scalar-only).
- `rc=7` + stderr `analysis entry refused - oracle anchors missing ...` —
  the required intake answers are not in `task_spec.yaml`
  (`goal_verbatim` / `success_criterion` / `verification_method`, the
  latter one of reproduction | replay-evidence | static | manual). Route
  back to the init intake: collect the three answers (never guess or
  default one), write them into `task_spec.yaml`, re-run this gate. For
  phrasing help, point the user at the README section "How to state the
  task".

Machine self-check replaces remembering — the user should never need to
know what a heartbeat is to reach this fix: registration is one command
(`event_loop.py <workspace> register --session <id>`), and the gate
re-run settles it.

## No arguments

An empty `$ARGUMENTS` never enters the loop and never guesses the cwd:
print the guided workspace prompt and WAIT — one question, enumerated
candidates, never guess, no bare argparse-style error dump.

- Ask for the workspace path (one question; enumerate known candidates if
  any are visible).
- If the cwd already looks initialized (`claim-register.yaml` present),
  propose exactly the cwd as the candidate and CONFIRM it — never silently
  run on it.

A missing workspace is the zero-args case: `analysis` takes exactly one
positional argument, so there is no separate partial-argument flow.

## Flow

1. **Phase 0 environment probe** — run `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/env_check.py <workspace>`; enter with OVERALL=PASS; degraded rows (marked `T3-restricted:` in the output and listed under `degraded` in `runs/.env-check.json`) enter the loop FLAGGED — they restrict T3 dynamic work, they do not block entry. Re-run Phase 0 after fixing any blocking row.
   - **Decompiler-supply choice** — when the output carries a `PENDING_DECISIONS:` line (the same document under `pending_decisions` in `runs/.env-check.json`), the decompiler family has no supply; do NOT enter degraded silently. Surface the decision through the native question capability (AskUserQuestion) with its options verbatim — `install-ghidra` / `register-ida-pro-mcp` / `provide-ida-path` / `static-only` — and apply the answer: `install-ghidra` runs the platform command named in the decision context (agent-do) and sets `GHIDRA_HOME`; `register-ida-pro-mcp` runs the context's register command; `provide-ida-path` writes `IDA_HOME=<ida root>` into `<workspace>/.env`; `static-only` enters the loop flagged T3-restricted (unchanged semantics). Never adopt a default — then re-run Phase 0.
2. **Read the operative contract** — load the full orchestration contract
   from `skills/kunglao-agent/SKILL.md` (Phases 1-5: activate → dispatch →
   verify → completion transaction → delivery) and follow it exactly.
3. **PQ claim seeding** — after intake confirm, mint the questions'
   answering claims with the sanctioned writer:
   `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/pq_claims.py
   <workspace> mint-pq` — one OPEN claim per unanswered
   `primary_questions` entry, `answers_question` validated against the PQ
   set, idempotent; the loop's decide face re-seeds automatically. Never
   hand-edit `claim-register.yaml`.
4. **Convergence loop** — SessionStart auto-arms the loop: when the
   resolved analysis workspace has no live listener, the hook spawns a
   detached `event_loop.py <workspace> listen --session
   <claude-session-id>` (the listener self-registers its pid — process
   liveness is the credential; no cron). Still unarmed → the manual
   fallback is a resident `event_loop.py <workspace> listen` (or
   `register --session <id>` from the session process). Each turn is ONE
   MDP step, taken through the decide face (never by reading the
   decision machinery's source):
   `event_loop.py <workspace> armed` (rc 0 = a live listener + refs) →
   `event_loop.py <workspace> decide --session <id>` (one MDP step: it
   records the `chain_decision` row and the pending decision, then
   prints its action line) → execute what the line names: **rc 0** —
   the `run_chain` plan (claim + family; its complete action sequence
   is in the `runs/chain-plan/` file the line references — execute it
   in order and record deviations against it), **rc 10-13** — the
   sampled policy arm (probe / reanchor / env_repair / wait), **rc 20**
   — the loop is terminal, stop, **rc 2** — refusal. A new chain comes
   only from that recorded decision, never a bare dispatch. The turn's
   claim-level decisions (in-chain dispatch / verify ranking) are
   `scripts/convergence_check.py`; drain `pending_settlements` via
   `kunglao-settler` (carry the `facts-snapshot:` marker; it counts
   toward the ≤3 cap and needs a no-open-step window) before the worker
   dispatch; settlement runs through the round-closure face
   (`hooks/round_closure.py`); run `scripts/convergence_health.py`
   every 3rd turn.
5. **Delivery** — the loop exits 0 on CONVERGED and builds the report from
   `claim-register.yaml` + `facts/` + `evidence/_index.json`.

## Learned-skill lifecycle

Skill authoring inside the loop is tool use, not a new action: a chain that needs a procedure skill writes a candidate with the existing `skill-create` capability (`scripts/skill_create.py`) into `<workspace>/.claude/skill-staging/` ONLY — never straight into `.claude/skills/` (a candidate is invisible to the loader until promoted). Promotion is evidence-gated: an executable cue that passes in the workspace plus at least two independent settled chains in this workspace; a candidate touching gates, tools, credentials or the harness requires owner approval (an `owner_approval` reference in the candidate frontmatter). A failed/refuted settled outcome for a chain that used the skill demotes it back to staging with a tombstone row (the settle pass wires this — never rank-based).

## Examples

- `/kunglao-agent:analysis ~/cases/synth-dropper`
- `/kunglao-agent analysis ~/cases/synth-dropper` (main skill, subcommand form)
