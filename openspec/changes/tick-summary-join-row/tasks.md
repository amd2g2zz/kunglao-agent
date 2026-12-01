# Tasks

## 1. RED — the join-row contract

- [x] 1.1 `tests/test_tick_summary.py` RED: the decide host emits
  exactly one summary row per tick with the verdict's decision word and
  the inherited tick axis; run it, watch it fail
- [x] 1.2 RED: the summary joins the committed dispatch ledger ids and
  the face-span end rows from the durable files; the launched set
  never contains an id outside the ledger (the ledgers-win doctrine)
- [x] 1.3 RED: a worker_budget gate reject lands one `dispatch_skipped`
  row (gate in matched_rule) with the verdict still rc=2; a
  dispatch_gate hard-reject tail lands a claim-scoped row; the skip
  appears in the summary's skipped set

## 2. RED — the refusal and mutation faces

- [x] 2.1 RED: an evidence-less ->PROVEN flip lands one
  `promotion_refused` row per refused claim; a structural post-image
  refusal lands none; the refusal appears in the summary's promotions
- [x] 2.2 RED: a canonical register write passing every gate lands one
  `register_mutated` row; a BLOCKED write lands none

## 3. RED — every decision face

- [x] 3.1 RED/pin: the decision snapshot rides the decide common tail
  on DISPATCH and BLOCKED verdicts (one row each); the resume
  read-only contract suppresses snapshot AND summary
- [x] 3.2 RED: the closure host and the heartbeat host stamp the row
  with their own host name; the host vocabulary is validated at the
  boundary (a typo'd host raises)

## 4. GREEN — implementation

- [x] 4.1 `scripts/tick_summary.py`: the join reader + emitter
  (fail-open, host-validated, tick-axis inheriting)
- [x] 4.2 The four vocabulary words + the vocabulary test extension in
  the same change
- [x] 4.3 The three gap-word emits at their chokepoints
  (worker_budget_sinks._reject, dispatch_gate rc=2 tail,
  register_proven_gate.check_register_transitions, write_guard
  register ALLOW face)
- [x] 4.4 The host wiring (decide common tail, closure kernel tail,
  heartbeat tick end) — each in its own fail-open cage

## 5. Registration (LAST)

- [x] 5.1 Liveness fingerprints for the four faces (registry + docs)
  and the live-fixture rows
- [x] 5.2 The openspec change passes `--strict` validation
- [x] 5.3 New-script registration: scripts/README.md row + the deploy
  manifest regenerated and verified
