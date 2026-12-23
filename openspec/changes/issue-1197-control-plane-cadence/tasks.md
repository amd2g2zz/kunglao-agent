# issue-1197-control-plane-cadence — tasks

## 1. RED

- [x] 1.1 `tests/test_wake_contract_1197.py` — one-shot consumption,
  duplicate no-op, event→decision bound, 5-minute gap alarm, quiet
  no-work gap.
- [x] 1.2 `tests/test_cost_breaker_1197.py` — worker-spend denominator,
  blind-sample suppression, breaker trip/refusal/switch-off/stale.
- [x] 1.3 `tests/test_envelope_emitters_1197.py` — per-path v2 tuple
  matrix + decide → dispatch → worker-start battery scenario.
- [x] 1.4 Capture the red run for the three new suites.

## 2. GREEN — wake contract

- [x] 2.1 `scripts/liveness_policy.py`: `DECISION_GAP_ALARM_MIN = 5`.
- [x] 2.2 `scripts/wake_contract.py`: ONE `decision_turn` metric + klog
  row per turn; `wake_gap_alarm` on the gap/latency bound; no scheduler.
- [x] 2.3 `scripts/event_loop.py` `_mdp_step` and
  `scripts/decide_face.py` `decide_once` record the turn.
- [x] 2.4 `scripts/event_taxonomy.py`: register the two emit words.

## 3. GREEN — cost attribution + breaker

- [x] 3.1 `hooks/cost_input_capture.py`: analysis = worker
  input + cache + output; `analysis_total_tokens`; blind-sample
  suppression; `breaker_verdict` with `COST_BREAKER_K = 2.0`.
- [x] 3.2 `scripts/experiments/rc1_econ_replay.py`: the same arithmetic
  in the canonical SQL and stdlib twin.
- [x] 3.3 `scripts/runtime_switches.py`: `KUNGLAO_COST_BREAKER` (ON) and
  `KUNGLAO_COST_BREAKER_K` (2.0).
- [x] 3.4 `hooks/worker_budget_sinks.py`: `check_cost_breaker` in the
  battery + `REJECT_FIXES['costbreaker']`.

## 4. GREEN — envelope v2 emitters

- [x] 4.1 `scripts/decide_face.py`: the chain plan's dispatch action
  carries the v2 action tuple; the step description names v2.
- [x] 4.2 `scripts/e2e/model.py`: `DispatchRequest` serializes a v2
  envelope with the tuple.
- [x] 4.3 `scripts/e2e/checkpoints.py`: worker / verifier / redteam /
  distill / expand emitter faces emit the tuple (`control` included).
- [x] 4.4 `scripts/blind_gate.py`: the redteam remediation sample is v2
  with the tuple.

## 5. DISCLOSURE + SPEC

- [x] 5.1 `references/orchestration/dispatch-protocol.md` — v2 emitter
  contract.
- [x] 5.2 `references/orchestration/operational-mechanics.md` — 5-minute
  wake alarm + cost breaker.
- [x] 5.3 `skills/kunglao-agent/SKILL.md` — envelope sample v2 (cap
  respected) and the breaker/wake line where it fits.
- [x] 5.4 `scripts/README.md` — register `wake_contract.py`.

## 6. VERIFY

- [x] 6.1 Targeted suites green.
- [x] 6.2 `devkit/quality_gates.py 1 3 4 8 9 11 --quiet`.
- [x] 6.3 `deploy_manifest.py --write` LAST, then `--verify`.
- [x] 6.4 `openspec validate issue-1197-control-plane-cadence --strict`.
- [x] 6.5 ruff, comment/silent lints, `--cached --check`.
