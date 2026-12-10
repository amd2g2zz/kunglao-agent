# Design

## D1 — Home: `.claude/skills/` active, `.claude/skill-staging/` candidate

`<ws>/.claude/skills/<name>/` is Claude Code's native skill surface: a
`SKILL.md`, optional scripts and assets. A candidate placed there would be
described and invocable immediately, so candidates live one level aside in
`<ws>/.claude/skill-staging/<name>/`, which the loader does not read.

Upgrade safety: only `.claude/skills/kunglao-agent` is deploy-manifest-covered
(`scripts/deploy_manifest.py`, `SKILL_PACKAGE_DEST`), and
`deployed_refresh._scan_orphans` scans the parents of manifest destinations.
A sibling `.claude/skills/<name>/` is outside that scope and survives upgrade;
this must be pinned by a regression test because a future manifest destination
directly under `.claude/skills/` would widen the scan.

## D2 — Admission: evidence, never rank

Promotion requires (a) the skill's executable cue passes in the current
workspace and (b) at least two independent verified outcomes (independent
workspaces, deduplicated by workspace). There is no top-k, no line budget and
no capacity eviction. The active set is "what passed evidence".

## D3 — Mis-recall defence: a mechanical invocation gate

`SKILL.md` frontmatter carries `cue: {check: <command>, timeout: <seconds>}`,
plus `scope`, `provenance` (rollout ids) and `admission` metadata. A
`PreToolUse` hook matched on the `Skill` tool resolves the invoked skill, runs
its cue, and denies when the cue fails or cannot be evaluated. On ambiguity (a
cue that cannot decide) or a conflicting applicable skill the hook refuses
rather than guessing. The gate is mechanical, not semantic.

Open risk: the `Skill` tool's PreToolUse payload shape is not documented here.
A probe records the actual payload in the task-1 handoff. If the payload cannot
identify the skill reliably, the fallback is a single registered entry-point
skill that performs the cue check before dispatching to the requested skill.

## D4 — Authoring: the existing tool, staging only

Inside a chain the worker calls the existing `skill-create` tool. It writes to
`.claude/skill-staging/`, never directly to `skills/`. No policy action is
added. Promotion is a review step: data-only/skill-procedure promotions may be
automatic on evidence; anything that touches gates, tools, credentials or the
harness requires owner approval (RSI trust boundary).

## D5 — Retirement: evidence-triggered

A skill whose use is followed by a failure or a refutation is demoted back to
staging and a tombstone row records the evidence. Retirement never runs by rank
or line budget. Staging may accumulate indefinitely; only the active set is
constrained, and it is constrained by evidence.

## D6 — One representation

The `subskill_store` injection (`eval_loop_runner.py:1154-1155`) and its
producer (`:1189`) are removed, together with the store's schema, capacity
eviction and tests. `family_playbook` is decided explicitly: either it remains
the strategy-fact layer or it is folded into skills — but the two must not both
inject overlapping text.

## D7 — Measurement is part of the change

Two checks decide whether this layer earns its place:

1. **Adversarial mis-recall injection**: a description-compatible skill whose
   cue fails must be denied; an admitted skill that is used and refuted must be
   demoted and leave the active set.
2. **Held-out A/B**: the same sample with skills enabled and disabled; record
   pass@1 and cost, not impressions. A gain within noise is a negative result
   and the layer does not ship enabled by default.
