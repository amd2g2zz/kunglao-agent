# issue-1179-absent-things — delta spec

## ADDED Requirements

### Requirement: New public scripts/hooks symbols SHALL have a production caller chain

A public top-level function or class added under `scripts/` or `hooks/`
relative to the diff base SHALL have a caller chain reaching a declared
production entrypoint. Callers under `tests/`, `scripts/e2e/`,
`experiments/` and `scripts/mock_round_harness.py` SHALL NOT satisfy the
requirement. A runtime-dispatched symbol MAY ride
`devkit/wiring-allowlist.json` only with a non-empty rationale and an
issue reference.

#### Scenario: The mock harness is the only caller

- **WHEN** a new public function in `scripts/` is called only from
  `scripts/mock_round_harness.py`
- **THEN** the wiring gate fails and names the symbol

#### Scenario: A production chain reaches an entrypoint

- **WHEN** a new public function is called by a helper that is called by
  `main()` in `scripts/event_loop.py`
- **THEN** the wiring gate passes

#### Scenario: An allowlist entry is unauditable

- **WHEN** an allowlist entry omits its rationale or issue reference
- **THEN** the wiring gate fails instead of granting the exemption

#### Scenario: The diff base cannot be resolved

- **WHEN** no staged diff exists, `$KUNGLAO_DIFF_BASE` is unset, and
  `origin/dev` does not resolve
- **THEN** the gate emits a recorded warning that the check did not run
  and does not fail silently

### Requirement: Backward-compat residue SHALL be shrink-only

The compat-residue ratchet SHALL count a fixed, documented vocabulary of
backward-compat markers per file under `scripts/` + `hooks/` and SHALL
fail any file above its recorded baseline count. A file absent from the
baseline SHALL be evaluated against zero. Shrinking SHALL pass and ask
for a deliberate re-record. A changed pattern vocabulary SHALL fail with
the re-record command.

#### Scenario: A legacy branch is added to an existing file

- **WHEN** a file recorded at zero markers gains a backward-compatibility
  fallback line
- **THEN** the compat ratchet fails and reports the file is above baseline

#### Scenario: A new file carries a marker

- **WHEN** a file with no baseline entry contains a compat marker
- **THEN** the ratchet fails because new files start at zero

#### Scenario: Residue is removed

- **WHEN** a file's marker count falls below its recorded value
- **THEN** the ratchet passes and notes that the baseline should be
  re-recorded

### Requirement: Accepted segment handoffs SHALL disclose decisions beyond the spec

A segment handoff SHALL carry a `## Decisions beyond the spec` section.
Each discretionary policy choice (ordering, threshold, priority, policy
constant) SHALL name its sanction — owner ruling, owner decision, issue
reference, issue clause, or spec clause — or the section SHALL read
`none — <reason>`. `devkit/chain_acceptance.py check` SHALL refuse an
accepted segment without a valid section. Segments accepted before the
disclosure effective timestamp SHALL NOT be re-checked.

#### Scenario: The handoff has no disclosure section

- **WHEN** an accepted segment handoff lacks `## Decisions beyond the
  spec`
- **THEN** chain acceptance REFUSEs and names the segment

#### Scenario: A policy choice has no sanction

- **WHEN** the disclosure section contains a FIFO ordering entry with no
  owner ruling, issue reference, issue clause, or spec clause
- **THEN** acceptance REFUSEs the handoff

#### Scenario: No discretionary choices

- **WHEN** the section begins with `none — <reason>`
- **THEN** acceptance passes

#### Scenario: An older accepted chain is re-read

- **WHEN** an accepted segment predates the disclosure effective
  timestamp
- **THEN** the reader does not require a disclosure section for it
