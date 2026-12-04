# Proposal: issue-1106-growth-loop — close the growth loop (mint-claim / mint-oracle / client producer / negative emit)

## Why

Issue #1106 (RC4, owner ruling 2026-11-28: long-horizon must land in
rc4): the growth faces exist but nothing wires them into the loop, so
long-horizon tasks (multi-layer binary analysis) cannot grow their work
substrate mid-run.

Measured gaps (problems/R4.md attribution, re-verified on this branch):

1. `plan_epistemics.mint_workspace` (situational unknown -> epistemic
   claim, entropy bookkeeping) had no loop caller — CLI only.
2. Nothing wrote new `oracle/cases/*.yaml` (the admission standard's own
   header: the MODEL decomposes, the MACHINE only validates — no
   auto-decomposer), and nothing created `<ws>/oracle/client.py`: the
   cadence starved every run at `client_not_registered`, so even
   init-armed cases never produced a verdict.
3. A claim resolving NEGATIVE/REFUTED never fed the class-level
   dead-end pools the method-family sampler reads.

## What Changes

- **Oracle client producer** (new `scripts/oracle_client_producer.py`):
  init emits a runnable scaffold `client.py` implementing the
  `compute(params) -> dict` contract; the staged source is validated
  through the runner's own faces (`load_client` + `probe_quality_gate`)
  BEFORE it lands, and the case-set arming is gated on a validated
  instrument (a refused client arms nothing). Existing client bytes are
  never clobbered.
- **mint-claim action** (`policy.mint_claim` in the action vocabulary):
  the machine face `plan_epistemics.mint` mints model-proposed unknowns
  (pq_id idempotent, entropy fields at mint, PQ seeding reused); a
  proposal without a real competitor set (fewer than two candidates) is
  refused. The trigger surfaces: `plan_epistemics.pending_mint` (the
  un-minted set), a conditional `mint_pending` decision key on BLOCKED,
  and a conditional strategy-seam node carrying the action's own
  authoring template.
- **mint-oracle action** (`orchestration.mint_oracle`, new
  `scripts/mint_oracle_case.py`): the model authors the case YAML
  (quantified verification contract); `pending(ws)` computes judgeable
  sub-goals with no instrument; `mint(ws, doc)` validates through the
  PRODUCTION admission chain and only then arms (idempotent — armed
  cases are never clobbered; refusal names its class; the machine never
  authors). Arming fires `oracle_case_minted`.
- **Negative-knowledge emit**: a claim settling NEGATIVE/REFUTED
  records ONE class-level dead end attributed to the claim
  (`crystallize_claim_terminal`, replay-deduped; the claims-store
  transition layer calls it after the applied edge, fail-open).
- **Experience-curation minimal rule** (the RC4 de-scoped funnel):
  a candidate card promotes into the injection bank only with >= 2
  independent settled observations (`refresh_cards` holds back smaller
  groups, named in the summary); a lesson promotes into the library
  only with >= 2 independent analyses behind its signature (a single
  observation queues for the reflect loop, reason
  `single-observation`). The constant is the existing multi-signal 2 —
  no tunable parameter enters.

## Impact

- Affected: `scripts/action_space.py` (2 new vocabulary entries),
  `scripts/plan_epistemics.py` (mint face + trigger surface),
  `scripts/convergence_check.py` (conditional decision key + surface
  helper), `scripts/rlvr/compose.py` (2 conditional seam nodes, card
  curation floor), `scripts/failure_analysis_gate.py` (lesson curation
  floor), `scripts/rlvr/crystallize.py` (claim-terminal negative face),
  `scripts/claims_store.py` (negative emit cage on the decisive-failure
  edges), `scripts/kunglao-init.py` (producer before arming); new
  `scripts/oracle_client_producer.py`, `scripts/mint_oracle_case.py`.
- Out of scope (rc5): the graded admission funnel (frontier maintenance,
  tiered thresholds), recall dual-channel full face, parallel dispatch.
