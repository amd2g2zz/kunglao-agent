# Phase 0 probe + Arguments + local defaults (moved verbatim from SKILL.md)

Runbook face for workspace bootstrap and CLI entry. Read when executing
Phase 0 or resolving a `/kunglao-agent` subcommand; the SKILL.md carries
only the summary and the pointer here.

## Phase 0 Environment Probe — full steps

Run in order; any FAIL blocks the next step.

0. **env_check (mechanical gate)**: `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/env_check.py <WORKSPACE>` — five checks (AGENT_TEAMS; VM reachability 9876+1337; Ghidra headless; hook deployment; venv + sample sha256), snapshot to `runs/.env-check.json`, exit 0 only on `OVERALL=PASS`. AGENT_TEAMS on = HARD (no dispatch); other failures are recoverable (static proceeds, T3 restricted). Channel `KUNGLAO_CHANNEL=vmr|ssh|docker|adb|local`; `local` is static-only — a dynamic task on `local` is REJECTED. Matrix: `references/contracts/cold-start-contract.md`.
1. **Python env (uv-native)**: probe `uv run --project <SKILL_DIR> python -c "import yaml"`; PASS → record `venv=<SKILL_DIR>/.venv` in `analysis_state.txt`. FAIL → repair at the failing layer (`uv sync --locked --project <SKILL_DIR>`); never hand-create the env — uv owns the lock.
2. **Toolchain**: `scripts/` `hooks/` `templates/` `tools/` exist; `convergence_check.py` executes.
3. **Cognition baseline**: write env conclusions to `analysis_state.txt` (venv, versions, sample sha256) — later cold starts read this, do not re-probe.
4. **Lane material**: `lane: malware` → `bins/<SAMPLE_SHA>` exists and sha256 matches task_spec (mismatch → HARD STOP); `lane: algorithm` → mount + hash-anchor the reference corpora; `protocol|web|data|app` are stub lanes — mount their material. Read `lane:` before treating empty `bins/` as an error.
5. **Workspace resolution**: resolve the GIVEN workspace; cwd = project root; state files by cwd-relative path; any failure → `B1a` blocker, not "best guess".

**Input contract (3 required)**: ① lane material (malware = verified `bins/<sha>`; other lanes = mounted material) ② `task_spec.yaml` — primary_questions / scope / constraints / depth / success_criteria + the three REQUIRED oracle anchors (goal_verbatim / success_criterion / verification_method — blank anchors refuse analysis entry) ③ existing artifacts — READ-ONLY, never re-query.

## Arguments — subcommand table

`/kunglao-agent [subcommand] [args]` — the first token is a subcommand or natural language; the workspace is an explicit positional argument; when absent the subcommand runs its guided no-args prompt (never a silent default, never a guess). **No arguments → menu, WAIT**: an empty `$ARGUMENTS` prints the subcommand menu and STOPS — never silently run the loop. Unknown subcommand → print the menu AND `unknown: <x>`. Natural language maps by intent (init/workspace → `init`; analyze/converge/loop → `analysis`; verify/F-NNN → `verify`; health/status → `health`; unrecognized → `analysis`).

| subcommand | action |
| --- | --- |
| `init <workspace> [--type ...] [--lane ...]` | Phase 0 workspace initialization — `skills/init/SKILL.md` |
| `analysis <workspace>` | enter the convergence loop — `skills/analysis/SKILL.md` |
| `help` | print the subcommand usage list |
| `verify [fact_id]` | run only the M3 verify chain |
| `resume <workspace>` | crash/reboot recovery breakpoint brief — `skills/resume/SKILL.md` |
| `upgrade <workspace> [--dry-run]` | migrate workspace scaffold to current skill version — `skills/upgrade/SKILL.md` |
| `decide` `tick` `verify` `record` `health` | mechanical CLI passthrough — `scripts/kunglao.py` |
| `chains <ws> [--claim X]` | the claim's TERMINAL chain history (operational/audit read; trajectory history never enters agent context — #1236) |
| `monitor` `digest` `eval` | standalone CLIs (`scripts/kunglao-monitor.py` / `-digest` / `-eval`) |

## Local defaults (placeholderized — actual values are the operator's environment)

| Item | Value |
| --- | --- |
| Skill location | `<SKILL_DIR>` (`$CLAUDE_SKILL_DIR`, or `skills/kunglao-agent/` parent chain up 2) |
| Pre-installed agents | kunglao-worker (the single rollout-chain executor) + role agents kunglao-redteam / kunglao-settler / kunglao-init-worker / verdict-scorer; playbooks under `references/methods/` |
| Hook wire-up | Auto-installed by init (HARD acceptance, self-check enforced); manual `hook_activation.py --wire-up` only for repair |
| Hard prohibition #5 | x64dbg / Frida host-channel FORBIDDEN |

## Examples

- `/kunglao-agent` — print the subcommand menu, wait for a choice (never silently run).
- `/kunglao-agent init ~/cases/synth-dropper --type windows` — scaffold a new Windows workspace.
- `/kunglao-agent analysis ~/cases/synth-dropper` — enter the convergence loop on an existing workspace.
- `/kunglao-agent resume ~/cases/synth-dropper` — print the read-only breakpoint brief (the CLI never writes; the command renews an expired TTL and follows the decision's next step).
