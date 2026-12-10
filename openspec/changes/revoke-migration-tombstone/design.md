# design — revoke-migration-tombstone

## The window (verified on the real faces)

A "revoke" in this codebase is `rlvr.crystallize.revoke_claim(ws,
claim)`: an atomic rewrite of the workspace's knowledge family file
that drops the claim's derived rows — `marl-negative/1` rows by
`claim_ref`, `posterior-store/1` bank rows by `claim` (the
`credit_kind`-marked workspace credit series is out of reach), both
gated on the workspace identity. Its production emitter is the case-
amendment face (`settle_round_credit.reconcile_case_settlements`), and
it can be called directly. The derived stores are caches: the evidence
of record is the step/transition ledgers, so the revoke leaves no
tombstone in the family store — the rewrite is the truth.

The one-time retire (`consolidated_ledger.migrate` via
`consolidate_ledgers.py --retire-legacy`) appends pre-move rels into
the same family file. The revoke faces the family only; the pre-move
rels are never read or rewritten by it (a repo scan pins that no
production source names a legacy rel outside the retire registry).
Sequence:

1. seed `marl-negative.jsonl` / `posterior-store.jsonl` rows for claim
   `C-gone` (workspace-owned);
2. `revoke_claim(ws, "C-gone")` — removes 0 (the rows live only in the
   pre-move rels), records nothing;
3. `--retire-legacy` — appends the rows into the family file;
4. `read()` returns `C-gone`'s rows as live.

Observed on the pre-fix tree: `revoke result {'negatives_removed': 0,
'broadcasts_removed': 0}` and after the retire the family read carries
both `C-gone` and `C-keep`. The window is exactly as the closeout
ruling described: the revoke is not reflected against the migrated
data.

## Options

**(a) A tombstone row the retire consults and applies.** The revoke
records the (workspace, claim) it revoked in the knowledge family,
under the same lock as the rewrite; the retire drops a source row
matching a recorded revocation. CHOSEN.

**(b) Read-time ordering — revocations supersede migrated rows.**
Rejected: `read()` returns exactly one family file's rows; a
read-time rule would have to fold the experience family's amendment
rows into knowledge reads (read() would stop being single-source, and
the rule would hide a later legitimate re-derivation of the same claim
forever). It also over-reaches: an amendment is a case-pair flip, not
a revocation of every derived row of the claim.

**(c) Refuse the retire while an unreconciled revocation exists.**
Rejected: the revoke records nothing today, so "unreconciled" is not
detectable without adding a record anyway — and once a record exists,
applying it (a) is strictly better than a fail-closed dead end that
leaves the workspace un-migratable without a hand remedy. (a) also
keeps the retire idempotent and dry-runnable.

## Why the tombstone lives in the knowledge family

The tombstone must be written in the same critical section as the
rewrite (otherwise a retire can interleave between "the rewrite ran"
and "the record exists"), and the retire must read it under the same
lock that governs the rows it drops. Both faces already take
`family_lock(ws, "knowledge")`; one lock, one file, no cross-family
lock ordering. The row is an append under the held lock, so
`consolidated_ledger.append_locked()` is the lock-held append face
(public `append()` would re-acquire the same flock and self-deadlock).

## The drop predicate

The retire drops exactly what the recording revoke would have dropped:
`crystallize.derived_claim(row)` (schema-gated: `marl-negative/1` by
`claim_ref`, `posterior-store/1` bank rows by `claim`, credit series
excluded) plus the row's `workspace_id` equal to the tombstone's. A
row the revoke could not claim — another workspace, the credit series,
an unattributed legacy row, a row whose identity is a legacy basename —
is migrated unchanged. The tombstone is the record of the drop; the
report carries the count and a warn names the rel. A source row is
never dropped silently and never dropped without a record.

## Interleavings

- Revoke completes before the retire acquires the knowledge lock: the
  tombstone is in the target; the retire drops the matching source
  rows.
- The retire is mid-flight: the revoke blocks on the knowledge lock
  (the family lock spans read -> append -> verify -> delete); once the
  retire releases, the rewrite drops the just-migrated rows. Either
  way the row does not stay live.
- Revoke after the retire: the pre-move rels are gone; the tombstone
  is inert and the rewrite is family-only (unchanged behavior).
- Crash between the tombstone append and the rewrite: the tombstone
  exists, so the retire still drops the pre-move copies; the family
  rows a rewrite would have removed stay until a retry — the record is
  what makes the retry reconcilable.

## Limits

- A revoke that landed BEFORE this change shipped left no tombstone;
  the window stays closed only forward from the first tombstone-written
  revoke. The amendment rows are not retro-fitted into tombstones (they
  are a different predicate and would over-drop).
- Rows whose workspace binding is a legacy basename are not claimable
  by the revoke (reported as unavailable) and are therefore not
  dropped by the retire either — kept, never silently dropped.
- The tombstone is not a second store of record: the family rewrite
  remains the truth for live rows; the tombstone only reconciles the
  pre-move copies during the one-time retire.
