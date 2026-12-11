# issue-1182-compat-marker-triage — burn down the compat-marker baseline

## Why

The owner ruling forbids backward compatibility and compat layered on
compat. The compat-residue ratchet recorded 132 markers across 42 files
under `scripts/` + `hooks/` (the committed baseline also carried a stale
43rd entry from a module retired in batch 1). The inventory mixed four
different things:

- prose that restated the no-backcompat ruling instead of stating the
  current behavior;
- real compatibility mechanisms (an old environment-facts filename, the
  pre-state-file init marker fallback, a published legacy disposition
  map, a retired tick-report key mapping, and a direct-argv SessionStart
  invocation face) with no current-form successor in use;
- legacy names on current-form code (the migration-source registry,
  pseudo-statuses, the pre-intake candidate support, the envelope
  default rack, a local boundary migration map);
- deliberately planted decoy vocabulary inside the synthetic eval
  targets the analysis agent must reverse, plus the shrink-only adopted
  actor vocabulary — neither is repository compatibility.

## What Changes

- Delete the five compatibility mechanisms and their tests:
  - `init_state.init_complete`: the YAML `[initialized]` comment is no
    longer a completeness source; `.kunglao-init.json` is the only one.
  - `env_manifest.load_manifest`: the pre-rename `env-manifest.yaml`
    facts fallback is deleted; the deployment-ledger collision refusal
    stays loud, and `env-facts.yaml` is the only facts carrier.
  - `rlvr/disposition`: `LEGACY_CLASSES` and `legacy_disposition` are
    deleted (zero production importers; `classify_episode` is the
    current classifier).
  - `mechanism_scheduler`: `LEGACY_REPORT_KEYS` is deleted (zero
    production readers; the scheduler writes current report keys).
  - `hooks/session_start.main`: the positional-argv direct call is
    deleted; the registered entry is the stdin JSON payload.
- Rename current-form identifiers so no legacy name survives where the
  concept is current: `MIGRATION_SOURCES` / `migration_source_path` /
  `source_rows`, `_PSEUDO_STATUSES`, `_pre_intake_candidate_support`,
  `ENVELOPE_DEFAULT_RACK`, `BOUNDARY_MIGRATION_MAP`,
  `DEPLOY_LEDGER_FILENAME`.
- Reword every prose marker to state current behavior; tracker numbers
  and compatibility narration leave the touched comments.
- Record the two sanctioned keeps in the vocabulary and the handoff:
  the eval-generator decoy identifiers (48 markers) and the
  `LEGACY_ACTORS` shrink-only adoption set (7 markers).
- Re-record the baseline: **55 markers across 4 files** (from 132 / 42;
  the ratchet only shrank).

## Capabilities

### New Capabilities

- `compat-marker-triage`: every remaining compatibility marker is either
  deleted, reworded to current behavior, or one of the two named
  sanctioned classes; the residue ratchet is the only growth control and
  its baseline only shrinks.

### Modified Capabilities

- None. No schema, ledger-row, or shipped-asset contract changes.

## Impact

- Production code: `scripts/init_state.py`, `scripts/env_manifest.py`,
  `scripts/rlvr/disposition.py`, `scripts/mechanism_scheduler.py`,
  `hooks/session_start.py`, plus the renamed identifiers across
  `scripts/consolidate_ledgers.py`, `scripts/rlvr/consolidated_ledger.py`,
  `scripts/dead_letter.py`, `scripts/rlvr/strategy_store.py`,
  `scripts/e2e/llm_faces.py`, `scripts/migrate_facts.py` and the reworded
  comment surface in the remaining marked files.
- Tests: the deleted mechanisms carry their tests; the init-completeness
  and env-manifest fixtures are migrated to the successor behavior; the
  migration-source registry rename is carried through its suites.
- Ratchet: `devkit/compat-baseline.json` is re-recorded smaller;
  `devkit/compat_residue.py` documents the sanctioned classes.
