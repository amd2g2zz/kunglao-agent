# Design — the settle composition

## Two ledgers, one repair

The admission gates read `analysis_state.txt [active_workers]`
(`read_active_workers`); `register_worker` writes it and `remove_worker`
clears it. The reconcile face reads worker status files. The fix does not
merge the ledgers (the stale-cache rationale for the active-count gate
stands); it makes the reconcile/settle face write the SAME segment the
admission gate reads, through one public segment writer
(`worker_budget_gates.write_active_workers`).

## Settle sequence (mechanical)

1. Select rows: explicit worker/claim ids, or every row whose wall since
   `dispatched_at` exceeds its recorded tier's wall cap.
2. Land or reuse the gate's terminal row through
   `worker_budget_gates.emit_envelope_timeout` (same row shape, same
   `.envelope-timeout.json` dedupe mark).
3. Classify through `rlvr.timeout_triage.classify_timeout`: checkpoint
   state comes from the claim register's `checkpoints` list when present;
   artifacts are the worker window's product files. The verdict's
   `memory_landing` is recorded on the settle row (no silent second
   memory write).
4. Emit one `worker_settled` telemetry row (`worker-settle/1` detail).
5. Rewrite `[active_workers]` without the settled rows.

## Death line in the rebuild

`worker_death.is_dead(mtime, now)` is the predicate over
`DEAD_WORKER_MINUTES` (2x STUCK_MINUTES). Reconcile applies it to
in-progress status files, redteam plan slots, and plan-only slots. An
unreadable stat reads as "now" (cannot prove death, keep the slot
visible).

## Timer identity and double-arm avoidance

- Claim-transition dispatch: `claims_store.commit_dispatch` arms rollout
  id = dispatch ledger id (unchanged).
- Every other registered dispatch: the registration site arms
  `worker_rollout_id(worker_id, dispatched_at)`.
- At registration, if the supplied dispatch ledger id already owns a
  timer row, the registration face returns `skipped` — one dispatch, one
  timer.
- Terminal path: `cancel_worker_timers` cancels the worker-derived id AND
  the claim's latest committed dispatch id, so neither arm class leaves
  an orphan wake.
- Budget: the registration face passes the tier envelope's wall cap
  (`envelope_for(tier)["wall_s"] / 60`) as the policy's base estimate;
  the policy clamp (15..480 min) still applies.

## Failure posture

Every timer/settle face is fail-open telemetry: one canonical warn or a
stderr WARN, never a change to the dispatch or stop verdict. The rebuild
and settle write atomically through the existing segment writer.
