# Design

## D1 — State is a per-decision slice, not a global graph view

A chain decision's outcome depends on five things and nothing else: the
claim's hypothesis and its verified evidence, the readiness of its dependency
closure, what has already been tried and failed on this situation (negative
knowledge), the family posterior at the frozen anchor, and the budget. The
slice is exactly these five, bounded by construction (one claim's closure;
negative knowledge capped to the most recent N attempts plus aggregate
counts). The full evidence graph stays an archive; the slice is the only
observation the decision reads. This is structural attention: the decision
does not search for what matters — the slice is what matters.

## D2 — Read-through, no second store

Every slice field is derived from an existing store (claims_store,
claim_deps, facts/, the experience ledger, strategy_store, rollout relay /
analysis_state). Negative knowledge is an aggregation over settled outcomes
per (claim, family) — most recent N with outcome and dispatch id, plus
counts. No materialised cache unless a measured cost demands it (record
first).

## D3 — One state for decision and worker

`decide_chain` records the slice on the chain decision row (bounded JSON in
the plan detail) and the dispatch context carries it; the worker reads the
same object the decision was made from. No summary prose — the slice is the
contract.

## D4 — The anchor dimension table is explicit

`q_cells.task_open_signature` hashes the state dimensions the posterior is
keyed on. The dimension set is documented in the module and pinned by a test;
changing it is a design change (it re-keys every cell).

## D5 — Verification-only delta

Slice fields change only when the environment confirms: facts land verified,
oracle/settlement outcomes settle, dependencies flip. Worker self-assessment
is never a slice input (it is a proposal until verified).
