# issue-1169-skill-lifecycle-wiring — wire the learned-skill lifecycle end to end

## Why

The learned-skill lifecycle is documented and the cue gate is wired, but
production cannot evolve a skill. Measured on dev `2a0b424b`:

- `skill_store.record_outcome` (the `skill-outcome/1` usage row) has no
  production caller — `SCHEMA_OUTCOME` appeared only in its own module;
- `skill_store.promote` has no caller;
- `settle_round_credit` calls `demote_failed_uses`, but the sweep finds
  uses through `list_outcomes`, so with no usage rows retirement is a
  permanent no-op;
- the worker brief neither tells the worker to consult active workspace
  skills nor to author a missing procedure into staging.

Net effect: reward/credit history cannot optimize the next chain's skill
— nothing records use, nothing promotes, demotion cannot fire.

## What Changes

- **Sanctioned usage writer**: `hooks/skill_cue_gate.py` records one
  `skill-outcome/1` row per admitted in-scope workspace-skill invocation
  through `rlvr.skill_usage.record_use`, which appends via
  `skill_store.record_outcome`. The claim is resolved from the
  workspace's live chain context, in order: open rollout chain, live
  pending chain decision, unsettled dispatch-launch stash. The row
  carries skill, claim, workspace, and dispatch/session linkage when
  known. Recording is fail-open and never changes the gate verdict.
- **Skill-create capability**: new `scripts/skill_create.py` validates a
  candidate SKILL.md (frontmatter, matching name, description, executable
  cue) and stages it under
  `<workspace>/.claude/skill-staging/<name>/` only, through
  `skill_store.create_candidate`. The active tree is never written by an
  author.
- **Promotion executor**: the settle pass calls
  `skill_store.promote_staged` next to the retirement sweep. A staged
  candidate is admitted when its cue passes and at least two independent
  settled chains in the SAME workspace support it; distinct claims are
  the independence unit. A candidate declaring a privileged surface
  (gate, tool, credential, harness) is held until an `owner_approval`
  reference rides its frontmatter. No rank, no top-k, no capacity.
- **Demotion with real rows**: a failed or refuted settled use demotes the
  used active skill with a tombstone row; the demotion also appends a
  `skill-demotion/1` barrier to the skill's outcome log so prior evidence
  stops counting and re-admission needs fresh settled chains.
- **Worker instruction**: the worker brief teaches when to consult an
  active workspace skill (procedure-shaped step with a matching skill;
  the cue gate is the mechanical backstop) and how to author through
  `skill_create.py` into staging. The addition is net-zero against the
  WS1 context-budget ratchet by compressing equivalent brief text.
- **Criterion revision**: the issue's “distinct workspaces” promotion line
  conflicts with its own Scope line and the owner ruling that learning
  reads stay within the task. Promotion is therefore workspace-scoped
  (recorded under Decisions below).

## Impact

- Affected surfaces: `scripts/rlvr/skill_store.py` (criterion, sensitive
  hold, executor, barrier), new `scripts/rlvr/skill_usage.py` (sanctioned
  writer), new `scripts/skill_create.py`, `hooks/skill_cue_gate.py`,
  `scripts/settle_round_credit.py`, `agents/kunglao-worker.md`,
  `skills/kunglao-agent/SKILL.md`, `skills/analysis/SKILL.md`,
  `references/orchestration/skill-lifecycle.md`, script/reference
  registries and the deploy manifest.
- Tests: four new suites plus the updated store/retirement suites pin
  every acceptance line; the existing skill pin universe and settle-path
  suites stay green.
- No new policy action arm is added: authoring is tool use inside a
  chain, and the closed action vocabulary is untouched.
