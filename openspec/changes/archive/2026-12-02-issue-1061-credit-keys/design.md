# Design — issue 1061, the credit-key factory

## D1. One join, every face

`credit_keys.dispatch_row_key(ws, dispatch_id)` is the ONE key join: the
latest pending dispatch row carrying the identity (claim id or dispatch id),
else the dispatch-ledger resolved id, else the banked settlement row's own
key (the prune-safe fallback `amend_settlement` already uses). All the key
consumers settle on it — the settlement ledger writer, and (through
`task_open_signature`) the learner read. `None` is the honest gap; the
callers ride the explicit none-witness instead of fabricating a key.

## D2. The ledger row carries the key as signal + witness

The `arm_key` signal rides at RECORD time (signals precede the settlement);
the `arm_key`/`arm_key_none_reason` witness pair rides the settlement doc at
SETTLE time. The settlement amendment row carries `signals: []` by contract,
so the lint's carriage check applies to the folded view (witness present +
signal face present + missing/mismatched key = the gap), never to a
signal-less amendment — that keeps `ledger.read` drop-safe on legacy rows
(no witness, no signal = clean).

## D3. The read aligns to the freeze, the propensity to the keyed read

The write side keys dispatch rows at `task_open_signature` + the envelope's
4/5-dim arm key. The read side now does the same: `reconcile_declaration`
and compose's `method_lead` draw at `task_open_signature` (the freeze face,
mint-on-read), and the hook threads the envelope meta as `arm_context` so
the per-candidate cell reads and the propensity weights are computed at the
keyed address the bank will write. The declared family keeps the
honest-unknown propensity face; its ACTUAL selection share rides the
labelled `conditional_sampler_weight` on the keyed candidate (the
attribution-consistency rule).

## D4. Warm honesty: exclude and name

`warm_row_exclusion_reason(row)` is the ONE admission predicate (None =
admissible): verification / infra / unkeyed / censored / inconsistent /
unsettled. `warm_pools` consumes it (the mis-attribution reasons named via
`warm_exclusions`, the silent skips keep the pre-change posture);
`eval_matrix_runner._admissible_warm_rows` counts through the REAL read face
(`load_rows` over a temp workspace holding the staged bytes — the load the
child itself performs) and `warm_source_fault` refuses below
`WARM_ADMISSIBLE_FLOOR = 4` (rationale in the constant's comment: the
machine-wide store search measured the largest production store at 2
admissible rows folding to ~0.075 anchor pseudo-mass — enough to LOWER the
posterior mean, never to lift it).

## D5. Scope cuts (recorded)

- The episode grain's `a_arm`/`a_choices` READ face honors the new signals,
  but no task-kind ledger writer emits them yet (`settlement_wire.
  _ensure_rollout` records oracle-verdict signals only) — the round grain is
  the acceptance surface; wiring the task-grain writer is a follow-up when a
  consumer needs it.
- `settlement_wire._bank_settled_verdict` already threads the bank's
  arm_key into the q-cell row and the cross-task store row (no change).
- The pool-bridge fallback face (`q_cells._bridge_admit`) fabricates a
  default-dims key at the current signature — the named fallback posture,
  unchanged.
