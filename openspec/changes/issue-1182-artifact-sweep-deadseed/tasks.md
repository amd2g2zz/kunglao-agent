# issue-1182-artifact-sweep-deadseed — tasks

## 1. Inventory and decisions

- [x] 1.1 Sample every candidate by name and first paragraph across
  `docs/`, `references/`, `tools/`, `devkit/`; classify each as process
  artifact or living reference; check inbound references for each.
- [x] 1.2 Record the disposition table and the sanctioned keeps
  (design archive, acceptance records, gap reports, ADR pair, config
  registries) in the design and the handoff.

## 2. RED

- [x] 2.1 Write the removal guard: deleted paths absent, no live-surface
  reference, no registry/manifest/index pin, retained hook registered
  and not seeded.
- [x] 2.2 Write the gc config-truthfulness test: every shipped
  `dead_seeds` entry resolves to a file; the shipped scan reports zero
  seeds.
- [x] 2.3 Run both against the current tree and observe the expected
  failures.

## 3. GREEN — artifact sweep

- [x] 3.1 Delete the ten process-artifact docs.
- [x] 3.2 Delete the retired verdict-scorer rubric; regenerate the
  references index and pins.
- [x] 3.3 Delete the legacy PROVEN audit CLI and its two test modules;
  update the tool registry, human indexes, README structure note,
  release manifest, hygiene/formal baselines, tier registry, tools
  structure test and the verdict-scorer teaching list; edit the
  toolshelf card.
- [x] 3.4 Reword the two test comments that named the deleted matrix.
- [x] 3.5 Regenerate the deploy manifest last; verify.

## 4. GREEN — dead-seed finish

- [x] 4.1 Remove the four absent-file seeds and the retained hook from
  `devkit/gc/config.yaml`; record the retention rationale in the seed
  comment.
- [x] 4.2 Run the gc harness, liveness, mechanisms and battery suites;
  keep Gates 8/9 green.

## 5. Verification

- [x] 5.1 Affected suites green (guard, gc harness, tools structure,
  discovery/declaration, index/reference/recall, instruction scan).
- [x] 5.2 `uv run python devkit/quality_gates.py 1 3 4 7 8 9 11 --quiet`
  (the required list plus doc sync).
- [x] 5.3 Clean-index wiring gate (staged diff posture).
- [x] 5.4 Comment/silent/formal lints and `ruff`.
- [x] 5.5 `deploy_manifest.py --write` then `--verify`;
  `re_pin_references.py`; `openspec validate --strict`;
  `git diff --cached --check`.

## 6. Governance

- [x] 6.1 Handoff with the Decisions-beyond-the-spec section (retained
  hook, sanctioned keeps).
- [x] 6.2 Stage only; no commit, no mint, no push.
