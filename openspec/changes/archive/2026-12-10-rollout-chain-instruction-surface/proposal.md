# Proposal: rollout-chain-instruction-surface — the chain contract reaches the instruction surface

## Why

rc4 shipped chain-level decisions as its headline mechanism (decision product = one rollout chain; dispatch is the chain's first step; the next chain is conditioned on prior settled chains), but the production instruction surface never states it. `skills/analysis/SKILL.md` still describes the pre-rc4 tick vocabulary, and `skills/kunglao-agent/SKILL.md` mentions rollouts only as a deadline timer, a disposition row and the RL learning protocol. The contract exists only in code (`event_loop.decide_chain`), the eval harness prompt (`eval_loop_runner.CHAIN_CONTRACT_BLOCK`) and the Stop gate — so eval models are told the contract and production sessions are not. In production a chain is only a side effect of the dispatch hook, `chain_decision` has no documented consumer, and the Stop gate is vacuous when no decision row exists.

## What Changes

- **Main skill, new contract section** (`skills/kunglao-agent/SKILL.md`): "Rollout chain — the unit of work". States the decision unit (claim + method family + `prior_chains`), the open condition (no open chain + a dispatchable claim; at most one open chain), the `run_chain` execution rule (the single `kunglao-worker` executes the chain; dispatch is internal), in-chain policy actions, the close/settle requirement (terminal + ≥1 step + settled `round_credit`, or censored), next-chain conditioning via prior settled credit (Thompson draw; cold start = registered vocabulary, `prior_source=cold_registry`), the Stop-gate condition, and the seal boundary (unsealed/tampered chain rows are not evidence).
- **Analysis skill flow corrected** (`skills/analysis/SKILL.md`): Flow 3 replaces the bare pre-rc4 tick listing with the chain decision + MDP step, including where to read the `chain_decision` record and that the session must execute its claim+family; the `convergence_check` command is scoped explicitly (which turn it belongs to) instead of competing with the event-loop step.
- **Docs-contract tests**: pin that the instruction surface enumerates the same chain vocabulary as the code (`chain-decision/1`, `ACTION_SPACE`, the Stop-gate condition, `prior_chains`, cold-start marker), so the documentation cannot drift from the mechanism again.
- No runtime behavior changes; no new gates. This change makes the already-enforced production contract legible and testable.

## Capabilities

### New Capabilities

- `rollout-chain-contract`: the orchestrator-facing contract for the unit of work — decision unit, chain lifecycle, settlement requirement, next-chain conditioning, Stop-gate condition, and the instruction-surface obligation that the contract stays stated and drift-free.

### Modified Capabilities

- (none — `openspec/specs/` is empty in this repo; this is the first capability)

## Impact

- `skills/kunglao-agent/SKILL.md` — new "Rollout chain" section; cross-references from Phase 2 and the RL section.
- `skills/analysis/SKILL.md` — Flow 3 rewritten to the chain/MDP step; `convergence_check` scope clarified.
- `tests/` — a docs-contract test module pinning the skill text against the code enums/schemas (no runtime gates touched).
- No code paths, hooks, ledgers or schemas change; the mechanism already ships in rc4.
