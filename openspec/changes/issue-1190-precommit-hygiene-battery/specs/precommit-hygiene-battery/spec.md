# precommit-hygiene-battery — delta spec

## ADDED Requirements

### Requirement: The resident battery runs every CI lint-hygiene gate

The pre-commit battery SHALL run every repo-owned lint command the
release-check `lint-hygiene` job runs: the CI YAML selfcheck, the
release manifest/CLI check, the global-rule subset check, the
formal-content hygiene lint, the manifest-vs-imports gate, the
invocation hygiene lint, the silent-except ratchet, ruff over
`scripts/ hooks/ tools/`, the formal-code marker ratchet, and the
structural integrity check. Each check SHALL run through the current
interpreter from the repository root.

#### Scenario: a tracker reference in a new docstring blocks locally

- **WHEN** a staged change adds a docstring containing a tracker
  reference and the battery runs
- **THEN** the battery fails and surfaces the `comment-hygiene`
  violation (`unbaselined: <file>: ...`) that CI emits

#### Scenario: a new silent handler blocks locally

- **WHEN** a staged change adds an `except ...: pass` handler and the
  battery runs
- **THEN** the battery fails and surfaces the `silent-except` violation
  (`unbaselined: <file>: silent handlers: ...`) that CI emits

#### Scenario: the clean tree passes

- **WHEN** the battery runs on the current tree
- **THEN** every registered check exits zero and the battery reports
  ALL-PASS

### Requirement: CI/local parity is mechanically guarded

The test suite SHALL derive the lint commands from the `lint-hygiene`
job in `.github/workflows/release-check.yml` and SHALL fail when a
derived command has no battery check, unless the command is listed with
a sanctioned exclusion reason. Setup steps (checkout, interpreter
provisioning, dependency sync) are not lint commands.

#### Scenario: a CI lint step without a battery entry fails the guard

- **WHEN** the workflow adds a `uv run python scripts/<new>_lint.py`
  step to `lint-hygiene` and the battery registry is not updated
- **THEN** the parity test fails naming the uncovered command

### Requirement: An unrunnable check fails closed

A battery check whose script is missing, whose interpreter module is
unavailable, or which crashes SHALL fail the battery with the check
name. The battery SHALL NOT skip a check.

#### Scenario: a missing lint script fails the gate

- **WHEN** a registered check's script path does not exist
- **THEN** the battery reports the check as failed and exits nonzero
