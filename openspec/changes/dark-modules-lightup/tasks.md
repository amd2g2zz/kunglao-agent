## 1. Tests first

- [x] RED: one theme per module — a scored settlement emits its rail
  class (and a refusal names its rail); an expiry emits the remaining
  budget; a slot refusal emits its reason; a regen emits drop counts.
  All five failed before the implementation; the four touched suites
  stayed green.

## 2. Implementation

- [x] The six EMIT_ACTIONS words registered (sorted, unique) and the
  vocabulary test's expected set extended in the same change.
- [x] The four emit faces (settlement_scorer / rollout_timer /
  pool_scheduler / triples), fail-open envelopes, no decision change.
- [x] The four touched suites green (82 passed), plus the production
  caller suites (settlement wire, timer host, eval loop, experience
  freeze, scalar settlement, scheduler events): 259 passed total,
  ruff clean.

## 3. Registration

- [x] Six liveness fingerprints (devkit/liveness_fingerprints.json) and
  the doc section (devkit/docs/liveness_fingerprints.md).
- [ ] Review verdict, then commit and pull request to `dev` (integrator).

## 4. Left for later legs

- [ ] The optional secondary modules (stopping / timeout_triage) only if
  the addition stays under ~20 lines — not taken: the four required
  faces are the card; the secondary pair becomes a follow-up card.
