# issue-1169-skill-lifecycle-wiring — tasks

## 1. RED

- [x] 1.1 Write `tests/test_skill_usage_1169.py`: one row per admitted
  invocation, dispatch/session linkage, denial records nothing, out-of-
  scope names record nothing, no/ambiguous context records nothing, and no
  production path records outside the sanctioned writer.
- [x] 1.2 Write `tests/test_skill_create_1169.py`: valid staging, refusal
  before any write (missing cue, name mismatch, missing description,
  active collision), catalog registration.
- [x] 1.3 Write `tests/test_skill_promotion_1169.py`: same-workspace
  two-chain promotion, one-chain refusal, same-claim dedup, cross-
  workspace refusal, settle-pass executor, sensitive hold and release,
  demotion with tombstone, evidence reset after demotion, no rank/top-k.
- [x] 1.4 Write `tests/test_skill_lifecycle_docs_1169.py`: worker brief
  teaches use and authoring, the cue gate is named as the backstop, the
  WS1 ratchet stays green, and the contract text states workspace scope.

## 2. GREEN — usage recording

- [x] 2.1 Add `scripts/rlvr/skill_usage.py` with `resolve_use_context`
  (open chain, live pending decision, dispatch-launch stash) and
  `record_use` (append through `skill_store.record_outcome`).
- [x] 2.2 Add optional `dispatch_id`/`session_id` linkage to
  `skill_store.record_outcome`; keep legacy rows byte-identical when the
  fields are absent.
- [x] 2.3 Call the writer at the cue gate's ALLOW tail; keep every deny
  path and the product-package exemption unchanged; fail open with one
  canonical warn.

## 3. GREEN — authoring and promotion

- [x] 3.1 Add `scripts/skill_create.py`: validate frontmatter, matching
  name, description and executable cue; stage through
  `skill_store.create_candidate`; never write the active tree.
- [x] 3.2 Add `skill_store.validate_skill_md` and
  `skill_store.candidate_sensitivity`.
- [x] 3.3 Revise `verified_outcomes` to workspace scope, claim dedup and
  settled-positive credit; revise `promote` to the same-workspace floor
  and the sensitive hold.
- [x] 3.4 Add `skill_store.promote_staged` and call it from
  `settle_round_credit.run` after the retirement sweep.

## 4. GREEN — retirement and instruction

- [x] 4.1 Add the `skill-demotion/1` barrier to `demote`; read evidence
  only after the last barrier; keep the tombstone row and workspace
  scope.
- [x] 4.2 Teach the worker brief: consult an active workspace skill for a
  procedure-shaped step (cue gate backstop) and author via
  `skill_create.py` into staging only; pay the bytes by compressing the
  description and two narrative paragraphs.
- [x] 4.3 Update `skills/kunglao-agent/SKILL.md`,
  `skills/analysis/SKILL.md` and
  `references/orchestration/skill-lifecycle.md` to the workspace-scoped
  criterion, the usage writer, the skill-create face, the sensitive hold
  and the barrier.

## 5. Verification

- [x] 5.1 New suites GREEN; updated store/retirement suites GREEN.
- [x] 5.2 Skill pin universe and settle-path suites GREEN.
- [x] 5.3 `devkit/quality_gates.py 1 3 4 8 9 --quiet` ALL-PASS;
  diagnostics/agents/registry suites GREEN.
- [x] 5.4 `devkit/wiring_gate.py check --base origin/dev` and `--staged`:
  every new public symbol reaches a production entrypoint.
- [x] 5.5 comment/silent-except/formal lints clean; `ruff check` clean on
  changed files.
- [x] 5.6 Context budget 54,865 <= 55,102; skill size 40,717 <= 40,960.
- [x] 5.7 `scripts/re_pin_references.py`, `tools/ext-scan.py`, then
  `deploy_manifest.py --write` LAST and `--verify`.
- [x] 5.8 `openspec validate issue-1169-skill-lifecycle-wiring --strict`.
- [x] 5.9 `git diff --cached --check` clean; everything staged.
