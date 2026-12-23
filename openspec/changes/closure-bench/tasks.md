# closure-bench — tasks

## 1. The fixture task

- [x] 1.1 `tests/fixtures/closure_bench/task_spec.yaml` — keygen-challenge
  with two primary questions and the three anchors.
- [x] 1.2 `checker.py` — deterministic mutated-key checker (no network/LLM).
- [x] 1.3 `generator_good.py` / `generator_bad.py` — runnable success and
  failure artifacts.
- [x] 1.4 `oracle_client.py` — captured implementation-under-test with the
  strict liveness contract.

## 2. The experiment driver

- [x] 2.1 `tests/test_closure_bench.py` — the `closure-bench/1` driver:
  init -> feeder -> decide -> v2 battery -> scripted executor -> settle ->
  bank -> policy -> selection -> oracle -> delivery -> reward.
- [x] 2.2 The one substituted seam is enumerated in the module docstring;
  every other face is production code.
- [x] 2.3 Assertions A1-A14 with their owning card, deterministic replay,
  report JSON + human summary written on every outcome.
- [x] 2.4 Verify: `pytest tests/test_closure_bench.py` runs end-to-end,
  serial, no network, under 90 seconds, and the report shows the honest
  per-assertion RED/GREEN set.
## 3. Default-gate isolation

- [x] 3.1 `tests/_tiers.py` `BENCH_MODULES` + root conftest `bench` marker
  and opt-in skip (`KUNGLAO_CLOSURE_BENCH=1`).
- [x] 3.2 `pytest.ini` registers the `bench` marker (strict-markers).
- [x] 3.3 Confirm the default fast/integration/docs legs are unchanged: the
  bench is skipped there, never silently dropped from collection
  (tier census still sees it).

## 4. CI

- [x] 4.1 `.github/workflows/release-check.yml` `closure-bench` job with
  `continue-on-error: true`; runs the module and uploads the report
  artifact (JSON, summary, junit) on every outcome.

## 5. Openspec

- [x] 5.1 proposal / design / tasks / spec for `closure-bench`; the spec is
  the closure predicate (A1-A14 as SHALL requirements).
- [x] 5.2 `openspec validate closure-bench --strict`.

## 6. Flip to required (follow-up checklist — do NOT tick before green)

- [ ] 6.1 The report shows A1-A14 all PASS on the merge candidate.
- [ ] 6.2 Remove `continue-on-error: true` from the `closure-bench` job and
  make its pytest step blocking.
- [ ] 6.3 Add `closure-bench` to branch protection's required checks.
- [ ] 6.4 Remove the `bench` skip (or keep it as the explicit opt-in) once
  the job is required; the default legs continue to exclude the heavy
  experiment so the fast/integration tiers keep their current surface.

## 7. Verification (this change)

- [x] 7.1 Bench report captured; expected RED set documented in the
  handoff (`## Decisions beyond the spec`).
- [x] 7.2 Quality gates 1 3 4 8 9 11 ALL-PASS (bench excluded from tiers).
- [x] 7.3 Ruff on the new module and fixtures; openspec strict valid.
- [x] 7.4 Deploy manifest unaffected (tests/fixtures are not deployed).

## 8. Live-bench v3 (the acceptance instrument)

- [x] 8.1 `devkit/live_bench.py`: temp workspace via the real
  `kunglao-init` (hooks wired), plugin-dir loaded `claude -p`
  stream-json session with a restricted allowlist, no bypassed
  permissions, hard timeout + assistant-turn cap + budget cap; parses
  the stream and the workspace ledger; evaluates the fixture oracle;
  writes `live-bench/1` JSON + summary with the exact CLI line.
- [x] 8.2 One informational live run recorded (outcome, cost estimate,
  hooks/smoke evidence, telemetry, transcript); the failure and its cap
  are reported honestly.
- [ ] 8.3 Follow-up (needs owner budget): a longer sample (N>=3) with a
  per-run cap, pass rate, cost mean/CI; wire the driver into the
  release-train checklist.
