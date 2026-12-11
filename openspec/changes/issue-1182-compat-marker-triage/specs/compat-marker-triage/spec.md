# compat-marker-triage — delta spec

## ADDED Requirements

### Requirement: No unsanctioned compatibility marker survives

Every compat marker under `scripts/` + `hooks/` SHALL be deleted,
reworded to state current behavior, or one of the two sanctioned
classes recorded in the batch handoff (eval-generator decoy vocabulary,
`kunglao_log.LEGACY_ACTORS`). `devkit/compat_residue.py check` SHALL
pass against a baseline that is strictly smaller than the pre-batch
inventory.

#### Scenario: the ratchet scans the cleaned tree

- **WHEN** `devkit/compat_residue.py check` runs on the cleaned tree
- **THEN** no file is above its recorded count and the baseline carries
  only the sanctioned classes

#### Scenario: a newly introduced legacy branch fails

- **WHEN** a file gains a new compatibility marker after the re-record
- **THEN** the ratchet exits non-zero naming the file and the marker
  vocabulary

### Requirement: Init completeness reads only the state file

`init_state.init_complete` SHALL read `.kunglao-init.json` only. The
YAML `[initialized]` comment SHALL NOT be a completeness source.

#### Scenario: a pre-state-file workspace is incomplete

- **WHEN** a workspace carries the YAML comment and `project_type` in
  `analysis_state.txt` but no `.kunglao-init.json`
- **THEN** `init_complete` returns false and names the missing state
  file

#### Scenario: a current workspace is complete

- **WHEN** `.kunglao-init.json` declares a valid `project_type`
- **THEN** `init_complete` returns true

### Requirement: Environment facts are carried by env-facts.yaml only

`env_manifest.load_manifest` SHALL load `env-facts.yaml` only. A
facts-shaped `env-manifest.yaml` SHALL NOT be consumed as environment
facts; the deployment-ledger collision SHALL stay a loud error with
guidance.

#### Scenario: a pre-rename facts file is ignored

- **WHEN** `env-manifest.yaml` carries a version-carrying facts mapping
  and no `env-facts.yaml` exists
- **THEN** `load_manifest` returns None

#### Scenario: the deployment ledger stays a stop event

- **WHEN** `env-manifest.yaml` carries the deployment-ledger shape
- **THEN** `load_manifest` raises with guidance naming `env-facts.yaml`

### Requirement: One disposition classifier

`rlvr.disposition` SHALL expose the evidence-gated `classify_episode`
only; the legacy session-ladder mapping (`legacy_disposition`,
`LEGACY_CLASSES`) SHALL NOT exist.

#### Scenario: the legacy map is gone

- **WHEN** a caller imports `rlvr.disposition`
- **THEN** no `legacy_disposition` attribute is present and
  `classify_episode` remains the classifier

### Requirement: SessionStart consumes the payload only

`hooks/session_start.main` SHALL start a session only from the stdin
JSON payload; a positional workspace argument SHALL NOT start one.

#### Scenario: argv is ignored

- **WHEN** `main` runs with a workspace in argv and an empty stdin
- **THEN** no session starts and the exit code is zero

### Requirement: Report keys and migration names are current-form

`mechanism_scheduler` SHALL NOT publish a retired tick-report key
mapping. The migration machinery SHALL use current-form names
(`MIGRATION_SOURCES`, `migration_source_path`, `source_rows`) with no
alias or re-export.

#### Scenario: the migration registry is addressed by its current name

- **WHEN** the retire CLI builds its source list
- **THEN** it uses `MIGRATION_SOURCES` and the core resolver is
  `migration_source_path`
