# Proposal: rollout-chain-identity

## Why

One subagent session = one rollout chain (owner directive), but no ledger
surface identifies that session as a first-class entity: the episode schema
exists, the pool is a memory store, and the step rows + settlements of one
dispatch are joined only by hand. The chain id must become the display and
drill-down key everywhere (the display contract joins through it), and the
learned content stays at FAMILY grain while the chain identity stays
per-rollout.

## What Changes

- Add `scripts/rlvr/rollout_chain.py`: the chain registry. `open()` mints
  `rl-<n>` (monotonic off the open-row count, never a wall clock), idempotent
  per `dispatch_id`; `append_step()` joins the SubagentStop step-record/2 row
  by id (a reference, never content); `close()` back-fills the terminal
  (solved / failed / censored / abandoned) and joins the settled
  `round_credit/<claim>` decomposition as REFERENCES; `chains(ws, status=)`
  is the folded read view.
- New consolidated-ledger family `chains` -> `runs/rollout-chains.jsonl`,
  one stamp `rollout-chain/1`, the row kind rides `status` (open / step /
  terminal). Registered in `NATIVE_SCHEMAS` so a dead chain writer reads 0,
  never absent. The migration registry (`consolidate_ledgers.LEGACY_SOURCES`)
  gains the family key with no legacy rels (born in a consolidated file).
- Wire three fail-open chokepoints:
  1. dispatch ALLOW tail (`hooks/worker_budget_sinks._qcell_record_dispatch`):
     `open()` after the q-cell observation landed, in its own cage (a chain
     failure must not flip the observation result);
  2. SubagentStop (`hooks/round_closure`): `stop_face()` beside the step
     settle — the dispatch id is resolved from the launch stash BEFORE the
     settle consumes it, the step line joins after the settle receipt;
  3. settle pass (`scripts/settle_round_credit.run`): `close_face()` closes
     the claim's open chains with `terminal_for(status, route)` — the
     censoring route outranks the status word; a pending (unverified
     rule-out) route and an unknown status keep the chains open.
- Register the module: the package facade line, the `scripts/README.md` row,
  the `scripts/rlvr/README.md` index pointer, and the deployment manifest.

## Impact

- Affected specs: rollout-chain-registry (new capability spec).
- Affected code: `scripts/rlvr/rollout_chain.py` (new), `scripts/rlvr/
consolidated_ledger.py` (fifth family), `scripts/consolidate_ledgers.py`
  (registry family key), `scripts/rlvr/__init__.py` (facade), the two hook
  wires, `scripts/settle_round_credit.py` (settle wire), README rows.
