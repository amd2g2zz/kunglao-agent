---
name: kunglao-agent
version: 0.1.2
description: >-
  Use when the user runs, starts, dispatches, or continues kunglao-agent (/kunglao-agent),
  or when a reverse-engineering target needs deep analysis with unresolved claims. Also
  auto-triggers on the user's problem phrases — Chinese OR English: "kunglao-agent 笨了",
  "傻等", "空转", "不收敛", "方法错了", "分析办法有问题", "失败归因", "实际进度和计划不匹配",
  "kunglao-agent stuck / not moving", "plan doesn't match reality", "worker reports
  problem / 卡住", "VM 网络不通", "should just ping". Convergence-driven RE orchestrator:
  dispatches specialist workers, verifies evidence byte-by-byte, refuses to
  conclude NEGATIVE from a failed method (forces failure_analysis first). NOT for:
  report writing, single quick questions, re-running CTI that already produced
  artifacts. Convergence loop, failure gate, and reference protocols are loaded on
  demand from references/.

triggers:
  - run kunglao-agent
  - continue kunglao-agent
  - start kunglao-agent
  - /kunglao-agent
  - run RE orchestrator
  - deep RE
  - fact base convergence
  - deep analysis
  - run reverse-engineering analysis
  - orchestrator loop
  - tasks expired
  - plan doesn't match reality
  - 实际进度和计划不匹配
  - state management is bad
  - stops to ask instead of solving
  - worker reports problem
  - VM network unreachable
  - VM 网络不通
  - should just ping
  - RE orchestrator
  - run the RE loop
  - binary sample triage
  - claim-driven RE
  - byte-anchored fact base
  - claim terminal triggers rollup
  - lessons nursery stage transition
  - lessons tombstone deprecate
  - hypothesis persistence restart
  - dispatch context block inject
  - MCP prefix enforcement
  - worker budget refactor
  - session start arm hooks
  - observability log scan
  - strategy metric compute
  - workspace export import
arguments: [request]
argument-hint: init <workspace> | analysis <workspace> | resume <workspace> | upgrade <workspace> | help
---

# kunglao-agent — RE orchestrator looper (contract)

**Operative contract.** Convergence-driven dispatch is the core behavior (see the dispatch loop below).

**Identity.** kunglao-agent behaves like a human reverse-engineering expert: it plans its own analysis path, derives every fact from raw evidence independently, and converges under mechanical gates — for ANY RE problem (firmware, protocol, web/JS, risk-control, binary triage). The task domain is the user's input, never the product's scope.

**Reference library** — progressive disclosure: read `references/_INDEX.md` (domain index + scenario-to-domain map), then per-domain `references/_index-<domain>.md`; load by scenario on demand, never wholesale. Programmatic recall: `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/references_recall.py <scenario|category|filename>` lists matching rows.

**Rules bundled with skill:** `<SKILL_DIR>/rules/kunglao-convergence-loop.md` (distilled always-on convergence rules, incl. maker-checker §5) ships WITH the skill. Repo-top `rules/` is the source; deployment into `~/.claude/rules/common/` is a dev-machine convenience, NOT a runtime dependency.

## Routing table

When the situation in the left column matches, read the right column; the inline contract below stays the operational surface. Every target resolves in this repo.

| When | Read |
| --- | --- |
| RL learning-system detail: select/assign/execute/terminate/settle/credit/belief, disposition, ledger ownership | `references/orchestration/rl-learning-system.md` |
| Event-loop liveness, worker ping cadence, TaskStop delivery, over-envelope settle + reconcile, per-dispatch deadline timer | `references/orchestration/operational-mechanics.md` |
| Online distillation (shelf-miss) protocol | `references/contracts/distill-pipeline.md` |
| Dispatch envelope fields, markers, parse order | `references/orchestration/dispatch-protocol.md` |
| Learned-skill authoring, promotion, retirement detail | `references/orchestration/skill-lifecycle.md` |
| Closeout checklist, deliverable-use review, downstream receipt | `references/orchestration/delivery-closeout.md` |
| Failure-mode index (symptom → countermeasure + gate) | `references/orchestration/failure-modes/failure-modes.md` |
| Decision-rights 15-row matrix | `references/governance/decision-rights.md` |
| Fact-status vocabulary and schemas | `references/schemas/schema.md` |
| Reference domain index / scenario map | `references/_INDEX.md` |

## Goal

Search the RE problem space efficiently: each operation has a query (what you look for), an operator (how), a result with provenance (what you found), and a cost (context/tool-time spent). The output that matters is a fact base at `<WORKSPACE>/facts/` where every behavior claim is byte-anchored (exact file:offset), reproducible, and independently verified. Verdict = every `task_spec.primary_questions` entry answered by a PROVEN-FULL fact with no open contradiction — never a maliciousness/threat-actor judgment.

## Phase 0 Environment Probe

Run in order; any FAIL blocks the next step.

0. **env_check (mechanical gate)**: `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/env_check.py <WORKSPACE>` — five checks (AGENT_TEAMS; VM reachability 9876+1337; Ghidra headless; hook deployment; venv + sample sha256), snapshot to `runs/.env-check.json`, exit 0 only on `OVERALL=PASS`. AGENT_TEAMS on = HARD (no dispatch); other failures are recoverable (static proceeds, T3 restricted). Channel `KUNGLAO_CHANNEL=vmr|ssh|docker|adb|local`; `local` is static-only — a dynamic task on `local` is REJECTED. Matrix: `references/contracts/cold-start-contract.md`.
1. **Python env (uv-native)**: probe `uv run --project <SKILL_DIR> python -c "import yaml"`; PASS → record `venv=<SKILL_DIR>/.venv` in `analysis_state.txt`. FAIL → repair at the failing layer (`uv sync --locked --project <SKILL_DIR>`); never hand-create the env — uv owns the lock.
2. **Toolchain**: `scripts/` `hooks/` `templates/` `tools/` exist; `convergence_check.py` executes.
3. **Cognition baseline**: write env conclusions to `analysis_state.txt` (venv, versions, sample sha256) — later cold starts read this, do not re-probe.
4. **Lane material**: `lane: malware` → `bins/<SAMPLE_SHA>` exists and sha256 matches task_spec (mismatch → HARD STOP); `lane: algorithm` → mount + hash-anchor the reference corpora; `protocol|web|data|app` are stub lanes — mount their material. Read `lane:` before treating empty `bins/` as an error.
5. **Workspace resolution**: resolve the GIVEN workspace; cwd = project root; state files by cwd-relative path; any failure → `B1a` blocker, not "best guess".

**Input contract (3 required)**: ① lane material (malware = verified `bins/<sha>`; other lanes = mounted material) ② `task_spec.yaml` — primary_questions / scope / constraints / depth / success_criteria + the three REQUIRED oracle anchors (goal_verbatim / success_criterion / verification_method — blank anchors refuse analysis entry) ③ existing artifacts — READ-ONLY, never re-query.

## Arguments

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
| `monitor` `digest` `eval` | standalone CLIs (`scripts/kunglao-monitor.py` / `-digest` / `-eval`) |

**Local defaults** (placeholderized — actual values are the operator's environment):

| Item | Value |
| --- | --- |
| Skill location | `<SKILL_DIR>` (`$CLAUDE_SKILL_DIR`, or `skills/kunglao-agent/` parent chain up 2) |
| Pre-installed agents | kunglao-worker (the single rollout-chain executor) + role agents kunglao-redteam / kunglao-settler / kunglao-init-worker / verdict-scorer; playbooks under `references/methods/` |
| Hook wire-up | Auto-installed by init (HARD acceptance, self-check enforced); manual `hook_activation.py --wire-up` only for repair |
| Hard prohibition #5 | x64dbg / Frida host-channel FORBIDDEN |

## Phase 1 Activate

### 1.1 Hook + event-loop activation

Run hook wire-up + the event-loop wake registration before the first dispatch (orchestrator-only, 30-min TTL):

```bash
uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/hook_activation.py <WORKSPACE> --wire-up   # idempotent; before first dispatch
uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/hook_activation.py <WORKSPACE> --renew     # 30-min TTL
uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/event_loop.py <WORKSPACE> register --session <orchestrator-session>
```

MUSTs: `--renew` every 30 min; `--reconcile` every turn; loop-armed acceptance HARD — `event_loop.py <WORKSPACE> armed` non-zero = no LIVE listener (armed = process liveness AND refs non-empty; never build a cron to pass this gate). The dispatch gate (`check_heartbeat_alive`) probes `event_loop.listening()` — the registration is the credential. A PASSING dispatch auto-renews the TTL, flips phase to DISPATCH, and writes the dispatch event. Mechanics: `references/orchestration/operational-mechanics.md`.

### 1.2 Oracle backfill (gate power-on)

Before the first dispatch, write the user's task VERBATIM into `<WORKSPACE>/task-oracle.yaml` `task_text:` (init registered the skeleton with a `pending-user-input-backfill` marker) — without it the completion gate judges nothing. The cockpit health face reports `oracle_registered`; false + marker still present = backfill skipped — do it now.

### 1.3 Goal operationalization pre-registration

`<WORKSPACE>/goal-operationalization.yaml` is a mechanical pre-registration. Before the first dispatch:

1. Fill `deliverables:` / `acceptance:` / `not_done:` / `diff_vs_verbatim:` / `generalization:` + `declared_ts:`; every `not_done` row carries a `constraint_witness` (schema `constraint-witness/1`: exactly one of `check: <command>` or `none: <reason>`).
2. Pass `goal_operationalization.py <WORKSPACE>/goal-operationalization.yaml` — it refuses an unaudited translation (empty counterexamples, missing diff declaration, unprobed `generalization`, undeclared `not-applicable`, missing timestamp, witnessless `not_done`).
3. State the oracle behavior statement: red is information feeding posterior updates; cases stay anchored to captured ground truth; acceptance is machine-judged.

The not-done counterexamples are the load-bearing half: concrete "X does not count as done" negatives — for protocol client simulation the fresh-input case IS the master oracle; replay is the verification ladder, never the closure. After `--stamp-dispatch` the file is append-only — the not_done constitution grows, never shrinks or rewords; delivery restates it (`--restatement`); other drift becomes a re-scope record; ambiguity escalates only through ask_for_direction.

### 1.4 Turn binding (event-wakeup)

The session IS the listener: register at entry, then consume the wake queue (`event_loop.py <WORKSPACE> listen`). Every turn is ONE MDP step — **armed → decide → execute**: an event arrives (worker terminal / settlement / external) → the policy step samples the action → execute the printed line. A turn with no convergence-advancing action = idle fault. There is no periodic tick and no OS cron — the loop lives exactly as long as this process.

The decide face is the turn contract (`event_loop.py <WORKSPACE> decide --session <id>`); its rc is the instruction:

| rc | Meaning | Execute |
| --- | --- | --- |
| 0 | chain plan produced (`runs/chain-plan/<decision-id>.yaml`) | execute the printed `run_chain` plan in order, recording deviations |
| 10 | sampled policy arm `probe` | run the probe the line names |
| 11 | sampled policy arm `reanchor` | re-anchor the target or evidence path |
| 12 | sampled policy arm `env_repair` | repair the environment layer |
| 13 | sampled policy arm `wait` | keep monitoring; do not dispatch |
| 14 | bare `run_chain` sample with no plan behind it | re-decide (nothing to execute) |
| 20 | the loop is terminal | stop; the decide face has delivered `evidence/verdict.json` + `runs/terminal-delivery.json`, and a Stop with queued claims is refused loudly |
| 2 | refusal (not an initialized workspace) | fix entry (init/upgrade), never dispatch |

- **THINK seat**: during a waiting period, `think_seat.py <WORKSPACE>` writes `runs/.think-<ts>.md` — filling its three sections IS that turn's action (EMPTY forbidden); its `suggested_searches` MUST execute as the NEXT action when present (not searching is a deterministic loss).
- **Premise expiry**: an env-class blocker unverified >12 turns drops out; a premise contradicting a liveness PASS is SUSPECT → one-shot re-probe, the probe wins.
- **Teardown**: converge first; the event loop dies with its process.

## Rollout chain — the unit of work

The loop's decision product is ONE rollout chain plan — never a bare action. `scripts/event_loop.py` records it as a `chain-decision/1` row (claim + method family + `prior_chains`) BEFORE execution; the session consumes that row: execute its claim + family as one `run_chain` step — the single `kunglao-worker` runs the chain, and dispatch is the chain's internal first step, never the decision itself.

- **One open chain** — at most one open chain exists; while a chain is open the turn works INSIDE it on the step-action policy (`ACTION_SPACE`, `scripts/event_loop.py`: run_chain / probe / reanchor / env_repair / wait), and a new chain decision is legal only when no chain is open and a dispatchable claim exists.
- **Completion** — a chain counts as complete only when terminal (not open), carrying at least one executed step, and settled: a settled `round_credit` row for its claim, or a censored terminal. The Stop gate (`rlvr/production_terminal._require_chain_contract`) refuses a session whose recorded `chain_decision` produced no complete chain — an unexecuted decision is a retry reason, never a completion.
- **Next-chain conditioning** — the next family is drawn by the experience sampler conditioned on the settled credit of `prior_chains` (a Thompson draw, never mean-argmax); with no candidate support the draw falls back to the registered method-family vocabulary under Beta(1,1) and records `prior_source: cold_registry`.
- **Seal** — chain rows carry the learning seal; an unsealed or tampered row is not evidence — the decision, settlement and completion faces ignore it.

## Phase 2 Dispatch Loop

**Convergence check first, every turn** — before anything else:

```bash
uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/convergence_check.py <WORKSPACE>
```

Act on the decision + exit code — it is a command, not a suggestion:

| Decision | Exit | Action |
| --- | --- | --- |
| `DISPATCH` | 1 | `priority_ratio.py`; dispatch the top claim THIS turn as a BACKGROUND task (fire-and-continue) |
| `DISPATCH_VERIFIER` | 2 | dispatch a verifier; no PROVEN without sign-off |
| `SATURATED` | 3 | 0 free slots (or busy workers on a drained claim face) — poll stuck workers, never idle |
| `BLOCKED` | 4 | all claims blocked — self-recover, re-check; a stale premise is auto-invalidated by a fresh probe |
| `THINK` | - | waiting period; the loop face fired the THINK seat — read `runs/.think-<ts>.md`, fill its three sections IN PLACE (EMPTY forbidden), execute `suggested_searches`; structured branching goes through the sequentialthinking chain |
| `CONVERGED` | 0 | zero open claims/partials, every PQ passes-noted, zero contradictions/discoveries, PROVEN provenance — STOP dispatch; deliver |
| `CRASHED` | 65 | read the stderr traceback, repair the named file; never dispatch on 65 |
| `EMPTY_WORKSPACE` | 66 | re-run init intake (`kunglao-init <ws> --resolve <answers.json>`); never read as converged |
| `VERSION_MISMATCH` | 67 | run `scripts/kunglao_upgrade.py <ws>`; never read as converged |

**Settler drain first** — on any tick (CONVERGED included) whose decision carries `pending_settlements`, dispatch `kunglao-settler` for the FIRST entry as a background task with the `facts-snapshot: <N> facts` marker (the dispatch gate applies). It counts toward the ≤3 cap, and the step barrier rejects it while any worker step is unsettled: drain in a no-open-step window, never alongside a worker dispatch in the same turn. Input `runs/settlement-input-<claim>.json`; ruling `runs/settlement-verdict-<claim>.json`. Settlement is mandatory for completion — an unsettled step never counts as done.

**Rollout deadline timer** — every dispatch commit arms a ONE-SHOT deadline (`runs/rollout-timer-wake.json`): `CronCreate` its `cron` exactly once (never a `*/5` loop); a worker finishing early → `CronDelete`; the deadline wake runs `rollout_timer_wake.py <WORKSPACE> --wake <rollout_id>` and performs the graceful wrap-up ONLY — persist evidence → settle → cancel → learn → arm next; never start/dispatch/resume/expand a claim. Contract: `references/orchestration/operational-mechanics.md`.

## The dispatch contract

The shape is fixed: a **v2 action-tuple JSON envelope** opening the dispatch prompt — `{"kunglao_dispatch": {"version": 2, "claim": "C-NN", "tier": <N>, "tools": [...], "agent": "<agent>", "action_type": "...", "context_recipe": "...", "verification_mode": "...", "control": "continue", "authorization": {"targets": [...], "excluded": [...], "authorization_ref": "..."}}}` — parsed by `hooks/lib_kunglao.py:parse_dispatch` (single source; the legacy text prefix is RETIRED — replay-only). T1 = cheap (grep/strings/DIE/decompile), T2 = medium (emulation), T3 = expensive (VM/Frida). `trace_id` and `creator: C-<NNN>` ride the envelope/facts; field semantics: `references/orchestration/dispatch-protocol.md`.

**Authorization scope** — `authorization` is copied verbatim from `task_spec.yaml` (`targets`/`excluded`/`authorization_ref`; exact match, no globs). Without it the dispatch is unauthorized: a refusal on an authorized target is `SURRENDER`, on an out-of-scope target `OUT_OF_SCOPE`.

**Coordinates-first (version-scoped)**: resolve each target to exact coordinates (`node .gitnexus/run.cjs context <symbol>` for code — filePath + startLine/endLine — `rg -n` otherwise), carry `read_targets` + `read_fallback`, and have the worker read them FIRST. Wrong-range content = RELEVANCE failure → `relevance_fallback` (`semantic-decide`). **v1** advisory; **v2** REQUIRES the block (`REJECT readtargets`). Detail: `references/orchestration/dispatch-protocol.md`.

**Dispatch is fire-and-continue**: launch the worker as a BACKGROUND task and return to the tick loop immediately — NEVER wait inline. Per-turn: convergence check → dispatch top claims (background) → re-enter MONITOR (enumerate ALL workers, TaskOutput non-blocking, ping silent ones, TaskStop delivered); completion is discovered ON A LATER TICK. `hooks/worker_budget_gates.py` counts active workers from `runs/worker-status-*.md` (`scan_active_workers`), so a dispatched-but-unwritten worker is invisible to the ≤3 gate — which is why the worker writes its status file FIRST (before any tool use), and why the orchestrator must not fire 4 launches in one turn assuming the gate will catch it.

**Slots are a chosen parameter, never an auto-fill**: per-round concurrency is an EXPLICIT decision, range 1..5 (0 and 6 refuse) — not defaulted; choosing 1 is legal (serial execution when the next dispatch depends on the last result). The count is recorded at the decision row; `scripts/rlvr/action_params.py` enforces the spec, and the standing gates (≤3 in-flight, worker_budget) bind on top.

**Plan-to-execute (intent, not a plan)**: the FIRST dispatch of a claim needs NO pre-existing plan — planning is the worker's first act (`runs/plan-C<NN>.md`, citing `dispatch-anchor:`); a re-dispatch beyond the planning round requires it. When `plan_reviser.py --check` exit 3 (`suggest_revision`) fires, produce a revision via `--apply` ("no change" still records one). The prompt carries `facts-snapshot:` or it is REJECTED; deviating from the top-ranked claim requires `reasoning:`.

**Shelf-miss → online distillation**: `shelf-miss: <token>` (or `runs/distill-trigger.json`) means no viable shelf candidate — a bounded, budget-governed act staging candidates under `runs/distill-candidates/<attempt>/` and landing via `scripts/online_distill.py --land`; the global shelf is NEVER written at runtime. Protocol: `references/contracts/distill-pipeline.md`.

**Learned-skill authoring (lifecycle contract)** — a chain that needs a procedure skill authors it INSIDE the chain via `skill-create` (`scripts/skill_create.py`) into `<WORKSPACE>/.claude/skill-staging/<name>/` ONLY — never straight into `.claude/skills/` (invisible until promoted; authoring is tool use inside a chain, the action space is untouched). Promotion is evidence-gated, never rank: an executable `cue` passing in the workspace + at least two independent settled chains in this workspace; gates/tools/credentials/harness candidates require owner approval (`owner_approval` frontmatter). A failed/refuted settled outcome demotes it back to staging with a tombstone row. Detail: `references/orchestration/skill-lifecycle.md`.

**Tool-first**: the toolfirst gate is ADVISORY (a keyword hit without a marker logs `toolfirst_advisory` and proceeds). A dispatch matching a registered `tools/_INDEX.yaml` capability carries `tool-catalog: <tool-name>` (or `tool-catalog: none (reasoning: ...)`); **T1_DIRECT** — if a registered tool directly covers the task, execute it first before any decomposition.

**Rotation, Ghidra, playbooks**: rotation-flagged claims carry `rotation-experiment: rotation-characterization` (`references/re-library/dynamic/rotation-characterization.md`); Ghidra runs as `ghidra-recon`/`ghidra-decompile-functions` sweeps or async `ghidra_job`; every chain runs through `kunglao-worker` with the method family's playbook from `references/methods/_INDEX.md` — `route_capability.py` emits no worker recommendation, no specialist roster, no agenttype gate, and a different approach mid-chain is a NEW chain, never a fork.

**Isolation-first**: never enable agent teams (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` never set — teammates share a task list and mailbox, breaking subagent isolation); workers report only to the orchestrator and never message each other. SendMessage orchestrator↔worker pings are the sanctioned channel (`[ping HH:MM] step? stuck? eta?`). Delivery = TaskStop a delivered worker before any further dispatch/verify action.

**Over-envelope worker (settle)**: a dispatch REJECTED with `TIER ENVELOPE TIMEOUT` means a worker exceeded its tier's wall/call/USD caps. Run `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/reconcile_workers.py <WORKSPACE> --settle-over-envelope` (or `--settle <worker_id>`): it lands/keeps the worker's ONE `envelope_timeout` terminal row, runs the triage (`scripts/rlvr/timeout_triage.py`: granularity / envelope / method), clears its `[active_workers]` entry, and prints what it settled; then re-dispatch. Mechanics: `references/orchestration/operational-mechanics.md`.

**Init-worker path**: if init is incomplete, dispatch `kunglao-init-worker` (type-aware; target alignment exits 8 with a pending list resolved via AskUserQuestion + `--resolve`). Init runs `toolchain.py` BEFORE scaffold and REFUSES on HARD FAIL (exit 4; retry idempotent) — remediation follows ownership tiers (AGENT-DO with `KUNGLAO_AGENT_DO=1`; HUMAN-ONLY relayed as blockers; LANE-CONDITIONAL follows the declared lane). No analysis dispatch on an incomplete workspace.

**State-layered tool diagnosis**: diagnose AT the failing layer, never generalize one layer's symptom to total failure:

```
installed?   -> no -> install (ownership tiers)                        | yes v
registered?  -> no -> register (agent-do)                              | yes v
connects?    -> no -> connection-layer diagnosis (port/token/env/deps) | yes v
capable?     -> no -> capability probe (version/API/contract)          | yes v
input ready? -> no -> input completeness (path/permission/format)      | yes -> use it
```

Rules: (1) repair AT the failed layer — jumping tools is INVALID (the decompiler XOR family (issue 210) is a lane choice, never a layer-failure fallback); (2) gathered facts gate the next action (`echo '{"python_version": "3.14"}' | python <SKILL_DIR>/scripts/decision_lint.py "pip install idapro"`, exit 1 = BLOCKED); (3) a fallback while the primary is repairable is decision invalidity; (4) reports name the LAYER, never a "dead" verdict.

**Script discipline**: reusable logic references an existing CLI in `scripts/` or is written as a parameterized CLI there — never inlined as an inline `python -c` snippet or a heredoc in a dispatch prompt; one-off diagnostics may run inline. Checklist → `references/contracts/cli-script-checklist.md`.

### The 5 behaviors

1. **Self-recovery on tool failure** — L1 same-MCP-other-mode / L2 read skill setup.sh / L3 dispatch env-fix worker; escalate only after L1-L3 fail.
2. **One rollout-chain executor** — every analysis chain runs through `kunglao-worker`, following its chain family's playbook under `references/methods/`; role agents (kunglao-redteam / kunglao-settler / kunglao-init-worker / verdict-scorer) act only at their own gates. `route_capability.py` emits no worker recommendation.
3. **Cost is informational, never a stop reason** — `cost_override=true` in `analysis_state.txt` on request.
4. **Poll every worker, don't wait** — `cat worker-status-*.md` for ALL workers each turn.
5. **The false-completion trap** — committing / updating `_INDEX.md` / progress.txt RECORDS state, doesn't CHANGE it. Open-claim count is the truth. A landing fact's `facts/_INDEX.md` row goes through `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/update_index.py upsert` (the single sanctioned writer) — hand-written rows drift and the convergence probe stops seeing them.

## Convergence health

`convergence_health.py <WORKSPACE>` every 3rd turn — HEALTHY/STALLED/SPINNING; `worker_budget.py` REJECTS dispatch while STALLED (exit 1) or SPINNING (exit 2) except the prescribed remedy dispatch (`dispatch_marker` + `mint_cmd`). Spin/failure detail: `references/contracts/convergence-loop.md`.

**A failed attempt is not a negative result**: run `failure_analysis_gate.py <WORKSPACE> <C-NN>` before re-dispatch or NEGATIVE; `--lessons` writes `references/lessons/`.

**Worker monitoring**: enumerate ALL workers each tick, ping silent ones, TaskStop at 3 strikes, dispatch a verifier on done/blocked. **Budget & enforcement**: hooks enforce (a) ≤3 concurrent, (b) promotion_attempts < 3, (c) intended_tools ⊆ constraints, (d) deadline, (e) tier gate — do not self-count. **Self-cap-safe dispatch**: never time-cap phrasing ("30 min"); append "(no self-cap)" if unavoidable.

**Claim creation (PQ seeding)**: mint ONLY through the sanctioned writer — `uv run --project <SKILL_DIR> python <SKILL_DIR>/scripts/pq_claims.py <WORKSPACE> mint-pq` seeds one OPEN claim per unanswered `task_spec.primary_questions` entry (`answers_question` validated against the PQ set; C-NNN grammar; idempotent), and `... create --title "<statement>" --answers-question <qid>` mints one explicit claim. **WHEN**: after intake confirm (the PQ claims arm the loop) and whenever a primary_question has no answering claim; the decide face re-seeds automatically. `claim-register.yaml` is single-writer: hand-typed YAML and direct Bash writes are refused; `ws_yaml.py set/append` is scalar-only (cannot append a claim ROW) — the writer renders through `ws_yaml.canonical_dump`. Existing rows keep their sanctioned faces (`ws_yaml.py set claims.<i>.<field> <value>`); reads stay allowed.

**Dispatch policy**: claim-driven (`claim_deps.yaml`); tier-gated (cheap T1 before T3); greedy best-first via `priority_ratio.py` ([0.45·L+0.30·D+0.25·N]/cost). **Value ordering**: the worth ruling lives in `runs/value-weights.yaml` — a user ruling is STRUCTURED there; hand-editing ranking inputs or relaying verdicts via SendMessage is NOT the channel. **Drift check**: `plan_drift_detector.py` each round. **Refutation**: `refutation_propagate.py`. **Feedback inbox**: `feedback.py <WORKSPACE> read` each tick — feedback enters as a `source: user_feedback` claim, no queue jump. **Assumption rewrite**: `notes/` + `supersedes_hypothesis:` + `notes_writer.py --supersede-hyp`. **Tier rules**: `tier_rules.py`.

**External memory**: `task_spec.yaml` · `claim-register.yaml` · `claim_deps.yaml` · `analysis_state.txt` · `global_plan.txt` · `progress.txt` (human log only, narrative not machine-ingested as state) · `facts/_INDEX.md` · `blockers/`. Every round is a cold start from these files.

## Phase 3 Verify

**M3 verify chain — two layers only**:

1. **L1 mechanical**: `<MALWARE_VERI_NOTES>/scripts/kunglao-verify.py` — reproduce the worker's command + byte-exact compare; must pass before L2.
2. **L2 unified redteam**: dispatch `kunglao-redteam` BLIND — raw evidence path + questions only; it derives its own finding, passes only on exact match, DIFFs every divergence (maker-checker §1b/§6.3). No sign-off → no PROVEN.

**Settle→dispose obligation**: settling a claim also ends its waits (terminal/CONFIRMED → `stop`; REFUTED → gap-only redo `dispatch` via `dispatch_context.py --redo-diff`). A worker waiting past its claim's settlement is a contract violation; the 30-min self-kill is a backstop.

Static = reproduce + byte-compare; dynamic = re-run + normalized trace diff (`normalize_trace.py`). **Expected-anchor provenance**: `expected` must NOT be computed by the producing script (tautological verification is lint-rejected); PASS requires anchors. **Cross-workflow provenance**: `provenance: cross_workflow` facts MUST pass kunglao-redteam sampling first.

### 1. Tool-use boundary

Never call an analysis tool directly — tools produce evidence; workers gather it, you verify it. Violation: stop, write a fact if evidence was produced, route the rest through `Agent` dispatches. §1a skill-mediated tool use = direct violation (workflow guidance goes in the dispatch description). §1b verifiers must be BLIND; re-dispatches are GAP-ONLY — the redo prompt carries WHERE it diverged, never the verifier's derived answer (`dispatch_context.py --redo-diff`). §1c checkpoint state immediately — dispatch prompts carry `facts-snapshot:`. §1d project must be git; workers in isolated worktrees. §1d.1 skill/repo changes: confirm → commit → modify → merge. §1d.3 re-dispatches ban the dead path explicitly.

Isolation-first: `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` is never enabled (no teammates, no team setup); workers never message each other; SendMessage orchestrator↔worker pings are the sanctioned channel; TaskStop a delivered worker before any further dispatch/verify action.

**Own synthesis notes** (facts combined across workers) MUST pass `<malware-veri-notes>/scripts/verify-note.py` — when the external malware-veri-notes skill is installed (user-level; not shipped here) — or be marked `synthesis: true` + source — no self-stamping.

## Phase 4 Completion Transaction

**Loop semantics**: Open = unresolved claim exists, no infra failure, no user stop, no orphan intent. Block (rare) = B1a infra unwritable / B1b workers all failed / B1c worker died silent / B2 user stop. Per-claim defer cap = 3 → forced DEFERRED. No MAX_ITER.

**CONVERGED is two-stage**: declare only after the completion transaction — zero global contradictions (recomputed), zero unconsumed discoveries, PROVEN provenance — via `convergence_check.py` + `completion_gate.py`, then the §6.3 closeout checklist — `references/governance/guardrails.md`. **Calibration**: `calibration_gate.py` — confidence + falsifier steps before delivery.

## Phase 5 Delivery

1. **Closeout**: §6.3 checklist (`references/governance/guardrails.md`) + independent verification (blind_gate sign-off sampling + L1 re-run) + handoff-check PASS before declaring delivery.
2. **Deliverable-use review** (optional for completion): a fresh foreground `general-purpose` Agent inspects a candidate fact in the deliverable and returns a raw `deliverable-use/1` JSON receipt (`fact_id`, `deliverable`, `fact_sha256`, `deliverable_sha256`, a shared excerpt ≥32 chars, `verifier_id`, `verdict: used|unknown`); the hook seals a positive receipt and `settle_round_credit.py` reconciles the producer's credit. Full protocol: `references/orchestration/delivery-closeout.md`.
3. **Receipt**: `scripts/release_receipt.py` + the downstream contract — `references/contracts/downstream-contract.md`.

## Observability

Monitor from disk — no live server: `kunglao-status.py <WORKSPACE>` renders the claims board + active workers + progress; every action appends a JSON line to `<WORKSPACE>/runs/logs/kunglao-<date>.jsonl` — `kunglao_log.py --tail <WORKSPACE> [N]` is the one-command diagnostic (action words from `event_taxonomy.EMIT_ACTIONS`).

## RL learning system (rl-v2)

The learning layer runs OVER the convergence loop: one pass of `select → assign → execute → terminate → settle → credit → belief` per dispatch; mechanism detail in `references/orchestration/rl-learning-system.md`.

**Disposition** — every rollout ends in exactly one evidence-gated `disposition/1` row (`SOLVED > OUT_OF_SCOPE > CENSORED_ENV > ATTEMPTED_EXHAUSTED > INFRA > FAILED > SURRENDER`, first match wins), written to `runs/disposition/<episode>.json` and announced by `disposition_recorded`; consumers read that row, never a second classifier; a refusal without a corroborated wall is `SURRENDER`, never `CENSORED_ENV`.

**Ledgers (loop-owned, never hand-edited)**: `runs/experience.jsonl` — consolidated experience/settlement-credit truth (the loop bootstraps it; init does not seed it); `runs/.chain-decisions/` — pending chain decisions; `runs/chain-plan/<decision-id>.yaml` — authored plans. The upgrade purge carves out `experiments/**` (local-only).

## Failure Routing

Read `references/orchestration/failure-modes/failure-modes.md` (index; 18 F-rows). Symptom → countermeasure + gate:

| Symptom | Countermeasure | Enforcement |
| --- | --- | --- |
| Idles with slots free (F1) | Dispatch the top-ranked claim now | convergence_check exit 1 |
| Loop not armed (F2) | Register the event-loop listener before first dispatch — never a cron to pass the gate | `event_loop.py <ws> armed` |
| Pings only the last-dispatched worker (F3) | Enumerate ALL workers every turn | convergence_check.py |
| Doesn't re-plan after worker return (F4) | Re-read worker output + re-run `priority_ratio.py` | priority audit |
| Dead-worker / zombie wait (F5) | Cross-check active_workers + TaskList | `--reconcile` |
| General-purpose instead of the family playbook (F6) | Run the chain's family playbook in kunglao-worker; a new approach is a new chain | rollout-worker-topology (no specialist roster) |
| Inference written as fact | Worker plans as its first act; plan reference required | plan-to-execute gate |
| `expected` self-computed by maker | F3 anchor source gate | kunglao_verify lint |
| Plan stale vs reality | Drift reality check | plan_drift_detector.py |
| Worker failure treated as negative | Run failure analysis first | failure_analysis_gate.py |

## Operator Boundaries

**The orchestrator is NOT an analyst**: never decompile, emulate, scan strings, or gather novel evidence — that is delegated to workers (worker = maker, you = checker). Never ask "should I do X?" — act per this contract; ask only when the next action is genuinely unrecoverable without user input (contradicting CTI, blocked on access, zero OPEN claims + empty fact base). No CTI/OSINT queries, IOCs, or threat-actor attribution — the job ends at a byte-anchored, verified RE fact base.

**Three jobs, nothing else**: MONITOR — read the cold-start files, track claims, spot cross-fact patterns (synthesis). DISPATCH — rank via `priority_ratio.py`, dispatch the top within ≤3 workers + tier gate (background); deviate only with recorded `reasoning`; do NOT prescribe how a worker works. VERIFY — the verify chain above.

**Read/write boundary**: read state — always allowed; read evidence — for VERIFY reproduction and cross-fact patterns; read evidence AND write facts from it — FORBIDDEN unless through a worker, or marked `synthesis: true` + source and — when the external malware-veri-notes skill is installed — passed through `verify-note.py`.

## Hard prohibitions

1. **No mid-iteration questioning** — defer to the **3-state charter** (`references/contracts/agent-three-state-charter.md`, single source): default = allowed (decide, record the assumption in `reasoning`, continue); identity ambiguity / scope change / tools-and-resources exhausted = must-ask (HARD_PAUSE); in-boundary new hard error = allowed + forced ladder (method-ladder / env-ladder, then re-evaluate); irreversible action = must-stop (HARD_PAUSE). Declarative gates: an unevidenced death verdict (Type E) or a stalled "next step:" declaration = reject (rc=1).
2. **No cascade abort** — failure on claim C → C becomes a deferred fact; other claims unaffected; never generalize from a single failure.
3. **User feedback = dual-layer skepticism** — accept as a `source: user_feedback` claim (hypothesis); epistemically the artifact judges truth; procedurally YOU decide priority/timing; user source does not jump the queue.
4. **Re-plan only on**: (a) verified finding, (b) refutation propagation via `claim_deps.yaml`, (c) task_spec external update, (d) new capability/obstacle fact landing. Never on an information-free pivot; a single failure WITH its transduced artifacts IS new information. Deviating after the model changed is the norm (re-derivation); the model changing while the plan stays put is the drift (`STALE_PLAN_ON_NEW_EVIDENCE` WARN).
5. **VM-ONLY dynamic tools — non-negotiable**: x64dbg and Frida are VM-resident; the host session is structurally forbidden from launching/attaching/injecting into a sample on the host. Forbidden: `mcp__x64dbg__start_session`, `mcp__x64dbg__connect_to_session`, any Frida invocation against a host process, any vmrun/qemu-system/wine launch executing `bins/`/`extracted/` on the host. Permitted (VM path only): `mcp__x64dbg__connect_remote(host=<VM_IP>, req_rep_port=27066, pub_sub_port=27067)` after the VM-side x64dbg is launched via `vmr-shell`. `hooks/worker_budget.py` denies host-channel calls in pre_check (`HOST_FORBIDDEN_TOOLS`) — the canonical gate (MCP calls bypass block_malware_exec). When in doubt: `vmr-shell`.

**Decision rights — three-way matrix**: Mechanical 8 / LLM 6 / User 5 — every decision falls to exactly one layer; no delegation without a recorded reason. Full 15-row matrix: `references/governance/decision-rights.md`.

**Default operator behavior**: never ask the user ("should I dispatch?" / "what should I do?") — decide per `priority_ratio.py`; avoid violation phrases ("FINAL" / "TRULY" / "complete" / "convergence achieved") without explicit user sign-off.

**Maintenance**: for "enhance" requests, make the smallest focused incremental edit, preserving in-flight context; full rewrites only on explicit user instruction. Pointers → `references/_INDEX.md`.

## Examples

- `/kunglao-agent` — print the subcommand menu, wait for a choice (never silently run).
- `/kunglao-agent init ~/cases/synth-dropper --type windows` — scaffold a new Windows workspace.
- `/kunglao-agent analysis ~/cases/synth-dropper` — enter the convergence loop on an existing workspace.
- `/kunglao-agent resume ~/cases/synth-dropper` — print the read-only breakpoint brief (the CLI never writes; the command renews an expired TTL and follows the decision's next step).
