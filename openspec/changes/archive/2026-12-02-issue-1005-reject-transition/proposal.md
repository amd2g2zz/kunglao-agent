# Proposal

## Why

The 2026-11-05 audit reproduction in issue-1005 measured the loop
acting but never closing on the worker_budget face: the beike fixture's
`runs/gate-telemetry.jsonl` carries `worker_budget.*` rc=2 hard_block
rows (heartbeat, drift, backtrack, plan) while the convergence ledger
repeats `DISPATCH_VERIFIER` with `dispatched_ids=[]` — the refusal
stayed stdout-plus-telemetry, so the decision never saw it and
re-emitted the verifier verdict forever.

The dispatch-gate hook's seam (the S8 face, already on dev) lands the
same durable row and the decision machine already consumes it. The
remaining gap is the worker_budget chokepoint: `_reject` writes only a
gate-telemetry row, so a worker_budget-class refusal produces no state
transition.

## What Changes

- **The worker_budget reject rides the shared seam**: `_record_reject`
  appends one `dispatch-reject/1` row into the unified experience
  ledger next to its gate-telemetry row, reason token
  `worker_budget.<gate>` naming the refusing gate, claim-scoped (the
  audit marker when the dispatch never parsed to a claim). Then it
  appends the scheduler wake event (`gate-reject`), durable row first.
  All ten reject call sites pass the dispatch's claim id; the rc=2
  verdict and the gate-telemetry face are unchanged.
- **The refusal is decision-visible**: the existing feedback face
  (`rlvr.dispatch_reject.feedback_face`) counts the hook's rows like
  any other, so a fresh worker_budget refusal parks the loop with a
  backoff note naming claim + refusing gate (never a re-emitted
  verifier verdict), and the same claim + reason at the pinned retry
  max (3, the 2026-11-05 audit precedent) goes terminal BLOCKED
  carrying the disposition word.
- **Recovery stays the existing allow face**: an allowed dispatch
  (declaration-row allow evidence newer than the last reject) quiets
  the feedback — a repaired gate resumes the loop without a timeout.

## Scope

Out of scope: the decision machine (already landed, pinned by the S8
suite), the dispatch-gate hook's seam, the disposition algebra. No new
policy constant: the retry max stays the single pinned
`REJECT_RETRY_MAX` with the audit precedent cited at its definition.
