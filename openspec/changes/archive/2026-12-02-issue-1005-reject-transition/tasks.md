# Tasks

## 1. RED — the worker_budget reject seam

- [x] 1.1 RED `tests/test_worker_budget_reject_seam_1005.py`: a hard
  rc=2 worker_budget reject (the snapshot gate on the audited stuck
  shape, real hook as subprocess) lands EXACTLY ONE `dispatch-reject/1`
  row carrying `claim_ref`, `dispatch_id`, `action_type: "dispatch"`,
  `o.status: "rejected"`, reason `worker_budget.snapshot` in `o.class`,
  identity ts; run it, watch it fail (7 failed / 3 passed, evidence
  `red-baseline.txt`)
- [x] 1.2 RED: the row key set is byte-identical to the dispatch-gate
  seam's reference row (one vocabulary); the gate-telemetry row still
  lands; an ALLOWED dispatch writes no reject row; a claim-less reject
  scopes to the audit marker (visible in `by_claim`, scoped out of
  active/exhausted); a failed append keeps rc=2

## 2. The seam in the hook

- [x] 2.1 `_record_reject`/`_reject` gain the `claim` kwarg and write
  the durable row (builder-validated, append-only) + the scheduler
  wake event, durable row first, each envelope fail-open
- [x] 2.2 All ten reject call sites pass the claim in scope (battery
  loop, batteryreg, snapshot, devreason, readtargets, methodfamily,
  devchannel)

## 3. The decision consumes the rows

- [x] 3.1 GREEN: one hook-produced row flips decide() to PARK naming
  claim + gate; hook row + repeats to the pinned max go terminal
  BLOCKED with the disposition word; the namespaced reason counts
  normally (10/10 green, `green.txt`)

## 4. Registration + gates

- [x] 4.1 OpenSpec change validated `--strict` rc 0
- [x] 4.2 ruff clean on touched files; comment-hygiene gate: no new
  tracker tokens (the one pre-existing violation on this base,
  `tests/test_step_level_credit_712.py`, predates the branch)
- [x] 4.3 Touched-module suites green (S8 feedback, 683 telemetry,
  805 battery, gate residuals, sampled binds, obstacle ladder,
  spinning remedy, xml injection, strategic declaration, claims
  store, read targets, wake gate)
- [x] 4.4 detect_changes clean-scoped on the branch diff
