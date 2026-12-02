# Proposal: issue-1104-terminal-trigger-bus — the terminal settlement trigger bus fires deterministically

## Why

Issue #1104 (P0, owner ruling 2026-11-28): terminal settlement was wired but
never reached in the real topology — 80 terminal claims across 24 workspaces,
ONE workspace ever emitted a task settlement row (8 rows, all NEUTRAL),
SETTLED_GREEN count 0 in the entire history. The training-free RL route gets
no reward data: #1103, the priors and the experience library all starve.

Diagnostic findings (`.claude/PRPs/relay/evidence/1104-terminal-trigger/
findings.md`) located three deterministic-trigger breaks:

1. **Store face** — `claims_store.apply` (the single semantic mutator) mints
   terminal transitions (settle_proven/settle_refuted via the blind settler;
   claims born terminal) WITHOUT emitting the `claim_settled` event. The only
   event producer was the write_guard Edit/Write ALLOW path — a transition
   that never rode an Edit/Write tool call starves the event bus.
2. **Sweep face** — `notes_rollup`'s trigger gate was the event bus (H1,
   `events_seen`): an empty bus skips the sweep forever, even when terminal
   claims pend their rollup. The sweep's own docstring promises
   reconciliation semantics that its trigger physically cannot deliver.
3. **Stop face** — `hooks/round_closure._worker_outcome` looked for
   `worker-status-<claim>.md` but the dispatch face names the file by WORKER
   id (`worker-status-w1.md`, claim bound by the `- claim: C-004` line) —
   every lookup missed and outcomes fail-opened to `completed`. And the
   orphan launch-stash sweep ran only in convergence_check's CONVERGED
   branch — a session that died mid-run (the measured shape: worker torn
   down with the session) never swept, the stash pended forever.

## What Changes

- `scripts/claims_store.py` (`apply`) — on every APPLIED transition whose
  edge lands in `status_defs.TERMINAL`, emit the settlement event through
  `register_proven_gate.emit_settlements` (actor `claims_store:<event>`).
  Fail-open: the event never moves the applied transition. The settlement
  WALL is untouched (settle_proven still refuses without a PASSED
  verification record; a refused mint emits nothing).
- `scripts/register_proven_gate.py` (`emit_settlements`) — additive
  `actor` parameter, default `hook:write_guard` (the write_guard path's row
  shape is byte-identical).
- `scripts/mechanism_scheduler.py` — new gate `terminal_pending`:
  `rollup.pending_terminal_claims(ws)` non-empty. Zero subprocess when
  nothing pends (the H1 wall tax stays dead).
- `hooks/round_closure.py` (orchestrator supplement, 2026-11-28) — the
  scalar settlement pass (`settle_round_credit.run`, dispatches assembled
  from the terminal claim set) rides the deterministic stop face in its
  own fail-open cage: the q-cell settlement bank
  (`q-cell-obs` source=settlement) + the cross-task posterior store row
  land at the stop boundary instead of only the LLM-discretionary tick
  (the measured production shape banked ZERO settlement-source rows).
  The `credit_settle` mechanism row stays (tick host, gate always;
  idempotent behind scalar's settlement-presence guard). `compute_priors`
  (cross-workspace aggregate CLI, genuinely caller-less) is NOT wired
  here — no single-workspace host exists for it; left for the
  orchestrator to slice.
- `scripts/mechanisms.yaml` (`notes_rollup`) — trigger gate `events_seen`
  -> `terminal_pending`; H1 amendment recorded in the entry description
  (the pending set subsumes the event face for the sweep: a settled claim
  pends until swept).
- `hooks/round_closure.py` — `_worker_outcome` adds every status file that
  BINDS the claim (the structured `- claim: <claim>` line) to the
  candidates; newest mtime still wins across naming shapes; the claim-named
  lookup is kept (legacy + existing pins). `_kernel_faces` gains the orphan
  launch-stash sweep on EVERY SubagentStop (own fail-open cage; the
  CONVERGED-branch caller in convergence_check is unchanged — the sweep is
  read-only and warn-only).
- `devkit/liveness_fingerprints.json` + `devkit/docs/
  liveness_fingerprints.md` — three new fingerprints:
  `store-settlement-event`, `terminal-sweep-pending`, `orphan-sweep-loud`.
- `devkit/production_shapes/terminal-settlement-1104.json` — synthetic
  replay fixture (empty event bus + pending REFUTED claim + oracle fail);
  assertion `terminal-settlement-1104` registered in
  `tests/test_terminal_trigger_1104.py`.
- `deploy-manifest.yaml` — regenerated (5 changed shipped files).

## What Changes NOT

- The #799 seal fail-closed ruling for legacy (unsealed) stashes is kept —
  no backfill (owner ruling; new dispatches seal at write since d33473ab).
- The #1103 polarity rule gap (DEFERRED claims settle NEUTRAL) stays its
  own slice — this change only makes the trigger bus fire.
- The CONVERGED-branch orphan-sweep caller in `scripts/convergence_check.py`
  is unchanged (idempotent read-only face; existing pins ride).

## Capabilities

### New capability: terminal-settlement-trigger-bus

The deterministic trigger contract for terminal settlement: every terminal
transition emits its event (transition layer), every pass with pending
terminal claims sweeps them (pending-set gate), and every SubagentStop
scans the launch-stash namespace (stop self-check).
