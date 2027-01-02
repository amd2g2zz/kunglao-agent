# Dispatch Protocol — issue #452 (structured dispatch protocol)

## Why

The retired dispatch admission gate parsed the prompt with the regex `[T<N> tools=...] claim <C-NN>`:
- on parse failure it `return 0` (silent) — **recognition failure emits no observable signal**
- no version field; a minor regex change breaks it (MITRE L2-9)
- when the orchestrator's prompt format changes, the gate fails silently

Design goals:
- **Observable**: recognition failure must emit an observable signal (stderr / hookSpecificOutput)
- **Evolvable**: versioned; new versions add fields without breaking old callers
- **Machine-parseable**: JSON > regex; the gate tries JSON first

## Protocol v2 (the emitter contract, #1197)

Every lawful EMITTER ships the v2 action tuple:
```json
{"kunglao_dispatch": {"version": 2, "claim": "C-409", "tier": 1,
  "tools": ["pe_analyze", "strings-classify"], "agent": "kunglao-worker",
  "action_type": "dispatch", "context_recipe": "facts_snapshot",
  "verification_mode": "none", "control": "continue"}}
```
The four action fields are non-empty on every emitter path (decide-face
chain-plan dispatch, e2e worker/verifier/redteam/distill/expand dispatch,
`DispatchRequest`, blind-gate redteam remediation). The READER keeps v1
parseable for historical replay; an emitter that omits a field is a loud
defect (`gate_error:envelope_v1_shape` naming the gaps), never a silently
served shape.

## Protocol v1 (new)

JSON prefix embedded in the Agent tool prompt:
```json
{"kunglao_dispatch": {"version": 1, "claim": "C-409", "tier": 1,
  "tools": ["pe_analyze", "strings-classify"], "agent": "kunglao-worker"}}
```
Fields:
- `version`: protocol version (integer)
- `claim`: required, format `C-\d+`
- `tier`: required, 1 / 2 / 3
- `tools`: optional, string list — omit `tools=` unless the chain names
  specific instruments for this dispatch. The worker's frontmatter rack
  governs what it may use; the gate does not curate racks.
- `agent`: optional, worker name (analysis work always names `kunglao-worker`; role agents are dispatched by protocol position)
- `task`: optional, free-text task description
- **`reversible`: optional, boolean (#447 mechanical-first, LLM backstops recall)** — the agent explicitly
  declares whether this dispatch is irreversible. `"reversible": false` is a **language-independent** must-stop
  signal: the dispatch admission face HARD_PAUSEs on the structural field directly, no natural-language
  inference. Default = true (ordinary dispatch).

  Who decides reversible's value: the mechanical layer runs first (a command-grammar hit on `vmrun delete` /
  `git push --force` is irreversible regardless of the declaration); on a mechanical recall miss (wording matches
  no pattern), the orchestrator's semantic judgment backstops — recognizing irreversible means declaring
  `reversible: false`, landing the semantic judgment back in a structured field. **Judge semantically, execute
  mechanically.**

- **`trace_id`: optional, #879 trace identity layer** — mission chain id, format
  `tr-<mission>-<seq>` (`scripts/kunglao_log.TRACE_ID_RE` single source). All ledger lines of the same
  mission (dispatch→worker→settlement) join on it; invariant within a mission
  ("a mission keeps its trace_id"), seq increments only on mission restart. If the orchestrator declares a legal
  value, the gate reuses it; missing → dispatch_gate assigns one mission-stably
  (`runs/.trace-state.json`, emits a `trace_allocated` line); illegal declared value → stderr
  WARN + reassignment. Worker return channel: worker-status line `| trace: <id>` +
  fact frontmatter `trace_id:` (same channel as the claim id). Unattributed rate = share of ledger lines missing
  trace_id (`kunglao_log.unattributed_rate`).

- **`read_targets` + `read_fallback`: version-scoped** — the coordinates the worker
  reads FIRST, resolved by the orchestrator BEFORE dispatch (GitNexus `context <symbol>` for code,
  `rg -n` for non-code), plus the re-anchor strategy used when a coordinate no longer matches at
  execution time (file revised, heading moved, path gone). Shape:

  ```json
  "read_targets": [
    {"path": "hooks/recall_inject.py", "symbol": "_section_anchor",
     "why": "the anchor rule under change"},
    {"path": "runs/plan-C409.md", "lines": [1, 40], "missing": true}
  ],
  "read_fallback": "symbol-first",
  "relevance_fallback": "semantic-decide"
  ```

  Validation (`hooks/lib_kunglao.py:read_targets_status`): each target carries `path` + exactly ONE
  of `symbol` / `lines` (`1 <= start <= end`); the path must stay INSIDE the workspace and be a
  regular file (`missing: true` declares a to-be-created file); `read_fallback` is REQUIRED
  whenever targets are present. The two fallbacks cover two orthogonal failure classes:
  - **locate failure** (file/range no longer matches) — `read_fallback`:
    `symbol-first` (re-resolve the line range from the symbol), `heading-first` (reference cards:
    `rg -n '^#{1,6} ' <path>` then the best-overlap section), `exact-or-gap` (no match → stop and
    record the GAP).
  - **relevance failure** (the coordinates read fine but the content does NOT address the current
    question/scenario) — `relevance_fallback`, optional, default `semantic-decide`: no mechanical
    rule can resolve this, so the decision is delegated to the worker's LLM: revise the plan,
    request a corrected target, or record the GAP with its reasoning. Never keep searching the
    tree for something that merely looks related.

  Enforcement is version-scoped: **v1 envelopes stay ADVISORY** — `hooks/worker_budget_sinks.py:pre_check`
  (placed BEFORE the method-family audit writes its sampler/quarantine rows) emits a
  `read_targets_advisory` row (ok / missing / opt_out / malformed) and the dispatch proceeds.
  **v2 envelopes** (the action-tuple protocol: `action_type` / `context_recipe` /
  `verification_mode` / `control`) **REQUIRE the block**: a missing/malformed `read_targets`
  REJECTs (`REJECT readtargets`) and emits a `read_targets_gate` row. Explicit opt-out in both
  versions: `"read_targets": "none (reasoning: ...)"`. Precondition: an envelope whose
  `claim` / `tier` does not parse as `C-\d+` / 1-3 is a non-claim prompt (`not_dispatch`) and is
  not enforced.

## Protocol v0 (compat)

`[T<N> tools=a,b] claim C-NN ...` — the existing regex form, **still supported**.

## Parse order

1. **First**: JSON prefix parse (`version: 1 | 2` → the matching path)
2. **Fallback**: v0 regex (`[T<N> tools=...]` → v0 path)
3. **Failure**: emit a warning (breaks the silent return 0), return 0

## The recognition-failure signal

When the gate fails to parse:
- **stderr**: write `dispatch_gate: unrecognized dispatch protocol (v0/v1 both failed)`
- **hookSpecificOutput.additionalContext**: inject "dispatch gate inactive" information so the
  orchestrator sees the gate did not fire (the original silent behavior hid this fact)

> Injected-message format (#55): gate verdicts (REJECT/HARD_PAUSE/correction injection) are wrapped in
> `<gate-verdict>`, knowledge recall in `<kunglao-facts>` —
> the eight-tag standard: [xml-injection-standard.md](../contracts/xml-injection-standard.md).

## Compatibility

- v0 prompts keep working
- v1 prompts take precedence
- old callers need no migration; new callers may choose v1

## Dispatch prompt markers (#496 decision teeth, declarative)

Three in-prompt markers are consumed by the dispatch admission faces, all through the declarative channel of
"judge semantically, execute mechanically" (prose enumeration is never exhaustive; markers are enumerable):

- **`agent-reasoning: <reason>`** — when the dispatch target is not priority_ratio's (#499 sole authoritative
  scorer, via `worker_budget.check_priority`) top-1, this marker **must** be carried
  (the #496 top-1 marker discipline): no marker → REJECT (exit 2); marker present → allow and
  leave a trail (unified log `runs/logs/kunglao-*.jsonl`, action=`priority_deviation`).
- **`capability-disproof: <family> (why it failed)`** — when the target claim (including its
  `obstacle_for` parent chain) has a #495 `validated_capability` proving a tool family
  (frida/ghidra/x64dbg/...) and this dispatch declares a **disjoint** tool family, the marker **must** be carried
  naming the disproven family: trajectory-1 example — frida✓ in hand, switch to xposed, must show frida✗.
  No marker → REJECT; marker present → allow and leave a trail (action=`capability_switch`).
- **`[strategy <id>]`** — optional (mechanism reserved, not forced): when carried, the dispatch allow-path
  appends a line to `runs/strategy-log.jsonl`; historical failures of the same strategy (derived via #495
  `covers_attempt`, no new writers) lower that claim's ratio-novelty score — the same play failing repeatedly ranks
  lower.

## See

- `hooks/worker_budget_sinks.py` — dispatch admission implementation
- `hooks/lib_kunglao.py` — `parse_dispatch(text)` shared parsing
- `scripts/priority_ratio.py` — capability-card pure criteria + strategy novelty consumption (#496)
- `openspec/changes/issue-452-dispatch-protocol/` — full spec/design
- `openspec/changes/issue-496-decision-teeth/` — decision-teeth spec/design

## Runtime contract (moved from the main skill)

The main skill states these as terse rules; this section carries the full
operational detail for the dispatch runtime.

### Coordinates-first dispatch (version-scoped)

Before writing a dispatch, resolve each task target to exact coordinates:
`node .gitnexus/run.cjs context <symbol>` (filePath + startLine/endLine) for
code, `rg -n` for non-code. Carry them in the envelope as `read_targets`
plus the `read_fallback` the worker applies when a range has drifted
(`symbol-first` / `heading-first`, or `exact-or-gap` which ends in a recorded
GAP, never a tree search). When the coordinates read fine but the content
does not address the question/scenario, that is a RELEVANCE failure: the
worker decides per `relevance_fallback` (default `semantic-decide`) — revise
the plan, request a corrected target, or record the GAP with reasoning.
`read_targets: none (reasoning: ...)` is the explicit opt-out. Enforcement is
version-scoped: v1 stays advisory (`pre_check` logs `read_targets_advisory`,
never rejects), while v2 envelopes (the action tuple: `action_type` /
`context_recipe` / `verification_mode` / `control`) REQUIRE the block —
missing/malformed REJECTs as `REJECT readtargets` and logs
`read_targets_gate`. The worker reads these coordinates FIRST, before the
recall cards.

### Fire-and-continue

Launch the worker as a BACKGROUND task and return to the tick loop
immediately — NEVER wait inline on a worker's completion. A foreground Task
call blocks the whole orchestrator: parallelism collapses to 1, the tick
loop never fires, smart pings are never sent, and stuck workers sit
undetected. The per-turn flow: convergence check → dispatch top claims
(background, ≤3) → immediately re-enter MONITOR (enumerate ALL workers,
TaskOutput non-blocking, ping silent ones, TaskStop delivered ones).
Completion is discovered ON A LATER TICK via the worker-status flip +
TaskOutput — then classify, update `claim-register.yaml`, re-run
`priority_ratio.py`, dispatch the new top. `hooks/worker_budget_gates.py`
counts active workers from `runs/worker-status-*.md` (`scan_active_workers`),
so a dispatched-but-unwritten worker is invisible to the ≤3 gate — which is
why the worker-side rule (status file FIRST, before any tool use) is
mandatory, and why the orchestrator must not fire 4 launches in one turn
assuming the gate will catch it.

### Slots

Slots are a chosen dispatch parameter, never an auto-fill: how many workers
run concurrently is an EXPLICIT orchestrator decision made per dispatch
round, range 1..5 (min 1, max 5; 0 and 6 refuse), NOT defaulted and NOT "as
many as the free slots allow". A conscious choice of 1 is a legal, often
correct round — serial execution when the next dispatch's shape depends on
the previous result. The chosen slot count is recorded at the decision row
for audit. The rl-v2 parameter contract (`scripts/rlvr/action_params.py`,
the fail-closed spec card) is the enforcement face the loop reads. The
standing harness gates (≤3 in-flight, worker_budget) still bind on top of the
chosen count.

### Plan-to-execute

The FIRST dispatch of a claim needs NO pre-existing plan (never ghostwrite
one); planning is the worker's first act of execution (`runs/plan-C<NN>.md`,
citing `dispatch-anchor: <dispatch_ts>`). Any re-dispatch beyond the planning
round requires the plan reference; the plan-author provenance check REJECTS
an uncited pre-dispatch plan. Plans carry the state machine + `revision: N`;
re-planning appends a `## revision-N` segment. When `plan_reviser.py --check`
exits 3 (`suggest_revision`), you MUST produce a revision via `--apply` —
"no change" still records a no-change revision. The dispatch prompt must
carry `facts-snapshot:` or the dispatch is REJECTED; deviating from the
top-ranked claim requires `reasoning:` in the prompt.

### Shelf-miss and online distillation

When a worker's status carries a `shelf-miss: <token>` marker (or
`runs/distill-trigger.json` exists — the SubagentStop closure stamps it after
scanning), the tool shelf has no viable candidate for that capability. Handle
it as a bounded, budget-governed act:

1. **Check the budget**: `runs/distill-budget.json` — per-run caps are hard;
   the engine CLI is the single spender. No budget → no distillation.
2. **Dispatch ONE distillation act**: a `kunglao-distill` agent act with the
   reserved claim id `distill-<attempt-n>` (never in the claim register).
   Formulation-first retrieval: the dispatch prompt CARRIES the stamped
   problem formulation + per-facet coverage matrix from
   `runs/distill-trigger.json` — the facets are the retrieval queries;
   retrieve PER FACET; hit cards are validated starting points; corpus-lack
   facets are the web-face priorities. Instruct: retrieval from the local
   re-library FIRST, then the web face (URL + access date recorded; never
   directly proven); METHODS extraction over case specifics; case expansion
   capped at depth 1 / breadth 3.
3. **Stage**: the act stages its report + candidates under
   `runs/distill-candidates/<attempt>/`.
4. **Land**: run the engine's landing face —
   `uv run --project $REPO python $REPO/scripts/online_distill.py <ws> --land runs/distill-candidates/<attempt>`.
   The ENGINE validates the report, runs every candidate against the anchored
   sample bytes, and lands satisfied candidates into `<ws>/tools-local/`
   (usable immediately in-run). The global shelf is NEVER written at runtime
   — promotion is a post-run wave through the standing distill quality gate.

Workers land their `shelf-miss` marker the moment full-shelf selection fails;
distillation frequency is budget-governed, never prohibited.

### Tool-first

The toolfirst gate is ADVISORY (REJECT demoted) — a keyword hit without a
marker only logs a `toolfirst_advisory` ledger row and proceeds, it never
rejects. The citation contract stands: a dispatch whose task matches a
registered `tools/_INDEX.yaml` capability carries `tool-catalog: <tool-name>`
(or `tool-catalog: none (reasoning: ...)`). T1_DIRECT: if a registered tool
directly covers the task, execute it first before any decomposition.

### Rotation, Ghidra, playbook topology

When `rotation_induction` fired, a re-hook-and-retry dispatch is REJECTED —
the prompt carries `rotation-experiment: rotation-characterization` per
`references/re-library/dynamic/rotation-characterization.md`.

Ghidra jobs: single sweeps via `ghidra-recon`/`ghidra-decompile-functions`;
long runs async via `ghidra_job` (keep ticking); two-sample diffing via
`ghidra_diff`.

Every analysis chain runs through `kunglao-worker`; the chain's method family
(from the recorded chain decision) selects its playbook in
`references/methods/_INDEX.md`, and the worker's plan names it.
`route_capability.py` still suggests a tool chain but emits no worker
recommendation — there is no specialist roster and no agenttype gate. A
different approach mid-chain is a NEW chain, never a fork.

### Init-worker path

If the workspace lacks init completion, dispatch `kunglao-init-worker`
(type-aware init; target alignment exits 8 with a pending list the worker
resolves via AskUserQuestion + `--resolve`). Init runs `toolchain.py` BEFORE
scaffold and REFUSES on HARD FAIL (exit 4; retry idempotent) — remediation
follows ownership tiers (AGENT-DO the worker attempts with
`KUNGLAO_AGENT_DO=1`; HUMAN-ONLY relayed as blockers; LANE-CONDITIONAL
follows the declared lane). No analysis dispatch on an incomplete workspace;
T2/T3 dispatches carry a static-gap list.
