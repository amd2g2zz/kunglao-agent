# Tasks

> Re-execution note (2026-12-09): the first draft of this change lived in a `/private/tmp` worktree that was deleted before any commit; all tasks below are reset to unexecuted and must be re-verified against the rc4 tip.

## 1. Decision persistence

- [x] 1.1 Write failing tests: a chain decision leaves `runs/.chain-decisions/pending-<claim>.json` (schema `chain-decision-pending/1`, `decision_id`, claim, family, `prior_chains`, signature) **before** the dispatch executor is invoked; verify RED with `uv run pytest tests/test_event_loop.py -q -k chain_decision`.
- [x] 1.2 Implement the pending write in `chain_decision`/`decide_chain` (atomic write, one record per claim, newest wins); verify 1.1 turns green.
- [x] 1.3 Switch the decision's draw to `task_open_signature(ws)` and pin it in a test (fresh-snapshot hashes no longer used); verify `uv run pytest tests/test_event_loop.py -q -k signature`.

## 2. Dispatch consumption

- [x] 2.1 Write failing tests for the family face: a dispatch of the decision's claim executes the decision's family (`method_source=declared`, `deviates` recorded when the sampler disagrees); an envelope family conflict is recorded and the decision wins; `.verify` with `uv run pytest tests/test_worker_budget_sinks*.py -q -k decision`.
- [x] 2.2 Implement the pending read + one-shot consumption (`consumed_by`) in the family face; verify 2.1 green and the no-decision legacy path unchanged (existing tests still pass).
- [x] 2.3 Add stale-path tests: claim not dispatchable / newer decision / chain terminal → record expires and the dispatch falls through; verify with the same suite.

## 3. Chain attribution

- [x] 3.1 Write failing tests: `rollout_chain.open` stores `decision_id` when the dispatch consumed a decision, and omits it otherwise; verify `uv run pytest tests/test_rollout_chain.py -q -k decision_id`.
- [x] 3.2 Extend `open` with the optional `decision_id`, pass it from the dispatch chain-open face, and verify green.

## 4. Completion attribution

- [x] 4.1 Write failing tests in the production-terminal suite: recorded decision + no chain → unexecuted reason; matching terminal+step+settled chain → pass; unrelated complete chain → still refused; no decision → legacy pass; verify RED.
- [x] 4.2 Implement decision-attributed `_require_chain_contract` and the two distinct retry reasons; verify 4.1 green.

## 5. Integration

- [x] 5.1 Run the mock round harness end to end on the fixture unit (scripted fake model; 12 green). The decision→execution family equality the harness does not drive (it calls `method_sample` directly, not `decide_chain`) is covered by the new gate/open/Stop tests.
- [x] 5.2 Run the affected suites serially (`pytest -n 1`): `tests/test_event_loop.py tests/test_rollout_chain.py tests/test_worker_budget_sinks*.py tests/test_mock_round_harness.py`; verify green.
- [x] 5.3 Regenerate `deploy-manifest.yaml` after the code edits (the manifest pins per-file sha256) and verify: `uv run python scripts/deploy_manifest.py --write` then `--verify` (670 entries verified).

## 6. Single-worker topology (owner ruling 2026-12-05)

- [x] 6.1 Replace the `dispatch` action with `run_chain` in `ACTION_SPACE`, the policy legal mask/attribution, `decide_chain` (plan rides `state.chain_plan`) and the default executor; verify `tests/test_event_loop.py` green.
- [x] 6.2 Move the five analysis specialists to `references/methods/`, add `_INDEX.md`, rewrite `agents/kunglao-worker.md` as the rollout-chain executor, and update the instruction surface (SKILL.md / rules / convergence-loop / guardrails / dispatch-protocol / operational-mechanics / downstream-contract / xml example) to the single-worker/playbook topology.
- [x] 6.3 Retire specialist claim routing: exclude role agents in `route_capability.load_specialist_table` (agent_type None), rewrite `test_route_capability.py` / `test_specialist_gate.py` to the retirement contract.
- [x] 6.4 Update `kunglao-init.ROLE_DISPATCH` to the new roster and repoint the agent-contract tests (`test_agents_lint`, `test_agents_hygiene`, `test_agent_contract_sync_344`, `test_lane_routing_208`, `test_specialist_contract_expansion`).
- [x] 6.5 Re-run the affected suites and record the result: event_loop 52, rollout_chain 55 (107 passed), worker_budget+battery 143+34, topology/route/agent-contract 226, lane 266, golden/renderer 161 — all green.
- [x] 6.6 Regenerate `deploy-manifest.yaml` after the topology edits (agent files moved, scripts changed) and verify with `--verify` (672 entries verified).
- [x] 6.7 Regenerate the four CLAUDE.md goldens through the documented sentinel renderer (role-table diff only per fixture).
- [x] 6.8 Retire the agenttype battery entry end to end (battery.yaml, checks tuple, REJECT_FIXES, battery registry test list, liveness fingerprint) — the gate was hollow once routing retired.

## Workflow follow-up

- Add a CHANGELOG bullet at the next release cut.
- Archive the change after review approval and CI is green.

## 7. Relay handoff (owner ruling 2026-12-05: the loop is a relay)

- [x] 7.1 Write failing tests for `scripts/rlvr/rollout_relay.py`: `runs/rollouts/<rollout-id>.json` (schema `rollout-relay/1`); opening a chain opens its relay; a segment handoff is written by rollout id and read back; `relay_plan` returns continue / verify / settle for the open chain states; settlement marks the relay settled; two relays cannot own one rollout id. Verify RED.
- [x] 7.2 Implement the relay module (atomic writes, one record per rollout id) and verify 7.1 green.
- [x] 7.3 Wire `decide_chain` to consult `relay_plan` first: an open chain emits the relay step (continue/verify/settle) instead of a new decision; a new chain opens its relay and hands the plan to `run_chain`. Verify with `tests/test_event_loop.py`.
- [x] 7.4 Mark the relay settled from `settle_round_credit` after the close face (fail-open with a canonical warning on persistence failure) and verify with the settlement suite.
