# learning-keys-1201 — design

## The key-space decision

The dispatch observation's `arm_key` is a four/five-segment action key
`family|recipe|verif|tier[|agent]`. The recipe segment previously carried
the envelope's context recipe (`facts_snapshot` by default); the executed
tool-chain arm lived only in the row's `recipe_id` column. The key now
records the EFFECTIVE arm:

| dim | source | rationale |
|-----|--------|-----------|
| family | the accepted method family | unchanged |
| recipe | the recipe view's `recipe_id` (sampled or declared), else the envelope `context_recipe`, else the schema default marked loud | the executed tool-chain arm is the policy's own draw; execution and accounting must address one cell |
| verif | the envelope `verification_mode` | the effective route the dispatch runs under |
| tier | the dispatch's real tier (receipt), envelope fallback | the old default-to-zero keyed tier-0 while the row recorded tier 1 |
| agent | envelope `agent_type` | unchanged |

A missing v2 action field still serves the schema default (the write face is
fail-open telemetry), but the row carries `arm_defaulted: true` and one
canonical warn names the defaulted dims. Silent back-fill is gone.

## Consumption decision (the banked-but-unread question)

All three dims stay in the key because the closure-bench acceptance pins
them there, and each dim now has a named consumer:

- **recipe** — the recipe-arm policy (`rlvr.recipe_arms`): `sample_recipe`
  selects by arm id over the settled-credit fold, `arm_fold` reads the
  settlement rows' `recipe_id`, and the bank's key segment is now that
  same id. Selection and bank share the recipe key space.
- **verif / tier** — the dispatch-time family reconciliation
  (`rlvr.strategy_store.reconcile_declaration` with `arm_context`, which
  calls `q_cells.sample_method_family` and `cell_posterior(arm_key=…)`):
  the family draw reads the cell addressed by the envelope's verification
  mode and tier, and the bank writes the same dims from the same
  envelope. The real tier is the receipt tier; a missing declaration is
  marked instead of silently keying another cell.
- **family projection** — the claim-level DTS selection
  (`rlvr.dispatch_selection`) consumes `family_of_action(arm_key)`, so a
  credited cell is readable by the selection law. The replay pin asserts
  one key space across recipe policy, bank and selection.

Dropping the dims was refused: the acceptance spec requires them, and the
key is the only durable record of the executed route.

## Cost writer

The settle path writes `cost_t` on every credited settlement row
(`observe_settlement`, and the shared `_bank_matched` tail for step /
amendment rows). The value is the settled dispatch's measured spend:

1. a `cost_t`/`cost` column recorded on the dispatch row (`source:
   dispatch`);
2. the dispatch usage mapping (`source: dispatch-usage`);
3. the worker's terminal status file `tokens:` / `duration_s:` lines,
   with the step ledger filling a missing duration (`source:
   worker-status`);
4. the step ledger's wall time for the same agent identity (`source:
   step-ledger`).

The convention is the settlement bookkeeping's own ratio
`tokens/1e4 + seconds/3600`, matching `reward_signal.cost_term`. Values
are finite, non-negative, rounded to 6 dp at the append boundary. No
source means the column stays absent and one canonical warn names the
gap — production absence is visible, never fabricated. Callers may pass
an explicit `cost_t` (the fixture-able constant used by tests; `source:
caller`). With two settled rounds at the task-open anchor,
`dispatch_selection.family_cost_prior` reads the median and reports
`source: settled-median`.

## The policy observation feed

`observe_settlement` emits one `settle.appended` event after a successful
terminal bank, carrying the receipt fields the loop's observation face
reads (`credit`, `arm_key`, `method_family`, `claim`, `dispatch_id`,
`cost_t`, `source`, `reason`). The emit is skipped when the workspace has
no event-loop document (no loop, no consumer) and for a receipt without
credit; it is fail-open and never touches the settle result. The loop's
`_observation_of` is unchanged: it reads the row's credit and arm family
projection, so `ThompsonPolicy.observe` receives the settled credit and
the posterior moves. The stream stays deterministic: one event per
banked terminal settlement row, in append order.

## Integration contract

- **Callers**: `hooks/worker_budget_sinks.py` reaches the dispatch
  recording face at the ALLOW tail; `scripts/rlvr/scalar.py` and
  `scripts/rlvr/settlement_wire.py` reach the settlement bank; the live
  round-credit caller is `scripts/settle_round_credit.py` (the registry
  mechanism `credit_settle`), and `hooks/round_closure.py` runs the stop
  face that reaches it.
- **Trigger timing**: the arm key is written when the dispatch is
  admitted (PreToolUse ALLOW tail); `cost_t` and the loop event are
  written when a terminal settlement first banks (the settle pass after
  the SubagentStop).
- **Firing fingerprint**: the dispatch row carries `arm_key` +
  `recipe_id` + `arm_defaulted` (only when defaulted); the settlement
  row carries `cost_t` + `cost_source`; the event stream carries a
  credit-bearing `settle.appended` row, and the policy's observation
  counter moves.

## Invariants

- INV-001 — the dispatch's method family is sampled with a logged
  propensity; the recipe view remains the propensity authority.
- INV-003 — settlement updates the posterior under a non-empty arm key;
  the key now names the executed arm.
- INV-005 — claim-terminal settlement writes credit rows; cost and the
  policy event ride those rows.
