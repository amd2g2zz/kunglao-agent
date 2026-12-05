# issue-1105-trajectory-freeze — tasks

## 1. RED

- [x] 1.1 Write `tests/test_trajectory_freeze_1105.py`: the four
  frozen-face refusal tests, the mechanical-survival pins (step-record
  row, barrier lift, waste pricing, stash write), and the
  DEPRECATED-registry test.
- [x] 1.2 Capture the red run (frozen faces still serving) to
  `.claude/PRPs/relay/evidence/v016-rc4/1105-freeze/red.txt` under the
  pytest lock protocol.

## 2. GREEN — frozen faces

- [x] 2.1 `incremental_reward.py`: `DEPRECATED = True`, freeze block,
  `append_transition` refusal (None + ONE warn, stash intact), body
  preserved verbatim as `_frozen_append_transition`.
- [x] 2.2 `l1_value.py`: `DEPRECATED = True`, freeze block,
  `record_terminal_return` refusal (`reason: "frozen"`), body
  preserved as `_frozen_record_terminal_return`.
- [x] 2.3 `step_grain.py`: `DEPRECATED = True`, freeze block,
  transition leg cut (mechanical stash consumption keeps the barrier
  semantics), credit leg cut (evidence window + derived legs keep
  their eval-gate faces).
- [x] 2.4 `episode_settle.py`: `DEPRECATED = True`, freeze block,
  `MissionSettleFrozen` + refusal before any register read, body
  preserved as `_frozen_settle_mission`.

## 3. GREEN — call-site cuts

- [x] 3.1 `scalar._bank_l1_rollout_return`: cut the
  record_terminal_return call (no-op face; no-refire pin intact).
- [x] 3.2 `prediction_ledger.settle`: cut the launch stash +
  transition close; return the settled ledger row; drop the ir import.
- [x] 3.3 `settlement_scorer.record_settler_cost`: cut the
  append_transition booking (None); drop the ir import.
- [x] 3.4 `e2e/checkpoints.py`: cut the #539 PR-1 transition block,
  `_record_verify_launch`, the `_record_verify_settle` close; keep the
  dispatch record_launch (mechanical).
- [x] 3.5 `hooks/round_closure.py`: docstrings name the cut.

## 4. Verification

- [ ] 4.1 `uv run python devkit/governance_binding.py` — all green.
- [ ] 4.2 Legacy tests updated to the freeze (updated, not deleted).
- [ ] 4.3 Full `uv run pytest -q` green (lock protocol).
- [ ] 4.4 `node .gitnexus/run.cjs detect_changes` from the main
  checkout — no out-of-scope symbols.

## 5. Governance

- [x] 5.1 OpenSpec change recorded (owner ruling 2026-11-28, #1105).
- [ ] 5.2 `npx openspec validate issue-1105-trajectory-freeze --strict`
  exits 0.
- [ ] 5.3 No commit (implementer leg never commits; integrator owns
  the PR).
