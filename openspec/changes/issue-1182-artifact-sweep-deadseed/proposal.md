# issue-1182-artifact-sweep-deadseed — history leaves the tree; the dead-seed table tells the truth

## Why

The owner ruling forbids in-tree process artifacts: audit records,
removal matrices, historical ledgers, migration reports and completed
plans belong to git history, not to the working tree. The tree still
carries a set of documents whose content is a record of past decisions
rather than current behavior: the agent-tooling migration matrix, the
v0.1.3 issue drafts, the distillation wave-2 log, the RL closing/value
experiment plans and their wiring census, three design plans whose
programs completed, a retired verdict-scorer rubric, and a legacy
PROVEN audit CLI that exists to clean up migration-era workspaces.

The gc harness carries the matching residue on the code face: its
`dead_seeds` table names four files that were deleted in the demolition
round and one hook that the same demolition retained. A seed table that
names absent files is not evidence of a demolition; it is stale config.

## What Changes

- Delete the in-tree process artifacts:
  - `docs/agent-tooling-matrix.md` (the migration matrix; the agents'
    frontmatter and the hygiene pins are the executable authority now);
  - `docs/v0.1.3-milestone-issues.md` (generated issue drafts);
  - `docs/distill-wave2-tool-gap.md` (wave log);
  - `docs/architecture/rl-closing-program-plan.md`,
    `docs/architecture/rl-value-experiment-plan.md`,
    `docs/architecture/wiring-census.md` (completed program plans and
    their audit record);
  - `docs/design/1104-terminal-trigger-breaks.md` (postmortem),
    `docs/design/expert-v2-crosswalk.md` (cross-check record),
    `docs/design/kunglao-closeout-plan.md` and
    `docs/design/external-smdp-phase-b.md` (completed closeout plans);
  - `references/contracts/rubrics/llm-verdict-scorer-rubric.md` (the
    retired judgment spec; the deterministic executor superseded it);
  - `tools/auxiliary/audit_legacy_proven.py` plus its two test modules,
    registry rows, manifest entry, baseline entries and teaching
    references.
- Keep, with recorded rationale: the marked design archive (line-anchored
  evidence for the phase contracts), the acceptance records (current
  behavior with executable test anchors), the committed distillation gap
  reports (required pipeline deliverables with dedup value), the
  mechanisms ledger (current lifecycle source of truth), and the ADR
  pair (the decision log and the v0.2 design spec).
- Regenerate the references index and pins, the deploy manifest, and
  the release manifest; teach the verdict-scorer agent against the
  cleaned toolshelf.
- gc dead-seed finish: remove the four entries whose files no longer
  exist and the retained statusline hook from `dead_seeds`; record the
  retention decision in the config's face and the batch handoff; pin
  the config-truthfulness invariant with a test.

## Capabilities

### New Capabilities

- `process-artifact-sweep`: the tree carries living reference only —
  audit records, matrices, completed plans and retired specs live in
  git history, and their deletion leaves every index, pin, manifest and
  teaching surface consistent.
- `dead-seed-finish`: the gc seed table names existing demolition
  targets only, and a retained face carries an explicit sanctioned
  decision instead of a stale seed entry.

### Modified Capabilities

- None. The statusline data plane, the hook battery and the
  quality-gate registry keep their current contracts; the only registry
  changes are removals.

## Impact

- Files: the ten deleted docs; the retired rubric; the legacy audit CLI
  and its two test modules; `tools/_INDEX.yaml`, `tools/_INDEX.md`,
  `tools/_index-auxiliary.md`, `tools/auxiliary/README.md`,
  `tools/README.md`, `agents/verdict-scorer.md`,
  `references/re-library/tools/shelf/kunglao-toolshelf.md`,
  `references/_INDEX.md`, `references/_INDEX.yaml`,
  `release-manifest.yaml`, `deploy-manifest.yaml`,
  `scripts/hygiene_baseline.yaml`, `scripts/formal_code_baseline.yaml`,
  `tests/_tiers.py`, `tests/test_tools_structure_340.py`,
  `devkit/gc/config.yaml`; two test comments reworded; a new guard
  test and a gc config-truthfulness test.
- Acceptance: deleted paths absent; no live reference or index pin
  names them; instruction scan (Gate 8d) green; every `dead_seeds`
  entry exists; affected suites green; quality gates green; deploy
  manifest regenerated and verified; openspec `--strict` passes.
- Behaviour-change class: no runtime behavior change. The deleted docs
  and the audit CLI have no production consumer; the retained hook's
  registrations are untouched.
