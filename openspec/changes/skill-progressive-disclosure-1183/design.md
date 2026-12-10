# skill-progressive-disclosure-1183 — design

## Byte budget

- Baseline measured on this tree: `skills/kunglao-agent/SKILL.md` =
  51,817 bytes (the issue's 50,535 was a different tree state; the
  rewrite targets the 40,960-byte cap, not a delta).
- Final: 40,593 bytes (11,224 bytes shed), all other skill entry files
  were already far below the cap (init 10,064; upgrade 9,921; analysis
  8,550; resume 6,057; help 5,047).
- The cap is pinned as an inclusive constant (40,960) in
  `tests/test_skill_size_budget.py`; the test globs every
  `skills/*/SKILL.md`, so a new skill is covered without a test edit.

## Inline vs moved

Kept inline because the live run needed them before any reference read:
subcommand surface and no-args behavior; Phase 0 env/input gates; the
turn contract (`armed -> decide -> execute`, decide rc 0/10-13/14/20/2);
the rollout-chain unit with `chain-decision/1`, `prior_chains`,
`cold_registry`, and the five action-space arms; the settler drain and
settlement obligation; convergence-check decisions and exits; the
dispatch envelope shape, authorization scope, fire-and-continue rule,
chosen slot count, plan-to-execute intent rule, isolation-first, the
over-envelope worker settle/kill procedure, the five hard prohibitions,
the five behaviors, the decision-rights counts, and every critical
ledger path.

Moved out: the RL learning-system protocol detail (select/assign/
execute/terminate/settle/credit/belief, disposition semantics, ledger
ownership), the learned-skill lifecycle detail, the deliverable-use
review protocol and closeout detail, the dispatch runtime narratives
(coordinates-first, slots, plan-to-execute, shelf-miss/distillation,
tool-first, rotation/Ghidra/playbook topology, init-worker path), the
rollout deadline timer mechanics, the worker-monitoring and manual
fallback prose, and the no-formal-workflow fallback.

Duplicates removed rather than moved: the isolation sentence duplicated
between the dispatch contract and Phase 3; the RL ledger rationale
duplicated between the ledger list and "what learns"; the long VM-channel
enumerate that the operational-mechanics reference already carries.

## Routing table contract

The table is a `## Routing table` section with a `When | Read` shape.
`tests/test_skill_routing_1183.py` parses the rows, requires at least ten
rows, requires every Read cell to name a repo-relative target, and checks
every target exists. It also scans the whole body for inline-code repo
paths (no dead "see X") and checks that cited `_index-<domain>.md` names
exist and are listed by `references/_INDEX.md`. The test found one
pre-existing dangling pointer (`scripts/action_params.py`), replaced by
the real `scripts/rlvr/action_params.py`.

## Critical-disclosure faces

- (a) over-envelope worker: `TaskStop` + `hook_activation.py --reconcile`,
  with the `envelope_timeout` row feeding
  `scripts/rlvr/timeout_triage.py`; the full procedure is one hop away in
  `references/orchestration/operational-mechanics.md`.
- (b) arms + rc mapping: inline rc table (0 chain plan, 10 probe,
  11 reanchor, 12 env_repair, 13 wait, 14 bare run_chain, 20 terminal,
  2 refusal).
- (c) sanctioned PQ-claim creation: inline `pq_claims.py mint-pq` /
  `create` commands and the single-writer rule.
- (d) fact-status vocabulary: one-hop pointer to
  `references/schemas/schema.md` (the lint's VALID_STATUS source).
- (e) ledger locations: inline `runs/experience.jsonl`,
  `runs/.chain-decisions/`, `runs/chain-plan/`, `runs/disposition/`,
  plus the claim register and fact index.

Capability gap recorded in the handoff, not papered over in prose: there
is no single settle-worker CLI and no standalone timeout-triage CLI; the
lawful face is the TaskStop + reconcile composition plus the import-only
triage module.

## Pin strategy

Behavior-critical text pins were preserved verbatim or semantically
(`chain_decision`, `chain-decision/1`, `prior_chains`, `cold_registry`,
action-space members, disposition/1 and its seven values, PROVEN-FULL,
the five ladder layers and four state-layer rules, the three-state
charter, the five hard prohibitions and five behaviors, the decision
rights counts, and the CONVERGED row's contradiction/provenance/discovery
checks). No pin was weakened; the only updates are the ones the issue
authorizes (word order/wording around the moved narrative).
