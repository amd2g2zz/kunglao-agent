# Proposal: decision-context-slice — the environment state the decision reads

## Why

The loop's decisions are made without a defined state: `decide_chain` reads
fragments (the next dispatchable claim, a posterior draw at the frozen anchor)
while the real state — the claim's evidence, its dependency closure, what has
already been tried and failed on it, the budget — is scattered across files and
ledgers the decision never sees. In RL terms s does not exist as an observable
object, so the Thompson update lands on an anchor whose context the decision
could not weigh, and the worker is dispatched without the situation it is
being sent into. The owner ruled (2026-12-10) that the environment state be
made first-class NOW: a decision-context slice that the decision and the
worker both read, with the verified delta written back.

## What Changes

- **O(c), the decision-context slice**: a structured, bounded object per
  candidate claim — hypothesis + verified evidence strength, dependency
  closure readiness, negative knowledge (prior attempts and outcomes for this
  claim's situation, read from the existing experience ledger), the method
  family posterior at the task-open anchor, and budget/in-flight state. It is
  derived by read-through from existing stores — no second store is created.
- `decide_chain` builds the slice for the candidate claim and records it on
  the chain decision; the dispatch prompt carries the same slice, so the
  decision and the worker see one state.
- Δ write-back: settled outcomes (round_credit rows per claim+family) and
  refusals become queryable negative knowledge (read-through aggregation over
  the experience ledger, capped: most recent N + aggregate counts); verified
  fact landings update evidence strength (read-through from facts/).
- The anchor dimension table is made explicit: what `task_open_signature`
  hashes (the state dimensions the posterior is keyed on) is documented and
  pinned by a test; changing the dimensions requires a design change.

## Capabilities

### New Capabilities

- `decision-context`: the observable environment state for a chain decision —
  the slice definition, its bounded construction, the write-back of verified
  deltas, and the explicit anchor dimension table.

### Modified Capabilities

- (none)

## Impact

- New `scripts/rlvr/decision_context.py` (slice construction; read-through
  over claims_store/claim_deps/facts/experience ledger/strategy_store).
- `scripts/event_loop.py` `decide_chain` builds and records the slice;
  the dispatch context block carries it.
- `tests/` — slice construction, boundedness, decide_chain integration,
  anchor-dimension pin.
