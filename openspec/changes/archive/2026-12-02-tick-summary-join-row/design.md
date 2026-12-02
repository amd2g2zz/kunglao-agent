# Design

## The join, not a new organ

Every joined field already has a durable home. The summary is a pure
reader over those homes:

| field | source |
|---|---|
| decision | the convergence ledger's last snapshot row (`.convergence_ledger.jsonl`); the decide host hands in the just-computed verdict (the same data lands in the ledger moments later) |
| targets | that snapshot's `open_ids` (the decide host: the verdict's open-claim ids) |
| launched | `runs/dispatch-ledger.jsonl` committed rows minus ids later aborted |
| landed | `runs/face-spans.jsonl` face-span/1 end rows (completed / failed) |
| skipped | unified-stream `dispatch_skipped` rows |
| promotions | unified-stream `claim_settled` (settled) + `promotion_refused` (refused) rows |
| round index | the existing tick axis (epoch; mirrored as `round_index` in the payload) |

Join window: rows written after the previous tick_summary row's ts (no
previous row = everything durable joins into the first summary — the
honest cold start). No new ledger is created.

## The tick axis

No second clock. Every emit row already inherits the epoch axis (the
convergence-ledger snapshot-row count); the summary stamps it like
every sibling. A producer-side second-epoch-counter ban keeps this
true (the single-axis schema test enforces the shape).

## Faces and their words (one word per face)

- `dispatch_skipped` — worker_budget_sinks._reject (the documented
  single chokepoint every worker_budget gate REJECT exits through;
  gate name in matched_rule; the claim id is not resolvable there
  without widening the shared signature) + dispatch_gate's rc=2 tail
  (claim-scoped). Admission-class faces demote to WARN under the gate
  class layering and reach no tail — the word stays on the hard face.
- `promotion_refused` — inside check_register_transitions' final
  per-claim refusal list; ONLY transition refusals ride it (the
  structural post-image early returns are different faces).
- `register_mutated` — write_guard's register-carrier ALLOW face (the
  write passed every gate and WILL land; a BLOCKED write lands no
  row).
- `tick_summary` — scripts/tick_summary (the producer module).

## Fail-open posture

Every read degrades to an empty join face; every emit sits in its own
cage (one rate-limited warn, verdict untouched, rc unchanged). The
host validation raises at the boundary (a typo'd host is a schema
lie); everything else is warn-and-continue.

## What was deliberately NOT done

- The resume read-only contract is NOT loosened (emit_snapshot=False
  suppresses the snapshot AND the summary row).
- No latcher/cache: the cursor is the previous summary row's ts; a
  missing previous row joins everything (bounded by the day-file
  partition, the same read cost kunglao_log pays).
- No schema change to kunglao_log: the row is action + detail JSON.
