# revocation-migration-reconciliation Specification

## Purpose
Revoke-before-migrate reconciliation: a revocation is recorded as a
`revocation/1` tombstone row inside the knowledge family lock before
its rewrite, and the one-time legacy retire consults those tombstones
and drops the matching source rows instead of appending them back —
so a revoke that landed before a migration can no longer resurrect as
live data through the retire, while rows the revoke would not have
dropped migrate unchanged.

## Requirements

### Requirement: A revoked derived row SHALL NOT be migrated back as live

The one-time ledger retire SHALL consult the revocation tombstones
recorded in the knowledge family and drop a source row the recorded
revocation would have dropped, instead of appending it into the family
file.

#### Scenario: revoke before retire never resurrects the negative

- **WHEN** a pre-move `marl-negative.jsonl` holds workspace-owned rows
  for claims `C-gone` and `C-keep`, the revoke face records `C-gone`
  as revoked (the family file holds no matching row), and the retire
  runs
- **THEN** the retired family file holds `C-keep`'s negative as the
  only negative row for those claims
- **AND** the retire report for `marl-negative.jsonl` carries
  `dropped: 1`

#### Scenario: revoke before retire never resurrects the broadcast

- **WHEN** a pre-move `posterior-store.jsonl` holds workspace-owned
  bank rows for `C-gone` and `C-keep`, `C-gone` is recorded as revoked,
  and the retire runs
- **THEN** the family file holds `C-keep`'s bank row as the only bank
  row for those claims
- **AND** the retire report for `posterior-store.jsonl` carries
  `dropped: 1`

### Requirement: The revocation tombstone SHALL be one durable record per claim

The revoke face SHALL append ONE `revocation/1` row per (workspace,
claim) into the knowledge family, inside the same family lock as its
rewrite and before it, and SHALL skip the rewrite when the record
cannot be written.

#### Scenario: a retried revoke reuses the record

- **WHEN** the revoke face runs twice for the same claim
- **THEN** the knowledge family holds exactly one `revocation/1` row
  for that (workspace, claim)

#### Scenario: no record, no rewrite

- **WHEN** the tombstone append fails
- **THEN** the revoke removes no derived row and reports zero removals
- **AND** the derived rows survive for a later retry to reconcile

### Requirement: The drop SHALL be bounded by the revoke face's own predicate

The retire SHALL drop only rows the recording revocation would have
dropped: the derived-knowledge schemas for the marked claim under the
same workspace identity. The workspace credit series and
foreign-workspace rows SHALL be migrated unchanged.

#### Scenario: the credit series is never tombstoned

- **WHEN** a pre-move `posterior-store.jsonl` row carries the marked
  claim and a non-empty `credit_kind`
- **THEN** the retire drops no row from that rel for the claim
- **AND** the credit row reads in the family file after the retire

#### Scenario: a foreign-workspace row is never tombstoned

- **WHEN** a pre-move negative for the marked claim carries another
  workspace's identity
- **THEN** the row is migrated unchanged

### Requirement: The drop SHALL be reported and the retire SHALL stay idempotent

The retire report SHALL carry the dropped count per rel, the CLI SHALL
print it, a dry-run SHALL report it without writing or deleting, and a
re-run over a retired rel SHALL report `absent` and change no byte.

#### Scenario: dry-run reports the drop and mutates nothing

- **WHEN** a tombstoned source rel exists and the retire runs with
  `--dry-run`
- **THEN** the rel reports `dry-run` with `dropped: 1`
- **AND** no file is written, deleted, or created

#### Scenario: the second retire is byte-stable

- **WHEN** a tombstoned retire has completed and the retire runs again
- **THEN** every rel reports `absent`
- **AND** the knowledge family file's bytes are unchanged

### Requirement: A revoke after the retire SHALL behave family-only

A revocation that lands after the retirement SHALL rewrite the family
file exactly as before and SHALL NOT depend on any pre-move rel.

#### Scenario: post-retire revoke removes the migrated row

- **WHEN** the retire has completed and the revoke face runs for a
  claim whose rows now live in the family file
- **THEN** the claim's derived rows are removed from the family file
- **AND** a re-run of the retire reports every rel `absent`
