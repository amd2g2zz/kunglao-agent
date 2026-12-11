# Learned-skill lifecycle — authoring, usage, promotion, retirement

Load this when a chain needs a new procedure skill, when deciding whether a
candidate may be promoted, or when a settled outcome should retire a skill.
The main skill carries the terse lifecycle contract; this file carries the
operational detail.

## Store homes

The store is `scripts/rlvr/skill_store.py`. Two homes only:

- `<WORKSPACE>/.claude/skill-staging/` — candidate skills; invisible to the
  loader.
- `<WORKSPACE>/.claude/skills/` — promoted, loader-visible skills.

## Authoring

A chain that needs a new procedure skill authors it INSIDE the chain via the
existing `skill-create` capability — `scripts/skill_create.py <workspace>
<name> --from <SKILL.md>` — targeting the staging home ONLY; the active tree
is never written by an author. The CLI validates the frontmatter (name
matching the requested token, non-empty description) and the executable
`cue` before creating anything, then stages the candidate through
`rlvr.skill_store.create_candidate`. Authoring is tool use inside a chain:
the closed action vocabulary gains no authoring arm.

## Usage recording

`hooks/skill_cue_gate.py` is the sanctioned usage writer's caller. After it
admits an in-scope workspace skill it calls
`rlvr.skill_store.record_use`, which appends one `skill-outcome/1` row
(skill, claim, workspace, dispatch/session linkage where known). The claim
comes from the workspace's live chain context: the open chain first, then
the live pending chain decision, then the unsettled dispatch-launch stash;
an absent or ambiguous context yields no usage row. Recording is fail-open: a
fault is one canonical WARN and never changes the gate's verdict.

## Promotion

Promotion is evidence-gated, never rank:

- the candidate's `SKILL.md` declares an executable `cue` that must pass in
  the workspace;
- at least two independent settled chains support the candidate — distinct
  claims whose use was recorded in THIS workspace and whose settled
  round-credit row carries positive credit. Learning reads stay within the
  task: outcomes recorded in another workspace are not admission evidence;
- a candidate touching gates, tools, credentials or the harness is held
  for owner approval: it declares `sensitive` (boolean or category list) in
  its frontmatter and is admitted only when an `owner_approval` reference
  rides the same frontmatter.

The settle pass runs the executor (`skill_store.promote_staged`) next to
the retirement sweep. There is no rank, no top-k and no capacity.

## Retirement

Retirement is evidence-triggered: a failed or refuted settled outcome for a
chain that used the skill demotes it back to staging with a tombstone row.
The demotion also appends a `skill-demotion/1` barrier row to the skill's
own outcome log, so its pre-demotion uses stop counting — re-admission
needs two fresh settled chains. The settle pass wires the retirement check
(`skill_store.demote_failed_uses`); a rank-based demotion is not a lawful
trigger.
