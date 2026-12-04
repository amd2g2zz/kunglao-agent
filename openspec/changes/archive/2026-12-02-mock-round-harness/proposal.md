# Proposal

## Why

The rc4 release gate (owner-approved 2026-12-01 as "mock 5 轮准备")
runs a 5-round fault-injection schedule (testing.md) with no runner:
the mock e2e harness must drive a chain multi-layer unit through the
FULL loop (intake → dispatch → rounds → terminal → settlement →
next-round selection) with a fake model and emit the S1-S5 checklist
after each round — without it the gate has no instrument, and the
owner's release conditions ("mock 5 轮全绿") stay unverifiable.

The loop faces all exist on dev; the missing face is the DRIVER that
exercises them as one loop, plus a self-contained fixture unit so the
gate never depends on the git-ignored eval corpus.

## What Changes

- **The harness** (`scripts/mock_round_harness.py`): a CLIENT of the
  shipped public faces (the 2026-12-01 ruling: the gate measures the
  shipped behavior, not test doubles) driving N scripted rounds:
  selection (`PosteriorStrategyStore.method_sample`), dispatch
  (claims_store transaction + record_launch +
  `q_cells.record_dispatch_observation`), worker act (scripted facts +
  evidence artifacts), the PRODUCTION stop face
  (hooks/round_closure), the blind settlement (sealed verdict +
  `settle_parked`), the growth faces (mint-claim / mint-oracle /
  cadence), `convergence_check.decide`, and the #1117 tick-summary
  join behind a try-import stub (host="decide").
- **The S1-S5 checklist emitter**: after each round, one PASS/FAIL
  verdict per criterion as `round-verdict/1` rows + a durable doc per
  round (`runs/round-verdict/round-<n>.json`) — S1 every terminal
  claim carries a polarity settlement row, S2 >=1 posterior cell moved
  from baseline, S3 the ablation distributions reproducibly differ,
  S4 triples a_arm/a_choices non-empty, S5 >=1 mint-claim and
  mint-oracle executed and cadence-run. Machine-independent evidence
  only (seed + round stamped; no wall clock in any row).
- **The F1-F4 fault hooks**: REAL-ENVIRONMENT faults, never
  monkeypatch — F1 the stop face omitted (the launch stash stays
  visible and the dispatch barrier rejects the next dispatch: ringing,
  never silent zero), F2 the q-cell log made non-writable through the
  real append (loud bank receipt; the shipped `q_cells.amend_settlement`
  moves the mass once the fault lifts), F3 a syntax-error client (the
  cadence's dead-instrument probe routes infra-dead, zero green, never
  pending-masquerading-green), F4 the scripted worker dying (censored
  DEFERRED, zero posterior mass, the loud failing S1 row).
- **The learning on/off ablation** (`--ablation`): the same scenario
  under the shipped `KUNGLAO_SCHEDULER=uniform` switch vs the armed
  sampler over two independent fixture workspaces; the selection
  weight vectors + the total-variation delta recorded, and the S3
  rows in both runs' round docs completed in place.
- **The fixture unit** (`tests/fixtures/mock-unit-v1/`): a
  self-contained workspace template (task_spec with the intake
  anchors + one primary question, a 2-claim register with one
  depends_on edge, deterministic artifact bytes, the model-authored
  oracle case doc + a strict-era mechanical-checker client) staged by
  the harness; the git-ignored eval corpus is never a test dependency.

## Scope

- New files only: `scripts/mock_round_harness.py`,
  `tests/test_mock_round_harness.py`,
  `tests/fixtures/mock-unit-v1/**`, the openspec change, the
  scripts/README row, and the `mock-round-checklist` liveness
  fingerprint. Zero production-code behavior change: the harness
  drives existing public faces from outside.
- The 5-round release-gate RUN itself stays the experimenter's job
  (WP-R2/WP-R7); this change delivers the instrument + the fixture +
  the pins.

## Why Not Otherwise

- Monkeypatching the fault seams would measure test doubles, not the
  shipped behavior — rejected by the 2026-12-01 ruling.
- Reusing `tests/_rl_e2e.py` as the harness was rejected: it is a test
  helper with the DATA face mocked, not a script-face instrument with
  a scenario format, an S1-S5 emitter, fault hooks and an ablation
  runner; the harness re-uses its proven call sequence instead of its
  file.
