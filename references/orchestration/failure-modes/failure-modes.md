# kunglao-agent failure modes (F1-F18) - INDEX

The 18 failure modes are split into 3 domain files (progressive disclosure):

| Domain | F-rows | File |
|---|---|---|
| Lifecycle (dispatch / wake / single worker / playbook) | F1-F6 | [`failure-modes-lifecycle.md`](failure-modes-lifecycle.md) |
| Monitoring (worker help / self-doubt / state discipline) | F7-F13 | [`failure-modes-monitoring.md`](failure-modes-monitoring.md) |
| State (plan-files / blockers / drift) | F14-F18 | [`failure-modes-state.md`](failure-modes-state.md) |

## When to load which

- User reports dispatch issues (stuck, idle, re-issuing) -> load `failure-modes-lifecycle.md`
- User reports premature-termination (declared "done" with open items, cost-as-stop-reason, self-invented tiers like note-level/deferred) -> load the "Termination failures" section of `failure-modes-lifecycle.md` (#54; detector: `scripts/premature_termination_detect.py`)
- User reports worker-level problems (false PROVEN, ignored help, backtrack needed) -> load `failure-modes-monitoring.md`
- User reports a NEGATIVE conclusion (not-on-path / does-not-exist) inferred from a dynamic miss under a self-reported env fault -> load the "Environmental negative-evidence downgrade" section of `failure-modes-monitoring.md` (#56; gate: `scripts/blind_gate.py::check_inference_blind_scope`; generalizes #48)
- User reports plan/status/progress issues (stale blockers, drifted plan) -> load `failure-modes-state.md`

## Summary table (all 18 rows)

| ID | Symptom | Domain | Self-check question | Blocker |
|----|---------|--------|---------------------|---------|
| F1 | Idles with slots free, never dispatches next claim | are you idling with slots free? (slots<3 and open_claims>0 -> dispatch now) | - | B1a |
| F2 | Never registers the event-loop listener | did you register the listener? (>=1 worker in flight or >=1 OPEN claim -> a live listener process required; a dispatch is REJECTED unless `event_loop.listening(ws)`) | - | B1a |
| F3 | Only pings last-dispatched worker | did you check ALL registered workers, not just last-dispatched? (for worker in registry, no short-circuit) | - | B1d |
| F4 | Doesn't re-plan based on subagent return | did you re-read worker output + re-run priority_ratio.py? (every worker return -> re-plan) | - | B1b |
| F5 | Dead-worker / zombie wait | did you cross-check worker_budget active_workers + TaskList? (dead worker = post_check missing + liveness gone) | - | B1c |
| F6 | Discards the chain's family playbook, forks methods mid-chain | does the plan name the family's references/methods/ playbook, and is a different approach routed to a NEW chain? | - | (self-violation) |
| F7 | Orchestrator ignores worker help_request | has the worker been waiting >5 min without your response? (active_intervention.py gate) | - | B1d |
| F8 | Self-confident false PROVEN | verifier_id != worker_id? (no self-stamp; F-8 anti-pattern) | - | B1g |
| F9 | Cost warning interrupts workflow | are you at tier=advisory / pause_non_essential / HARD_PAUSE? (cost_gate.py output) | - | B1h |
| F10 | Hook noise (all hooks always on) | did you check is_active() before running? (hook_activation.py) | - | B1i |
| F11 | Stuck worker doesn't backtrack | did you require ## backtrack section? (stuck > 20 min -> backtrack_gate.py) | - | B1j |
| F12 | Workers do repeat work, no reuse | did you cite existing fact or justify fresh? (reuse-before-recompute rule) | - | B1k |
| F13 | Orchestrator fan-wen (should I dispatch?) | are you about to ask user? (NO - see F-13: just decide) | - | B1k (self-redirect) |
| F14 | Stale blockers not pruned | is this blocker still active? (closed claim -> stale_blocker_prune.py) | - | B1n |
| F15 | OPEN claims hours old, equal priority | is this claim STALE? (>24h no activity -> claim_expiry.py) | - | (priority demote) |
| F16 | No visual progress indicator | did you emit progress_report.py? (visual progress on each wake) | - | - |
| F17 | Plan vs reality drift | is plan in sync with reality? (5 drift types -> plan_drift_detector.py) | - | B1o |
| F18 | State management overall | did you run F14-F17 on each wake? (integrated state management) | - | - |

## Run all enforcement gates (orchestrator wake loop)

```bash
python scripts/progress_report.py <ws> && \
  python scripts/stale_blocker_prune.py <ws> --dry-run && \
  python scripts/claim_expiry.py <ws> && \
  python scripts/plan_drift_detector.py <ws>
```

### Implementation-Bug Class (S3 #132)

See `failure-modes-state.md` § "Implementation-Bug Class" for script-level bug
patterns (state drift, race conditions, schema mismatch, phantom entries).
These complement the F1-F18 LLM-behavior taxonomy.
