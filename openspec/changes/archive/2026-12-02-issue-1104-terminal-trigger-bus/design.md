# Design — issue-1104-terminal-trigger-bus

## Context

The relay diagnostic leg (2026-11-28) proved both #1104 breaks are trigger-
topology defects, not wiring defects: the five-link call chain fired
end-to-end in the one workspace where events happened to flow, and the
SubagentStop hook works when invoked. The orchestrator's fix-slice decision
(2026-11-28, recorded in the pipeline notes) fixed the trigger bus with
three faces; this change implements exactly those three.

## Goals / Non-Goals

- Goals: deterministic firing of (a) the settlement event on every store-
  minted terminal transition, (b) the terminal sweep on the pending set,
  (c) the orphan-stash scan at the stop boundary; plus the liveness
  fingerprints + replay fixture that keep the faces honest (#807).
- Non-Goals: no seal backcompat (owner ruling), no #1103 polarity rules,
  no tick-cadence revert of the H1 family (the pending-set gate is strictly
  cheaper than the pre-H1 tick gate), no convergence_check changes.

## Decisions

### D1 — the transition layer emits, not the writers

`claims_store.apply` is the ONE semantic mutator (#800); wiring the event
there covers every producer that mints through the store (the blind
settler's settle_proven/settle_refuted, future callers) without chasing
write sites. The emission reuses `register_proven_gate.emit_settlements`
via a text diff (old register text reconstructed by deepcopy-before-mutate)
so the store path fires the SAME fail-open companion suite as the
write_guard path (retro indexing, lesson burn, pool disposal, fact
promotion) for the same state — one settlement semantics, two entry doors.
Actor names the door: `claims_store:<event>` vs `hook:write_guard`.

Alternative rejected: emitting only the bare `claim_settled` row and
skipping the companions — the store would diverge from the write_guard path
for identical state, and the #882 retro / #244 disposal would silently gap
on store-minted settlements.

### D2 — the sweep's gate is its own pending set

`terminal_pending` = `rollup.pending_terminal_claims(ws)` non-empty. This
subsumes the event face for the sweep (a settled claim pends until swept),
runs on an empty batch (the #1104 starvation fix), and costs one register
read with zero subprocess when nothing pends (the H1 wall tax — re-sweeping
a fully-settled register every tick — stays dead). The gate propagates
errors so run_due's documented fail-open-to-candidacy applies.

### D3 — outcome resolution by claim binding, newest file wins

The worker-status file is named by WORKER id at the dispatch face
(`worker-status-w1.md`), so claim-named lookup can't be "fixed" — the
resolution must scan. The binding is the structured `- claim: <claim>`
line the status-sync contract makes the worker write (observed in the real
workspace). The claim-named candidates stay first-class (legacy workspaces
+ the #686 pins); mtime ordering already encodes "the newest log is the
worker's final word", so the union is safe across naming shapes.

### D4 — the orphan sweep rides SubagentStop, CONVERGED caller unchanged

The sweep is read-only + ONE loud warn; calling it from both the
deterministic stop boundary and the CONVERGED branch is idempotent. The
stop face runs it AFTER the settle face, so what it names is exactly what
the settle could NOT consume (a #799-refused legacy stash, a typed sibling,
a foreign leftover) — the stash is never consumed by the scan.

### D5 — evidence faces registered, not implied

Three fingerprints (#772 lineage) + one production-shape fixture (#807
Standard 12): store-settlement-event (the row class that never existed
before the fix), terminal-sweep-pending (a rollup_sweep row), orphan-sweep-
loud (the warn row; LOUD face — fires when orphans exist, silence on a
clean namespace is designed). The fixture replays the measured failure
class headlessly in CI: empty bus + pending claim must settle WITH
polarity.

## Risks / Trade-offs

- The store emission runs the companion suite inside the blind settler's
  stop-path window (heavier beat) — every piece is caged/fail-open and the
  write_guard path already fires the same suite for the same state.
- The pending-set gate scans the convergence ledger once per pending claim
  per pass — the same scan the sweep does anyway; a fully-swept register
  skips before any subprocess spawns.

## Migration / Compatibility

Additive only: new gate id, new actor value, new candidates in an existing
fail-open face, new fingerprint ids, new fixture. Existing row shapes stay
byte-identical (the write_guard actor default pins that). Legacy unsealed
stashes keep refusing fail-closed at settle — pinned, not backfilled.
