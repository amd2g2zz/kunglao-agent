# Proposal: chain-decision-execution-binding — the planned chain becomes the executed chain

## Why

The rc4 chain decision is recorded but never reaches execution. `decide_chain` computes the plan (claim + method family + `prior_chains`), logs it, then calls `execute("dispatch")` **without passing the plan**; the dispatch family face samples again at a different address (`signature_hash(snapshot(ws))` with no `arm_context` at the decision vs `task_open_signature(ws)` plus the 5-dim arm context at dispatch — the opposite of the documented "learner read and bank must address one cell" invariant); the chain row opens with the dispatch-side sample. So `prior_chains` conditions nothing, the executed method is whatever the dispatch-time sampler or the model declares, and the Stop gate's chain requirement is attributed to "any complete chain" rather than the decision's chain. Observed symptom: a recorded rollout chain still executes as a default `kunglao-worker` dispatch and then blocks Stop because chains opened by ad-hoc dispatches are the only thing the gate can see.

## What Changes

- **Persist the decision before execution**: `decide_chain` writes a pending decision record (claim, family, `prior_chains`, `decision_id`, signature = the task-open frozen anchor, created_ts) before the dispatch step.
- **The decision is the authoritative declared family**: the dispatch family face consumes the pending decision's family as its `declared` input. The code's existing rule `actual = declared or sampled` makes that family the executed one; sampler disagreement stays visible (`deviates`), and an envelope that declares a different family is recorded as a conflict with the decision winning.
- **Fix the decision's draw address**: the decision samples at the task-open frozen anchor instead of a fresh snapshot hash (the read/bank single-cell invariant).
- **`run_chain` replaces the bare `dispatch` action**: the loop's action space becomes `run_chain / probe / reanchor / env_repair / wait`; the decision executes one `run_chain` step and hands the plan to the executor via the loop state. Dispatch is the chain's internal first step, never a policy action.
- **One worker executes every chain**: the five analysis specialist agents (floss-filter / ghidra-light / go-symbols / pefile-signature / web-re-worker) are removed from `agents/`; their method guidance moves verbatim to `references/methods/` playbooks, and `kunglao-worker` is the single rollout-chain executor that picks the playbook its chain's family names. Role agents (redteam / settler / init-worker / verdict-scorer) remain at their gates.
- **Specialist claim routing is retired**: `route_capability` emits no worker recommendation (`agent_type: None`) and the agenttype gate is dormant (empty specialist table, role agents excluded).
- **Decision-attributed chains**: `rollout_chain.open` records `decision_id`; the Stop gate requires the chain of a recorded decision (not any chain) and distinguishes "decision recorded but never dispatched" from "chain dispatched but unsettled" in its retry reason.
- **Lifecycle and telemetry**: a pending decision expires when its claim leaves the dispatchable set, a newer decision supersedes it, or its chain closes; `decision_consumed` / `decision_stale` / `decision_conflict` rows land in the unified log.

## Capabilities

### New Capabilities

- `chain-decision-execution`: the decision-to-execution binding — the pending-decision lifecycle, the authoritative-family rule, decision-attributed chain rows, and the decision-attributed completion requirement.
- `rollout-worker-topology`: the single-worker execution topology — one rollout-chain executor, method guidance as playbooks, and the retirement of specialist claim routing.

### Modified Capabilities

- (none — `openspec/specs/` is empty; the existing `rollout-chain-contract` change owns the instruction surface, not the execution binding)

## Impact

- `scripts/event_loop.py` — `chain_decision`/`decide_chain` persist the plan, fix the signature source, replace the `dispatch` action with `run_chain`, and hand the plan to the executor.
- `hooks/worker_budget_sinks.py` — the family face consumes the pending decision as `declared`; conflict/staleness telemetry; the chain open consumes the decision and records `decision_id`.
- `scripts/rlvr/rollout_chain.py` — pending-decision store; `open` accepts and stores `decision_id`.
- `scripts/rlvr/production_terminal.py` — chain completion is attributed to recorded decisions; the retry reason names the decision/chain state.
- `agents/` — the five analysis specialists are removed; `kunglao-worker` becomes the single rollout-chain executor; role agents stay.
- `references/methods/` — the five specialists' method guidance (playbooks + `_INDEX.md`).
- `scripts/route_capability.py` / `hooks/worker_budget_gates.py` — specialist claim routing retired (role agents excluded; gate dormant).
- `scripts/kunglao-init.py` — `ROLE_DISPATCH` and the rendered role table carry the new roster.
- `skills/` and `references/` — instruction-surface references updated to the single-worker/playbook topology.
- `tests/` — decision-consumption, stale/superseded decision, conflict, Stop-attribution, topology and routing-retirement cases.
