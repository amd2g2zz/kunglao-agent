# issue-1190-precommit-hygiene-battery — tasks

## 1. Evidence and delta audit

- [x] 1.1 Read the CI `lint-hygiene` job step list and enumerate every
  repo-owned lint command it runs.
- [x] 1.2 Compare each command against the resident battery
  (`devkit/githooks/pre-commit` gate list, `devkit/quality_gates.py`) and
  record the full absent-locally delta.
- [x] 1.3 Classify each delta entry as wired (deterministic, offline,
  fast) or sanctioned-excluded with a reason; the audit found no
  exclusion for the ten lint commands.

## 2. RED

- [x] 2.1 Write `tests/test_hygiene_battery_1190.py`: a tracker ref in
  a new docstring and a new silent handler each fail through the battery
  with the same message class CI emits; the current tree passes; the
  workflow-derived parity test fails while the battery registry is
  absent.
- [x] 2.2 Run the new tests against the missing helper (collection
  error = RED).

## 3. GREEN — helper and gate

- [x] 3.1 Add `devkit/hygiene_battery.py` with the check registry
  (ten CI lint commands), subprocess runner, per-check attribution, and
  fail-closed behaviour.
- [x] 3.2 Register Gate 11 (Hygiene Battery) in
  `devkit/quality_gates.py` as a thin delegation; update the runner
  docstring.
- [x] 3.3 Add Gate 11 to `devkit/githooks/pre-commit` and update the
  installer message, devkit README, and quality-gate docs.

## 4. GREEN — tests

- [x] 4.1 Update the hook-template pin test for the new gate list.
- [x] 4.2 New battery tests green (RED fixtures, green path, parity,
  fail-closed).

## 5. Verification

- [x] 5.1 Run the new tests and the affected hook/quality-gate tests.
- [x] 5.2 Run the full resident battery `1 3 4 5 6 7 8 9 10 11` on the
  tree — ALL-PASS.
- [x] 5.3 Run `comment_hygiene_lint`, `silent_except_lint`, `ruff`, the
  structure ratchet, `deploy_manifest --verify`, and
  `openspec validate --strict`.
- [x] 5.4 `git diff --cached --check` clean; stage everything; stop
  before commit/mint.
