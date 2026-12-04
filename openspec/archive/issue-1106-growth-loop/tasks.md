# Tasks — issue-1106-growth-loop

- [x] SDD proposal + design + spec delta (this change)
- [x] Impact analysis from the main checkout (index degraded — binder
      exception, all queries 0-impacted/UNKNOWN lower bound; caller faces
      confirmed by text search: claims_store.apply callers, compose
      callers, aggregate_lessons callers, ACTIONS consumers — recorded
      in the pipeline notes)
- [x] RED: `tests/test_growth_loop_1106.py` (24 failed / 2 invariant
      pins green on HEAD; red output in
      `.claude/PRPs/relay/evidence/v016-rc4/1106-growth/red.txt`)
- [x] GREEN T1: oracle client producer (produce/produce_and_arm, staged
      validation fail-closed, idempotent no-clobber) + init wiring
      (produce BEFORE arming; refused client shuts the arming)
- [x] GREEN T2: mint-claim — vocabulary entry (settleable),
      `plan_epistemics.mint` machine face (pq_id idempotent, >=2
      candidates, entropy fields at mint), `pending_mint` trigger
      surface, BLOCKED-gated `mint_pending` decision key, seam
      template node
- [x] GREEN T3: mint-oracle — vocabulary entry, `mint_oracle_case`
      (pending surface, production-law validation, idempotent arming,
      arming event), never-auto-mints pin
- [x] GREEN T4: negative emit — `crystallize_claim_terminal`
      (replay-deduped, honest gap) + claims-store cage on
      settle_negative/settle_refuted
- [x] GREEN T5: curation floor — card groups below 2 observations held
      back (named), single-observation lessons queued
      (reason=single-observation)
- [x] Liveness fingerprints: client-produced-armed / mint-claim-fired /
      mint-oracle-armed (+ doc rows)
- [x] Neighbor suites adapted/re-run green (compose 431 second-observation
      fixtures, action-space count pins 29->31, lessons fixtures, rollup,
      772 live fixture fires the three growth faces, planning-tier pin,
      reward-adapters fixture); formal-code + comment hygiene clean;
      EMIT_ACTIONS / actor vocabulary registered; ext index regenerated;
      deploy manifest regenerated + verified (669)
- [x] Full-suite reconciliation: 29 failures on the full run, 8
      baseline-existing on clean dev, all 22 NEW triaged and closed
      (vocabulary registration, silent handlers, index regen, fixture
      adaptations); zero NEW failures vs the clean dev baseline
- [x] Reviewer gate + CI green (relay pipeline): PR #1129 merged to dev
      (merge 09019e43); the dev post-merge release-check run passed green.
- [x] Closeout: the acceptance's "growth events visible in the RL
      digest line" landed — `rl_digest` renders the growth segment
      (`mint.claim` / `mint.oracle` / `negative.recorded` counts off
      the loop registry) and re-arms on new growth events; the
      mock-layer round demo lives in
      `tests/test_growth_digest_smoke_1106.py` (the real chain-unit
      smoke rides the rc4 smoke budget)
