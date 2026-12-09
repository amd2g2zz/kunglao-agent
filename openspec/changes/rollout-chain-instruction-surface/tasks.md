# Tasks

> Re-execution note (2026-12-09): the first draft of this change lived in a `/private/tmp` worktree that was deleted before any commit; tasks are reset to unexecuted and must be re-verified against the rc4/rc5 code.

## 1. Pre-write verification

- [x] 1.1 Re-verify the mechanism anchors on `origin/master`: `decide_chain` / `_has_open_chain` / `CHAIN_DECISION_SCHEMA` in `scripts/event_loop.py`, chain open (`hooks/worker_budget_sinks.py`), step (`hooks/round_closure.py`), close (`scripts/settle_round_credit.py`), Stop condition (`hooks/completion_gate.py` → `rlvr/production_terminal._require_chain_contract`), `CHAIN_CONTRACT_BLOCK` (`scripts/eval_loop_runner.py`), `ACTION_SPACE`; verify every cited line resolves with `git grep -n <symbol> origin/master -- <path>` and record the file:line list in the task handoff.
- [x] 1.2 Inventory `convergence_check.py` callers and its role relative to the event-loop step (`git grep -n "convergence_check" origin/master -- scripts/ hooks/ skills/`); verify the analysis-flow sentence matches the caller inventory and record the inventory alongside the drafted sentence.

## 2. Main skill contract section

- [x] 2.1 Add `## Rollout chain — the unit of work` to `skills/kunglao-agent/SKILL.md` immediately after the §1.4 turn-binding block, covering the six contract points from the spec; verify with `grep -n "chain-decision/1\|prior_chains\|cold_registry\|one open chain"` that each term appears in that section.
- [x] 2.2 Replace the Phase 2 "Rollout deadline timer" paragraph's standalone framing with a pointer to the new section, and add a one-line pointer from the RL section; verify the full contract text exists only once (`grep -c "chain-decision/1" skills/kunglao-agent/SKILL.md` returns 1).

## 3. Analysis flow

- [x] 3.1 Rewrite Flow step 3 in `skills/analysis/SKILL.md`: the turn is one MDP step; when the step needs a claim-level decision run `convergence_check`; a new chain comes only from the recorded chain decision; add the instruction to read the `chain_decision` record and execute its claim+family; verify `grep -n "chain_decision" skills/analysis/SKILL.md` hits the new step and the pre-rc4 "each tick is one mechanical decision" framing is gone.

## 4. Drift check

- [x] 4.1 Add `tests/test_skill_rollout_contract.py` with a pure checker function `check(text_main, text_analysis)` asserting the code-owned literals (`CHAIN_DECISION_SCHEMA`, `prior_chains`, `cold_registry`, `ACTION_SPACE` members, `chain_decision` consumption in analysis) are present; verify `uv run pytest tests/test_skill_rollout_contract.py -q` passes against the updated skills.
- [x] 4.2 Add the negative case: feed the checker a copy with `prior_chains` removed and assert it fails naming that term; verify the negative test passes (`uv run pytest tests/test_skill_rollout_contract.py -q`).

## 5. Integration checks

- [x] 5.1 Run the docs/skill-related suites together and verify green: `uv run pytest tests/test_skill_rollout_contract.py tests/test_subcommand_zeroarg_ux.py tests/test_project_skill_deploy_1002.py -q`.
- [x] 5.2 Run `uv run python scripts/deploy_manifest.py --write` after the skill edits (the manifest pins per-file sha256, so a content edit IS a delta) and verify with `--verify` (670 entries verified).

## Workflow follow-up

- Add a CHANGELOG bullet at the next release cut (the changelog contract needs the release section; do not create an empty section now).
- Archive the change after review approval and CI is green.
