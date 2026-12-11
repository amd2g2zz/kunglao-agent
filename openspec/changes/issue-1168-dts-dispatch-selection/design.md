# issue-1168-dts-dispatch-selection — design

## The selection law

The chain decision has two axes: WHAT (claim) and HOW (method family).
The HOW axis is already a DTS draw (`PosteriorStrategyStore.method_sample`
at the task-open anchor). This change makes the WHAT axis the same kind
of decision.

For every claim in the open set (`OPEN` + `IN_PROGRESS`, the loop's own
dispatchable set):

    theta_c  ~ Beta(1 + success_c, 1 + failure_c)   the claim's own cell
    factor_c = evidence * hypothesis * deps * negative   (the slice)
    value_c  = theta_c * factor_c
    ratio_c  = value_c / cost_family
    chosen   = argmax_c ratio_c        (ties: claim id ascending)

`success_c` / `failure_c` are the γ-discounted masses the canonical
q_cells fold banks for THIS claim's rows at the `(task-open anchor,
method family)` address. The fold is the module's own credit semantics
(observation band, Φ tiebreaker, signed credit kinds, attribution
coherence) — the selection does not re-derive any of it; it feeds the
claim's rows through `q_cells.fold` and sums the cells whose family part
matches. A claim with no rows at that address is the wide Beta(1,1):
optimism under uncertainty, exactly the exploration the flat score
destroyed.

Why claim-local cells: the issue's acceptance distinguishes a claim whose
`(anchor, family)` cell holds failure mass from an untried one in the
SAME decision. A family-grain read would give both claims the same
posterior. Keying the read by the claim is the only reading under which
"its cell" has a per-claim meaning; it also stays honest about the
executed arm because the family half of the address is the family the
chain will execute.

## The valuation factors

The decision-context slice already carries the pricing-face inputs:

    evidence_factor   min(1 + 0.1 * verified_count, 1.5)
    hypothesis_factor min(1 + 0.1 * open_hypotheses, 1.5)
    deps_factor       1.0 ready / 0.25 blocked
    negative_factor   1 / (1 + family_attempts + rejects)

The first, third and fourth formulas are the value model the chain-plan
face already publishes (`decide_face._chain_plan_values`); the
hypothesis factor is the slice's live-bet channel on the same scale.
Every factor is 1.0 when its face is absent or zero — the degrade is
the neutral element, so a bare workspace ranks on the DTS draws alone
(and never on a fabricated evidence number). The factors multiply the
draw; they cannot zero a claim.

## The cost prior

    cost_family = median(cost observations of the family at the anchor)
                  | FAMILY_BASE_COST[family]
                  | DEFAULT_FAMILY_COST (1.0)

An observation is a sealed experience row at the task-open anchor that
names the family (`arm_key`'s first segment, else `method_family`) and
carries a finite non-negative `cost_t` (preferred) or `cost` — the same
cost columns `event_loop.ledger_cost` already sums. The median is the
robust central value of settled actuals. A zero/absent observation set
falls back to the family table; the table's two classes reuse the
established tier ladder values: approaches that RUN the target
(instrumented trace, replay, protocol flow, anti-analysis probing) are
priced 3.0; approaches that READ artifacts are priced 1.0. Unknown
tokens are 1.0. This is a cold-start POLICY table (documented
constants, not fitted), replacing the flat 1.0 only for families whose
approach carries a known cost class.

## Determinism and seeds

`select_claims(ws, anchor, family, seed=...)` derives one base word
from the caller's seed (`--seed` on the decide face; the shipped
q_cells seed source `f(fold, round)` when the caller supplies none) and
forks one child `random.Random` per claim from
`f"dispatch-select/{base}/{claim}"`. The per-candidate draws are
therefore independent of candidate ordering, and the same seed + the
same state replay the same candidate record byte-for-byte. The final
tiebreak is the claim id, which is only reachable at an exact float
collision (mechanically deterministic, not seed-consuming).

## Telemetry

The selection receipt (schema `dispatch-selection/1`) carries for every
candidate: the drawn theta, the factor block, the drawn value, the cost
and the value/cost ratio, plus the chosen claim and the family cost
prior's provenance (`settled-median` with `n`, or `family-table`). The
receipt rides the decision-context slice under the additive `selection`
key, so the pending decision record — the face the execution side
reads — carries the numbers the choice was made from. The
`chain_decision` event detail names the chosen claim as before.

## Within-task scope

Every read is filtered to the workspace's own experience rows at the
frozen task-open anchor, so earlier tasks in the same workspace and any
cross-task store are out by construction. The #545 cross-task warm pool
is not consulted anywhere in this module: the selection read has no
warm-pool input. The pre-existing family draw (`method_sample`) is
untouched and keeps its own contract.

## Feeder

`rlvr.priors.ensure_intake_prior(ws)` writes the existing
`seed_intake_prior` doc only when `read_intake_prior` returns None, so
the first real intake stamps `runs/llm-prior.json` once and later calls
are byte-identical no-ops. `seed_intake_prior` itself already:
- returns {} when there is no task_spec or no registered family;
- writes the registered vocabulary (12 tokens today, ≥2) with total
  mass exactly `BETA_SEED_CAP` = 0.5 and means strictly below 0.5
  (skepticism-first, weak mass).
Wiring points: `intake_draft.confirm` (the one real intake stamping
path) and `pq_claims.seed_from_task_spec` (the loop's production
claim-seeding seam, which covers workspaces whose task_spec predates
this change). The mock round harness stays a caller.

## Rejected alternatives

- Ranking by the slice's posterior mean (deterministic top-1): restores
  the degenerate ranking with extra steps; no exploration, same tie.
- A global family-grain cell read: cannot distinguish tried vs untried
  claims in one decision (see above).
- Per-claim family draws: the family is the executed arm and is drawn
  once per decision; drawing it per claim would change the family law
  this card deliberately leaves alone.
