# issue-1177-envelope-settle-ledger — tasks

## 1. RED

- [x] 1.1 Write `tests/test_envelope_settle_1177.py`: the leaked-row
  settle scenario (gate rejects -> one settle -> gate passes, terminal and
  triage rows land), explicit-id settle, other-row preservation, the
  exact command in the reject guidance.
- [x] 1.2 Death-aware reconcile scenarios: dead in-progress status, fresh
  status, leaked row with no status file, dead plan-only slot.
- [x] 1.3 Timer scenarios: non-rollout registration arms a row with a
  tier-derived base; claim-transition id already armed -> skipped; terminal
  cancels; wake CLI accepts the registration id; tier-wall mapping.
- [x] 1.4 Capture the RED run.

## 2. GREEN — settle face and rebuild

- [x] 2.1 `scripts/worker_death.py`: `is_dead(mtime, now)` predicate.
- [x] 2.2 `hooks/worker_budget_gates.py`: public `write_active_workers`
  and `emit_envelope_timeout` wrappers; the tier-envelope reject reason
  names the sanctioned command.
- [x] 2.3 `scripts/reconcile_workers.py`: death-aware rebuild; settle
  selection (id / over-envelope), terminal row, timeout triage, settle
  telemetry row, segment rewrite; CLI with `--settle` /
  `--settle-over-envelope` / default rebuild.
- [x] 2.4 `hooks/worker_budget_sinks.py`: the envelope `additionalContext`
  names the command; registration helper arms the timer; the terminal
  helper cancels it.

## 3. GREEN — timer coverage

- [x] 3.1 `scripts/rlvr/rollout_timer_host.py`: `base_estimate_min`
  passthrough on `arm_for_dispatch`, `worker_rollout_id`,
  `arm_for_registration` (existing-armed-row skip), `cancel_worker_timers`.
- [x] 3.2 Sinks wiring: registration site calls
  `_arm_registration_timer`; the `remove_worker` caller calls
  `_cancel_registration_timer`.

## 4. Disclosure and verification

- [x] 4.1 `scripts/README.md` rows for reconcile and worker_death.
- [x] 4.2 `skills/kunglao-agent/SKILL.md` settle command + timer routing
  (<= 40,960 bytes).
- [x] 4.3 `references/orchestration/operational-mechanics.md` timer
  coverage and settle procedure.
- [x] 4.4 Run the new module + the related suites (worker_budget,
  round_closure, event_loop, settlement, reconcile, envelopes, timer):
  336 passed, 1 skipped.
- [x] 4.5 Run the skill pin universe (`grep -rl 'skills/kunglao-agent'
  tests/`): 191 passed, 111 skipped; `devkit/quality_gates.py 1 3 4 8 9
  --quiet` ALL-PASS; clean-index wiring mode 9/9 wired; ruff clean;
  `git diff --cached --check` clean.
- [x] 4.6 Regenerate the deploy manifest last (`--write` -> `--verify`):
  678 entries verified.
