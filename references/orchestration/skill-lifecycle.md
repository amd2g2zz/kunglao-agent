# Learned-skill lifecycle — authoring, promotion, retirement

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
existing `skill-create` capability, targeting the staging home ONLY — never
straight into the active home. Authoring is tool use inside a chain: the
closed action vocabulary gains no authoring arm (skill authoring is not a
policy action).

## Promotion

Promotion is evidence-gated, never rank:

- the candidate's `SKILL.md` declares an executable `cue` that must pass in
  the workspace;
- at least two independent settled outcomes (distinct workspaces) support
  the candidate;
- a candidate touching gates, tools, credentials or the harness requires
  owner approval before promotion.

## Retirement

Retirement is evidence-triggered: a failed or refuted settled outcome for a
chain that used the skill demotes it back to staging with a tombstone row.
The settle pass wires the retirement check; a rank-based demotion is not a
lawful trigger.
