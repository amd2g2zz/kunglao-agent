# issue-1197-control-plane-cadence — the loop wakes on work, not on a poll

## Why

A real 9h22m run produced only 14 decision turns (inter-turn gaps 1–93
min, median 22). Worker completions and fired deadlines were already
produced on the event bus (`settle.appended` / `worker.completed` from
the SubagentStop closure, `worker.reap-window` from the one-shot
deadline), but nothing measured or enforced the one-shot wake contract;
the orchestrator sampled the work plane once per ~40 min. The same run's
cockpit alarms reported `analysis=0` (the denominator counted worker
output only, excluding the 198M worker input tokens that are the actual
analysis-side spend), and the bench dispatch ledger showed emitter paths
still shipping envelopes without the v2 action tuple.

Owner scope adjustment (2026-12-11): this card is the control plane only.
The stalled-terminal delivery face moved to #1199. No new periodic
mechanism: #613 and the retired heartbeat/cron stack stay retired.

## What Changes

- **One-shot wake instrumented** — the decision loop records ONE
  `decision_turn` row per consumed event/decision (metric row +
  canonical klog row) and raises `wake_gap_alarm` when the inter-turn gap
  exceeds 5 minutes while dispatchable work exists, or when a wake
  event's event→decision latency exceeds the same bound. It schedules
  nothing: no cron, no tick, no renewal.
- **Cost attribution corrected** — the cockpit analysis side becomes the
  worker spend (input + cache reads + output), not output alone; the
  machine:analysis ratio is computed over that total and the alarm is
  suppressed while there is no analysis sample (`analysis_blind`), never
  reported as a 1e7 ratio over analysis=0.
- **Control-plane circuit breaker** — `machine <= analysis × k` is
  enforced at dispatch admission as a runtime-switched policy with a
  recorded constant `k = 2.0`; a tripped breaker refuses the dispatch
  with the named reason `worker_budget.costbreaker` and a durable
  dispatch-reject row (never silent).
- **Envelope v2 emitter lockout** — every lawful emitter face (decide-face
  run_chain dispatch plan, e2e worker/verifier/redteam/distill/expand
  dispatch_act prompts, `DispatchRequest` serialization, blind-gate
  redteam remediation) emits `action_type` / `context_recipe` /
  `verification_mode` / `control` on a version-2 envelope, pinned by a
  per-path test matrix and an end-to-end decide → dispatch → worker-start
  scenario through the real admission battery.
- **Disclosure** — dispatch-protocol and operational-mechanics references
  state the v2 emitter contract, the 5-minute wake alarm and the breaker.

## Non-goals

- No periodic wake, no cron, no TTL auto-renew (A13's guards stand).
- No stalled-queue terminal delivery (owned by #1199).
- No change to the v1 read posture: v1 envelopes stay parseable for
  historical replay; only the EMITTER side is locked to v2.
