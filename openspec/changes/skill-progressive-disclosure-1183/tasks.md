# skill-progressive-disclosure-1183 — tasks

## 1. RED

- [x] 1.1 Write `tests/test_skill_size_budget.py`: every
  `skills/*/SKILL.md` <= 40,960 bytes, with a shipped-surface sanity check.
- [x] 1.2 Write `tests/test_skill_routing_1183.py`: the `## Routing table`
  has >= 10 rows whose Read targets are repo-relative and resolve; no
  inline-code repo path in the body dangles; cited `_index-<domain>.md`
  names resolve and are listed by `references/_INDEX.md`.
- [x] 1.3 Capture the RED run: size cap fails on 51,817 bytes; routing table
  absent; body cites `scripts/action_params.py` (does not exist).

## 2. GREEN — restructure

- [x] 2.1 Rewrite `skills/kunglao-agent/SKILL.md`: keep the inline
  contract set, add the `## Routing table`, condense the dispatch
  contract, move the RL/lifecycle/delivery/timer/monitoring narratives.
- [x] 2.2 Add `references/orchestration/rl-learning-system.md`.
- [x] 2.3 Add `references/orchestration/skill-lifecycle.md`.
- [x] 2.4 Add `references/orchestration/delivery-closeout.md`.
- [x] 2.5 Extend `references/orchestration/dispatch-protocol.md` with the
  moved dispatch-runtime detail.
- [x] 2.6 Extend `references/orchestration/operational-mechanics.md` with
  the rollout deadline timer, the over-envelope settle/kill procedure, and
  the manual fallback.
- [x] 2.7 Extend `references/contracts/convergence-loop.md` with the
  no-formal-workflow fallback.
- [x] 2.8 Register the new references in `references/_INDEX.md`; re-pin
  `references/_INDEX.yaml`; verify the generated index is unchanged.

## 3. Critical disclosure

- [x] 3.1 (a) over-envelope worker: inline TaskStop + `--reconcile` path,
  one-hop mechanics reference, `envelope_timeout` triage face named.
- [x] 3.2 (b) actions + rc: inline decide rc table (0/2/10-13/14/20).
- [x] 3.3 (c) PQ claims: inline sanctioned mint/create commands and the
  single-writer rule.
- [x] 3.4 (d) fact-status vocabulary: one-hop pointer to
  `references/schemas/schema.md`.
- [x] 3.5 (e) ledgers: inline experience / chain-decision / chain-plan /
  disposition paths.
- [x] 3.6 Record the cold-reader walkthrough and the capability gaps in
  the handoff.

## 4. Verification

- [x] 4.1 New size and routing tests GREEN.
- [x] 4.2 Doc suites GREEN: entry_registration_416,
  skill_lifecycle_docs_1138, project_skill_deploy_1002, contract_docs,
  skill_subcommand_ux, skill_rollout_contract, plus the pinning suites
  (skill_contract, skill_md_contract_537, global_rule_subset,
  state_layer_diagnosis_213, script_discipline, no_cti_agents,
  progress_txt_530, authorization_scope, v0_retirement_861,
  issue238_role_contracts, toolchain_ownership_202, doc_sync,
  replay_gate, index_docs_contract).
- [ ] 4.3 `devkit/quality_gates.py 3 --quiet` ALL-PASS.
- [ ] 4.4 `deploy_manifest.py --write` LAST, then `--verify`.
- [ ] 4.5 `openspec validate skill-progressive-disclosure-1183 --strict`.
- [ ] 4.6 `ruff check` on the new tests; `git diff --cached --check` clean.
