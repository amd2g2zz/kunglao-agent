# closure-bench — the end-to-end experiment that defines "the loop is fixed"

## Why

rc6's closure work (#1197, #1198, #1199, #1201) fixes four independent
breakages: the reward channel is retired at birth by an invalid oracle
compiler, delivery has no production caller, the learning keys record a
different arm than the one executed, and the control-plane cadence lets a
live session go deaf. Each card has its own fixture, but no single
instrument asserts the WHOLE loop — init -> intake -> decide -> dispatch ->
worker -> settle -> bank -> select -> verdict -> completion -> task
reward. Evidence that any one face is green does not prove the loop is
closed: the production history shows each face individually passing while
the composite ended with no verdict.

Owner directive (2026-12-11): design the comprehensive experiment FIRST,
then TDD the fixes against it. This change delivers the EXPERIMENT ONLY —
a red harness that runs the real faces end-to-end with exactly ONE
substituted seam and reports PASS/FAIL per assertion with the owning card.

## What Changes

- **NEW `tests/test_closure_bench.py`** — the `closure-bench/1` experiment
  driver: a temp workspace driven through the production init, feeder,
  DTS decision, v2-envelope admission battery, scripted worker executor,
  round settlement/bank, Thompson observation, selection replay, oracle
  cadence, terminal delivery seams and reward ledger.
- **NEW `tests/fixtures/closure_bench/`** — the deterministic
  `keygen-challenge` fixture task: a local mutated-key checker, working
  and wrong generator templates, a captured oracle client, and a task
  spec with two primary questions. No network, no LLM.
- **Assertions A1-A14** exactly as specified in issue #1202, each mapped
  to its owning card (P0 #1198, P1 #1199, P2 #1201, #1197, #1168).
- **`closure-bench/1` report** — JSON + human summary; the report is the
  truth, not the expected red/green set.
- **CI mechanics** — a new `closure-bench` job in
  `.github/workflows/release-check.yml` with `continue-on-error: true`,
  uploading the report artifact. The bench module is registered in
  `tests/_tiers.py` (`BENCH_MODULES`) and skipped by the default pytest
  legs unless `KUNGLAO_CLOSURE_BENCH=1` is exported, so the default gates
  are unaffected until the job flips to required.
- **TDD contract** — this change lands the bench RED. The fix cards move
  their own assertions from FAIL to PASS; the final segment flips the CI
  job to required.

## Non-goals

- No product code is modified by this change; the bench is the RED
  driver, not a fix.
- No new orchestration face; only a new test module, its fixtures, the
  tier registration, the CI job and this spec.
- The bench is not added to branch protection until A1-A14 all PASS.

## Acceptance

- `pytest tests/test_closure_bench.py` runs end-to-end deterministically
  in under 90 seconds with no network and produces the report.
- The current report shows the expected RED set and the GREEN mechanisms
  honestly (the report is the truth).
- The `closure-bench` CI job exists, is non-blocking, and uploads the
  report; default pytest tiers are unaffected.
- `openspec validate closure-bench --strict` passes.
