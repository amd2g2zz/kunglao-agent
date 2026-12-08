# Design

## Context

See `proposal.md` — Why. Constraints this design works under:

- The mechanism already ships (rc4, master): `scripts/event_loop.py:1495` `decide_chain` / `CHAIN_DECISION_SCHEMA = "chain-decision/1"`, `_has_open_chain` gating `_decision_step`; chain open at dispatch ALLOW (`hooks/worker_budget_sinks.py:858`), step at subagent stop (`hooks/round_closure.py:317`), close/settle via `scripts/settle_round_credit.py`; Stop enforcement `hooks/completion_gate.py:610` → `rlvr/production_terminal._require_chain_contract` (only when a `chain_decision` row exists); eval-only prompt `scripts/eval_loop_runner.py:945` `CHAIN_CONTRACT_BLOCK`.
- The instruction surface is shipped by the deployment manifest and mirrored into `<ws>/.claude/skills/`; upgrade refreshes it. No second representation of the contract is allowed (repo's no-duplicate-source discipline; the analysis skill already points at the main skill as the operative contract).
- SKILL.md files are contracts, not narratives (owner ruling): terse, no process history.
- Repo policy: no back-compat shims — stale text is replaced, not kept behind an "old flow" note.

## Goals / Non-Goals

**Goals:**
- One authoritative statement of the rollout-chain contract in the main skill; the analysis flow consumes it.
- The recorded `chain_decision` gets a documented consumer (the session).
- A mechanical drift check between the instruction surface and the enforcing code.

**Non-Goals:**
- No change to loop code, hooks, ledgers or schemas.
- No retirement of `convergence_check.py` in this change (its role is documented, not removed).
- No rc5 target-profile / lane work.

## Decisions

**D1 — Single source: the main skill owns the contract; analysis points to it.**
Add a `## Rollout chain — the unit of work` section to `skills/kunglao-agent/SKILL.md` after §1.4 (turn binding) with: decision unit, one-open-chain bound, the `run_chain` execution rule (one worker; dispatch internal), completion requirement, next-chain conditioning + cold start, seal line. `skills/analysis/SKILL.md` Flow gets one step: read the `chain_decision` record and run its claim+family through `kunglao-worker`; it does not restate the contract.
Alternative rejected: put the contract in `skills/analysis/SKILL.md` — analysis is one entry point among resume/init, and the main skill is what it already declares as the operative contract; duplicating invites drift.

**D2 — The turn's first command stays the event-loop step; `convergence_check` is scoped as the in-chain claim-level command.**
`skills/analysis/SKILL.md` Flow 3 currently presents `convergence_check` as "each tick is one mechanical decision" with the pre-rc4 decision vocabulary. Rewrite it as: the turn is one MDP step from the event loop; when the step needs a claim-level decision (in-chain dispatch/verify ranking), run `convergence_check`; new chains come only from the chain decision. This resolves the two competing "first commands" without deleting a command the code still uses.
Alternative rejected: drop `convergence_check` from the skill — a behavioral change (and a different change), not documentation.

**D3 — Drift check as a docs-contract test, pinned to code-owned literals only.**
New test module that imports the code constants and asserts the skill texts contain the distinctive literals the code owns: `chain-decision/1`, `prior_chains`, `cold_registry`, the `ACTION_SPACE` members, and (in analysis) the `chain_decision` consumption step. No prose matching beyond these tokens — the test catches vocabulary drift without freezing wording.
Alternative rejected: a lint rule in `scripts/` — a second enforcement face for a docs concern; a test is the established place for docs-contract pins in this repo.

**D4 — Contract wording is derived from code docstrings, not invented.**
The section's sentences paraphrase `decide_chain`, `_require_chain_contract` and `CHAIN_CONTRACT_BLOCK` (same three conditions, same cold-start marker). This keeps the instruction surface falsifiable against the mechanism and gives the drift test real anchors.

## Risks / Trade-offs

- [Doc rot returns via prose the drift test does not pin] → The test pins the code-owned literals; the prose clauses map 1:1 to the same three conditions `_require_chain_contract` enforces, so a semantic drift requires a code change that the literals also catch.
- [Analysis flow's `convergence_check` scope is misjudged] → Task 2 includes verifying `convergence_check`'s actual callers on `origin/master` before writing the sentence; if it is already superseded by the event-loop path, the sentence says so and the command reference is removed.
- [SKILL.md length] → The added section is ~30 lines; the file stays well under the 800-line file norm and within the "contract not narrative" bar.
- [Existing workspaces keep stale skill copies until upgrade] → Expected: upgrade refreshes deployed skills; no version gate needed because the text is descriptive, not enforced by the workspace copy.

## Migration Plan

None. The texts ship with the next release; deployed workspaces receive them through the standard upgrade refresh. Rollback is a revert of the two skill files and the test.

## Open Questions

- Whether `convergence_check.py` should eventually be folded into the event-loop step is a mechanism question for a later change; it does not alter this contract or the task breakdown.
