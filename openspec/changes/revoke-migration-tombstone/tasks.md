# tasks — revoke-migration-tombstone

## 1. The window (RED)

- [x] Reproduce revoke -> retire on the real faces: the revoked
      negative and broadcast read as live after the retire.

## 2. The record

- [x] `revocation/1` constant + knowledge-family registration (liveness
      pre-seeds 0).
- [x] `append_locked()` — the family-lock-held append face.
- [x] The append join guard: a missing final newline is repaired under
      the lock.
- [x] `revoke_claim` writes the tombstone first, deduped per
      (workspace, claim); a failed record skips the rewrite.

## 3. The reconciliation (GREEN)

- [x] The knowledge retire consults the tombstones in its target and
      drops matching source rows via the revoke face's own predicate.
- [x] The report carries `dropped`; the CLI prints it; a warn names the
      rel.
- [x] The verify step checks the kept rows only; the source is still
      deleted only after the append verifies; `dropped: 0` leaves the
      retire behavior unchanged.

## 4. Pins

- [x] Revoke -> retire never resurrects the negative / broadcast.
- [x] Credit series and foreign-workspace rows survive.
- [x] Dry-run reports without writing; a re-run is byte-stable;
      post-retire revoke stays family-only.
- [x] The tombstone is one row per claim and registered for liveness.
- [x] No compat window return, no legacy rel literal in production
      sources (the existing repo scan stays green).

## 5. Registration and verification

- [x] `scripts/README.md` module + CLI rows.
- [ ] `deploy_manifest.py --write` + `--verify` LAST, after all code
      stops moving.
- [ ] `openspec validate revoke-migration-tombstone --strict`.
- [ ] Serial suites: the new tombstone suite, the retire suite, the
      settlement/credit and ledger suites, lint trio.
