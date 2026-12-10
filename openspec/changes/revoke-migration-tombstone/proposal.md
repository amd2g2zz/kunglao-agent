# revoke-migration-tombstone — the revocation tombstone reconciles the one-time retire

## Why

A derived-knowledge row can be revoked before the one-time ledger
retire runs. The revoke face is family-only: it rewrites the
consolidated knowledge file, never the pre-move rels (production
readers/writers moved to the family files, and the repo scan pins
that no production face names a legacy rel). A workspace that has not
yet retired its pre-move rels therefore keeps the revoked row on disk
in those rels, and the retire appends it into the family file — the
revoked row comes back as live.

The derived stores are caches (the evidence of record is the
step/transition ledgers), so the family file needs no tombstone to
represent a revocation: the rewrite is the truth. What is missing is a
durable record the RETIRE can reconcile the pre-move copies against.

## What Changes

1. **`revocation/1` tombstone row** — the revoke face records one row
   per (workspace, claim) in the knowledge family, inside the same
   family lock as its rewrite and BEFORE it. The row carries the
   workspace identity and the revoked claim — the same keys the revoke
   predicate uses.
2. **`append_locked()`** — the lock-held append face of
   `consolidated_ledger` (the caller already holds `family_lock`), so
   the tombstone and the rewrite land in one critical section without
   re-taking the lock (a nested flock self-deadlocks).
3. **Retire reconciliation** — the knowledge-family retire consults
   the tombstones in its target and DROPS a source row the recorded
   revocation would have dropped, instead of appending it back as
   live. The drop is counted in the report (`dropped`), named by a
   warn, and represented by the tombstone row — never silent.
4. **Registration** — `revocation/1` joins the knowledge family's
   registered stamps (a dead writer reads 0, never absent).
5. **Append join guard** — an append onto a file whose last line has
   no newline first writes the separator, so the new tombstone row can
   never glue onto and corrupt the store's last line.
6. **Fail-closed record** — a tombstone that cannot be written skips
   the rewrite: rows are never dropped without a durable record; the
   caller's retry face re-attempts while the rows still match.

## Impact

- `scripts/rlvr/consolidated_ledger.py` — constant + registration,
  `append_locked`, the join guard, retire reconciliation + `dropped`.
- `scripts/rlvr/crystallize.py` — `revoke_claim` writes the tombstone
  first under the family lock and skips the rewrite if it fails.
- `scripts/consolidate_ledgers.py` — the per-rel report prints the
  drop.
- `scripts/README.md` — the two module rows.
- Tests: a new revocation-tombstone suite; existing suites that pin
  knowledge-family row sets become schema-aware.
