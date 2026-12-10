# Design

## Context

See `proposal.md` — Why. The current code paths this design moves:

- `scripts/event_loop.py:1470-1510` — `chain_decision` samples `method_sample(signature_hash(snapshot(ws)))` (no `arm_context`); `decide_chain` logs the plan then calls `execute(ws, "dispatch", state, executors)` with no plan payload.
- `hooks/worker_budget_sinks.py:728` — the dispatch family face injects `view["actual_method_family"]` into the envelope; `:858` opens the chain with `method_family=result.get("family")`.
- `scripts/rlvr/strategy_store.py` `method_decision` — `actual = declared or sampled`: a declared family already wins, and sampler disagreement is recorded as `deviates`.
- `hooks/worker_budget_core.py` / `hooks/worker_budget_sinks.py` — the family face is the method-family owner; `dispatch_gate.py` deliberately stays family-free.
- `scripts/rlvr/production_terminal.py:_require_chain_contract` — requires "a `chain_decision` row exists" + "any complete chain"; chain rows have no decision attribution.
- Single-writer and no-quiet-switch constraints: pending state is a workspace file written atomically by the decision, never an env toggle; absence falls back to the legacy path.

## Goals / Non-Goals

**Goals:**
- The executed method family of a decision's dispatch equals the decision's family.
- Every dispatch that consumed a decision is attributable to it end to end (envelope → chain row → completion check).
- A recorded decision that was never dispatched is distinguishable from a dispatched chain that is unsettled.

**Non-Goals:**
- Deciding the worker agent, tier or tool set inside the decision: the topology has ONE executor; the decision fixes the approach family only (tier/tools remain the worker's plan).
- Fixing the decision's `arm_context` gap: the decision cannot know the dispatch-time arm tuple; it draws at the unkeyed task-open cell and the dispatch reconciles at the keyed cell (propensity for the executed family is recorded there).
- Changing the sampler's authority for dispatches without a pending decision.

## Decisions

**D1 — The pending decision is a claim-keyed workspace file, written before the dispatch step.**
`runs/.chain-decisions/pending-<claim>.json` (schema `chain-decision-pending/1`: `decision_id`, `claim`, `family`, `prior_chains`, `signature`, `created_ts`, `consumed_by`). Atomic write; newest record for a claim wins. Alternatives rejected: reusing `runs/.dispatch-decisions` (keyed by dispatch id, created *after* the dispatch begins — wrong phase); `round-strategy.json` (no per-claim granularity).

**D2 — Consumption reuses the existing declared-family machinery.**
The family face reads the pending record for the dispatched claim and passes its family as `declared` to `reconcile_declaration`. No new override path: `method_decision` already makes `actual = declared`, records `deviates` when the sampler disagrees, and computes the declared family's sampler weight for the keyed cell. An envelope family that differs from the decision is recorded as a conflict (detail on the existing dispatch row/telemetry), and the decision wins.

**D3 — One-shot consumption with explicit staleness.**
On consumption the record is marked `consumed_by: <dispatch_id>`; a second dispatch for the same claim does not reuse it. It expires when the claim is not dispatchable at dispatch time, a newer pending record exists, or its chain is terminal. Expiry is a silent fall-through to the legacy path plus one telemetry detail; no rejection (the dispatch must remain possible).

**D4 — The decision's draw moves to the task-open anchor.**
`chain_decision` uses `task_open_signature(ws)` instead of a fresh snapshot hash. This aligns the decision's read with the face the learning bank keys (the documented invariant), leaving the `arm_context` gap documented in Non-Goals.

**D5 — Chains carry `decision_id`; completion follows the decision.**
`rollout_chain.open(..., decision_id=...)` stores the id on the open row. `_require_chain_contract` reads the recorded decisions (newest per claim) and requires a complete chain whose `decision_id` matches; with no recorded decision the legacy "no requirement" behavior stands. The retry reason distinguishes `DECISION_UNEXECUTED` (decision, no chain) from `CHAIN_UNSETTLED` (chain exists, incomplete). Decision rows emitted before this change carry no id; those keep the legacy any-complete-chain requirement (read-side tolerance for existing rc4 logs, so old workspaces are not bricked on Stop).

**D6 — No new event-taxonomy vocabulary.**
Consumption is visible on the dispatch row (`method_source=declared`, decision id) and the chain row; conflicts/deviation ride the existing `deviates`/detail fields; staleness uses an existing warn face. The closed `EMIT_ACTIONS` set is not extended for telemetry that the rows already carry.

**D7 — `run_chain` replaces `dispatch` in the action space; the plan rides the loop state.**
`ACTION_SPACE` becomes `("run_chain", "probe", "reanchor", "env_repair", "wait")`; the policy's legal arm, attribution fallbacks and the default executor follow the rename. `decide_chain` sets `state.chain_plan = plan` for the duration of one `execute(ws, "run_chain", state, executors)` call, so the executor receives the claim/family/decision id without a signature change; the default executor prints an actionable `run_chain` line (claim, family, decision id, pending-file path). Dispatch is now an internal step of executing a chain, never a policy action.
Alternative rejected: keeping `dispatch` as an action name — the owner's ruling is that the policy decides chains, and a bare `dispatch` action keeps the old mental model alive in the sampler.

**D8 — One worker; specialists become method playbooks; claim routing retires.**
The five analysis specialist agent files move to `references/methods/` (verbatim, markers intact) with an `_INDEX.md`; `agents/kunglao-worker.md` becomes the rollout-chain executor and points at the playbook the chain's family selects. Role agents (redteam / settler / init-worker / verdict-scorer) stay. `route_capability` excludes role agents from the specialist table and no longer emits `agent_type`; the agenttype gate is therefore dormant (empty table → admit). `kunglao-init.ROLE_DISPATCH` shrinks to the new roster (its fail-closed roster check refuses drift). Tests/goldens that encoded the specialist topology are repointed (contract spans read the playbooks; lane/roster lists shrink; routing expectations become "no recommendation").
Alternatives rejected: deleting the specialist text (loses methodology); keeping the files as dispatchable agents (violates the single-worker ruling).

## Risks / Trade-offs

- [A stale pending record binds the wrong family] → One-shot `consumed_by` + newest-wins + claim-dispatchability check; expiry falls through to the legacy path rather than rejecting.
- [Two dispatches race for one decision] → Hook processes serialize the read-mark-write under the workspace lock used by the decision file; the loser sees `consumed_by` and falls through.
- [The decision's family is drawn at an unkeyed cell, so the decision-side propensity is not the bank's cell] → Accepted (Non-Goals); the executed-family propensity is recorded at the dispatch reconciliation, which is what settles.
- [Stop attribution becomes stricter and could surface previously-passing runs] → Only applies when a decision row exists; the message names the exact state, and the legacy no-decision path is unchanged.

## Migration Plan

None. The pending directory is created on first decision; absent files mean the legacy path. No data migration and no back-compat shim: old workspaces without decision rows behave exactly as before.

## Open Questions

- Whether a later change should give the decision the arm tuple (agent/tier/tools) for a full hard bind; deferred because it moves agent choice out of the orchestrator.
