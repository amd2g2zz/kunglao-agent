# Proposal

## Why

The 2026-10-04 three-way audit named the per-tick join row the
highest-leverage single point ("six symptoms become one grep
diagnosable"); it was planned as the loop-contract PR-B and never
landed (the audit's named event words measured zero hits on dev).
Diagnosing one loop round today means hand-joining SIX durable files
(convergence ledger, dispatch ledger, face spans, gate telemetry,
settlement rows, register carrier) — the audit's failure class (the
loop acting but the operator seeing nothing) stays one misread away.

## What Changes

- **ONE `tick-summary/1` row per loop tick** (new
  `scripts/tick_summary.py`), emitted fail-open at the END of the tick
  by whichever host ran it (`convergence_check.decide`,
  `hooks/round_closure._kernel_faces`, `scripts/heartbeat_tick.main`),
  joining: the decision word + targets, the launched dispatch ids, the
  landed worker completions, the skipped dispatches, the promotions
  with their gate verdicts, and the round index. The row is a DERIVED
  JOIN of durable rows — never the primary record; the ledgers win on
  any disagreement.
- **Three gap events become controlled vocabulary words**, emitted at
  their existing chokepoints so the summary can reference them at the
  moment they happen: `dispatch_skipped` (worker_budget's THE-reject
  chokepoint + dispatch_gate's hard-reject tail), `promotion_refused`
  (register evidence-gate transition refusals), `register_mutated`
  (write_guard's register-carrier ALLOW face). The taxonomy and its
  vocabulary test extend in the same change; one word per face.
- **The decision snapshot's contract is pinned**: the common-tail emit
  already covers every verdict; the tests now pin it on the DISPATCH
  and BLOCKED verdicts, and pin the resume read-only suppression
  (emit_snapshot=False writes nothing, the summary row included).

# Tasks moved to tasks.md (the checked state lives there)
