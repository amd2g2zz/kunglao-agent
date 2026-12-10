# Proposal: skill-crystallization — the loop authors, admits, gates and retires executable skills

## Why

Two gaps keep the learning layer from producing a reusable procedure.

1. `subskill_store` is production-dead. Its producer and injector exist only in
   the eval harness: `scripts/eval_loop_runner.py:1189`
   (`playbook_distill.distill(ws, fam, subskill=True)`) and `:1154-1155`
   (`subskill_store.session_block(fam)`). No production path injects it, so it
   cannot change production behavior. Its entries are model-written prose per
   method family (`experiments/blocked-path-units/subskills/<family>.md`,
   schema `rollout-subskill/1`), and its retention is capacity culling through
   `family_playbook.fit_budget` (lowest-evidence-count first at a 60-line
   budget) — the rejected top-k pattern in another form. Two stores
   (`family_playbook` + `subskill_store`) hold overlapping strategy text.
2. A method family names a strategy; it cannot carry an executable procedure,
   a precondition, a self-check, or a script. The loop re-derives the same
   procedure every chain, so the upper bound of solve rate is set by the prompt,
   not by anything the loop accumulates.

Owner rulings (2026-12-09): do not add actions to the action space; do not write
learned skills into `subskill_store`; the preferred home is the workspace's
`.claude/skills/`; no top-k; the harm to prevent is a skill that is
mis-recalled and actively helps nothing — inert skills are not the problem.

## What Changes

- **Retire `subskill_store`**: remove the eval injection and the
  `playbook_distill` sub-skill target; one representation of learned strategy
  remains.
- **Workspace skill home**: active skills live at
  `<workspace>/.claude/skills/<name>/`; candidates live at
  `<workspace>/.claude/skill-staging/<name>/` and are not loaded or invocable.
- **Staged admission, not ranking**: promotion moves a candidate to the active
  set only when its executable cue passes in the current workspace and it has
  at least two independent verified outcomes. No top-k and no capacity quota;
  demotion is evidence-triggered.
- **Cue-gated invocation**: `SKILL.md` frontmatter carries an executable
  `cue.check`; a `PreToolUse` hook on the `Skill` tool denies an invocation
  whose cue fails or is unevaluable, and refuses (abstains) on ambiguity or a
  conflicting applicable skill. The `Skill` tool's hook payload shape is
  verified by a probe before the design is committed to it.
- **Authoring without a new action**: the existing `skill-create` tool writes
  candidates to staging only; promotion is a review step, and skills touching
  gates, tools, credentials or the harness require owner approval.
- **Evidence-triggered retirement**: a failed or refuted use demotes the skill
  back to staging and writes a tombstone row.
- **Upgrade safety**: sibling skills under `.claude/skills/` survive
  `kunglao upgrade` / deployed prune, pinned by a regression test.
- **Measurement**: an adversarial mis-recall injection test and a held-out A/B
  (current version vs skills enabled) with pass@1 and cost recorded.

## Capabilities

### New Capabilities

- `skill-crystallization`: the lifecycle of a learned, executable skill — home,
  staging, admission, invocation gate, authoring, retirement, upgrade safety,
  and the measurement that justifies it.

### Modified Capabilities

- (none)

## Impact

- `scripts/rlvr/subskill_store.py`, `scripts/rlvr/playbook_distill.py`,
  `scripts/eval_loop_runner.py` — sub-skill production/injection path retired.
- New product module for the workspace skill store (staging, admission,
  promotion, demotion, cue evaluation) with tests.
- New `PreToolUse` hook for the `Skill` tool plus its registration.
- `skills/kunglao-agent/SKILL.md` (authoring/invocation contract), related
  instruction surfaces, and the registration faces (README/manifest/liveness).
- `tests/` — lifecycle, gate, adversarial mis-recall and upgrade-safety tests.
