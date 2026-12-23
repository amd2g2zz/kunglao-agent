# issue-1182-compat-marker-triage — tasks

## 1. Inventory

- [x] 1.1 Run the residue counter on the tree; enumerate every file and
  marker with line spans (`132` matches / `42` files).
- [x] 1.2 Reconcile the committed baseline (a stale batch-1 entry with no
  matches any more).

## 2. RED

- [x] 2.1 `test_yaml_marker_alone_no_longer_completes`: a workspace with
  only the YAML marker is incomplete (fails against the fallback).
- [x] 2.2 `test_pre_rename_facts_name_is_not_a_facts_source`: a
  facts-shaped `env-manifest.yaml` is not loaded (fails against the
  fallback).
- [x] 2.3 `test_main_ignores_argv_workspace`: argv no longer starts a
  session (fails against the argv face).

## 3. GREEN — delete compatibility mechanisms

- [x] 3.1 Delete the init-completeness YAML fallback; migrate the
  completeness fixtures to the state file.
- [x] 3.2 Delete the `env-manifest.yaml` facts fallback; keep the
  deployment-ledger collision refusal loud.
- [x] 3.3 Delete `LEGACY_CLASSES` / `legacy_disposition` and their pins.
- [x] 3.4 Delete `LEGACY_REPORT_KEYS` and its pin.
- [x] 3.5 Delete the SessionStart argv fallback and pin payload-only
  behavior.

## 4. GREEN — current-form names and prose

- [x] 4.1 Rename the migration-source registry/resolver and the local
  legacy names (`MIGRATION_SOURCES`, `migration_source_path`,
  `source_rows`, `_PSEUDO_STATUSES`, `_pre_intake_candidate_support`,
  `ENVELOPE_DEFAULT_RACK`, `BOUNDARY_MIGRATION_MAP`,
  `DEPLOY_LEDGER_FILENAME`); carry the tests through.
- [x] 4.2 Reword every remaining prose marker to current behavior
  (no-backcompat narration and tracker numbers leave the touched
  comments).
- [x] 4.3 Record the two sanctioned keeps in the vocabulary comment and
  the handoff.

## 5. Ratchet

- [x] 5.1 Verify `devkit/compat_residue.py check` is green before
  re-record.
- [x] 5.2 Re-record the baseline only because the counts strictly shrank
  (55 markers / 4 files).
- [x] 5.3 Verify the negative fixture
  (`test_new_legacy_branch_fails_the_ratchet`) still fails a newly
  introduced legacy branch.

## 6. Verification

- [x] 6.1 Targeted suites green (every touched test file, `-n 1`).
- [x] 6.2 `uv run python devkit/quality_gates.py 1 3 4 8 9 11 --quiet`
  → ALL-PASS.
- [x] 6.3 Clean-index wiring gate (`--staged` / `--base origin/dev`):
  1 new public symbol (`migration_source_path`), wired.
- [x] 6.4 Comment/silent lints green; hygiene baseline tightened where
  tracker numbers were removed (8 partial entries).
- [x] 6.5 `uv run python scripts/deploy_manifest.py --write` then
  `--verify` → 681 entries verified.
- [x] 6.6 `openspec validate issue-1182-compat-marker-triage --strict`
  → valid.
- [x] 6.7 `ruff check` the changed Python files → All checks passed;
  `git diff --cached --check` → clean.

## 7. Governance

- [x] 7.1 Handoff with the Decisions-beyond-the-spec section.
- [x] 7.2 No commit, no mint, no push (integrator owns the PR).
