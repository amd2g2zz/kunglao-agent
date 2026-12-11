# issue-1190-precommit-hygiene-battery — close the CI/local lint gap

## Why

The release-check `lint-hygiene` job runs every repo-owned formal-content
gate, but the resident pre-commit hook runs only the devkit `quality_gates`
battery. The hygiene lints were never part of that battery, so a change
that is green on commit can still go red in CI:

- a tracker reference in a new docstring (`comment_hygiene_lint` R1),
- a new silent `except ...: pass` handler (`silent_except_lint`),
- and the sibling gates: invocation hygiene, manifest-vs-imports, formal
  code markers, ruff, CI YAML selfcheck, release manifest/CLI,
  global-rule subset, structural integrity.

Two consecutive segments paid a full CI cycle and a re-mint for exactly
this class. The local battery must run the same lint surface as CI.

## What Changes

- Add `devkit/hygiene_battery.py`: the single check registry for the ten
  deterministic, offline lint commands the CI `lint-hygiene` job runs.
  Every check runs through the current interpreter with the repo root as
  cwd; a missing script/executable fails closed.
- Register Gate 11 (Hygiene Battery) in `devkit/quality_gates.py`; the
  gate is a thin call into the helper so the runner stays within its
  structure ratchet.
- Add Gate 11 to the resident pre-commit hook's explicit gate list and
  update the installer/docs surfaces that name the gate range.
- Tests: RED fixtures proving a tracker ref in a new docstring and a new
  silent handler fail locally with the same message class CI emits; a
  green-path test over the current tree; a parity test that derives the
  lint step list from `.github/workflows/release-check.yml` and fails if
  a CI lint step has no battery check.

No workflow change: CI remains the authority; the local battery mirrors
it.

## Capabilities

### New Capabilities

- `precommit-hygiene-battery`: the resident pre-commit battery runs every
  repo-owned lint gate the CI `lint-hygiene` job runs, fails closed when a
  check cannot run, and keeps CI/local parity mechanically guarded.

### Modified Capabilities

- None. The hygiene gate messages, baselines, and exit codes are
  unchanged; this change only composes the existing gates into the local
  battery.

## Impact

- Files: `devkit/hygiene_battery.py` (new), `devkit/quality_gates.py`,
  `devkit/githooks/pre-commit`, `devkit/install_git_hooks.py`,
  `devkit/README.md`, `devkit/docs/quality_gates.md`,
  `tests/test_hygiene_battery_1190.py` (new),
  `tests/test_devkit_install_git_hooks.py`.
- Behaviour-change class: local commit-time enforcement only. CI
  behaviour is unchanged; no deployed surface (hooks/, scripts/, tools/)
  is touched.
- Acceptance: the new tests are green; the battery on the current tree is
  ALL-PASS; comment/silent lints clean; structure ratchet clean; deploy
  manifest unchanged; openspec `--strict` passes; ruff clean.
