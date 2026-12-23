# issue-1168-dts-dispatch-selection — the dispatch claim is the DTS draw, not the register head

## Why

Observed live (rc5 session): after intake seeds five PQ claims the
dispatch decision reads

```
C-004  evidence_collection  score=0.0  tier=1 cost=1.0
C-005  evidence_collection  score=0.0  tier=1 cost=1.0
...
```

Every fresh claim carries the same flat score and the same flat cost,
and the decision takes the first claim in register order. Two defects:

1. **The selection is not the selection law.** `event_loop.chain_decision`
   binds the first dispatchable claim in register order
   (`_next_dispatchable_claim`) and never draws from the posterior cell
   that the learning bank updates. Exploration is therefore arbitrary —
   the same register head forever — and the posterior the loop settles
   into is never sampled for selection.
2. **Cost/value are flat constants at creation.** Every fresh claim is
   priced 1.0 with value 0.0 regardless of family, difficulty or the
   situation anchor. The family cost information (settled history) and
   the pricing-face valuation inputs already available at the decision
   slice never reach the number.

A third wiring gap feeds the first: the candidate-support prior
(`rlvr.priors.seed_intake_prior` → `runs/llm-prior.json`) has only the
mock round harness as a caller, so a real run falls back to a
single-family history support and the family draw has a degenerate
proposal set.

## What Changes

1. **NEW `scripts/rlvr/dispatch_selection.py`** — the claim-level DTS
   selection law:
   - for every dispatchable claim, one value draw from the claim's own
     `(task-open anchor, method family)` cell (the claim's settled
     credits at the anchor, folded through the canonical q_cells fold;
     an untried cell is the wide Beta(1,1) — optimism under
     uncertainty);
   - the draw is multiplied by the per-claim valuation factors the
     decision slice already carries (verified evidence, open
     hypotheses, dependency readiness, the family's negative
     knowledge) — a fresh claim is therefore a real draw, never a flat
     0.0;
   - score = drawn value / cost; the choice is the argmax, ties break
     deterministically by claim id; the whole sequence replays under
     the session seed;
   - per-family cost prior = median actual cost over the family's
     settled observations at the task-open anchor; cold default = the
     family cost table (never a flat 1.0).
2. **`event_loop.chain_decision` / `decide_chain`** — the family draw
   stays where it is (the sampler at the task-open anchor); the claim
   is now chosen by `dispatch_selection.select_claims` under that
   family. `priority_ratio` is not consulted for selection (it stays
   the reported rank face). The selection receipt (drawn value/cost
   per candidate and the chosen one) rides the decision-context slice
   and therefore the pending decision record. `decide` threads
   `--seed` into the chain decision so the session seed pins the
   sequence.
3. **`rlvr.priors.ensure_intake_prior`** — the production feeder: when
   the workspace has a `task_spec.yaml` and no `runs/llm-prior.json`,
   write the existing weak Beta seed (the registered vocabulary, total
   mass `BETA_SEED_CAP` = 0.5). Wired at the real intake confirm
   (`intake_draft`) and the loop's claim-seeding seam
   (`pq_claims.seed_from_task_spec`); the mock round harness remains a
   caller but stops being the only one.

## Out of scope

- The family draw law (`PosteriorStrategyStore.method_sample`) is
  untouched. The selection law's reads are within-task by construction
  (the workspace's own rows at the frozen task anchor); the cross-task
  warm pool does not enter the selection read.
- No new cost producer: the settled-history cost reader consumes the
  `cost_t` / `cost` columns already recognized on experience rows; the
  cold family table governs until a producer stamps per-family actual
  cost.

## Capabilities

### Modified Capabilities

- `chain-decision-execution`: the claim selection law, the cost prior,
  the selection record, and the intake-prior feeder.
