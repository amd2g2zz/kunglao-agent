# issue-1177-envelope-settle-ledger — one settle face, one worker ledger, one timer per dispatch

## Why

A live run wedged dispatch admission: a worker row leaked into
`analysis_state.txt [active_workers]` because its terminal hook never
fired, and the envelope gate rejected every dispatch on that row while
the reconciliation face reported "0 active" from a different ledger
(worker status files). There was no sanctioned command that repaired the
ledger the admission gates actually read.

The same run exposed a second contract gap: the one-shot deadline timer
was armed only at a successful claim transition, so redteam / remediation
/ probe dispatches — which never transition a claim — had no timer at
all. Their overrun was surfaced only at the next admission check, up to
an hour late.

## What Changes

1. **The settle face is a real command** —
   `scripts/reconcile_workers.py <ws> --settle <worker_id>` and
   `--settle-over-envelope` identify the worker, land or reuse the
   admission gate's ONE `envelope_timeout` terminal row, classify the
   timeout through `rlvr.timeout_triage` (verdict + its lawful memory
   landing), remove the `[active_workers]` entry through the same segment
   writer the gates use, emit one `worker_settled` row, and print what was
   settled. The default CLI action is the rebuild.
2. **The rebuild is death-aware** — a worker whose status file (or
   plan-only slot) is silent beyond
   `liveness_policy.DEAD_WORKER_MINUTES` no longer counts as active. The
   predicate lives in `worker_death.is_dead` and is consumed by
   `reconcile_workers`, so the rebuild and the death-event path share one
   line.
3. **The envelope gate remedy names the command** — both the gate reason
   and the `additionalContext` guidance name the exact sanctioned settle
   command instead of "stop the worker / reconcile".
4. **Every registered dispatch owns a timer** — the worker registration
   site arms a one-shot deadline via
   `rlvr.rollout_timer_host.arm_for_registration`, with a tier-derived
   base estimate. Claim-transition dispatches keep their dispatch-id
   timer; when that row is already armed the registration face skips (no
   double-arm). The worker terminal path cancels both candidate ids, and
   `scripts/rollout_timer_wake.py --wake <id>` accepts the registration
   id.
5. **Disclosure** — the main skill and the operational-mechanics
   reference route to the settle command and state the timer coverage.
   The skill entry file stays under the 40,960-byte cap.

## Out of scope (named)

- No change to the claim-transition arming path
  (`claims_store.commit_dispatch` keeps the dispatch ledger id).
- No change to the tier envelope values or the admission gate's
  enforcement posture.
- The timeout triage's memory landings are recorded on the settle row;
  landing them into the learning memories is a separate consumer face.

## Impact

- Affected surfaces: `scripts/reconcile_workers.py`,
  `scripts/worker_death.py`, `hooks/worker_budget_sinks.py`,
  `hooks/worker_budget_gates.py`,
  `scripts/rlvr/rollout_timer_host.py`, `scripts/README.md`,
  `skills/kunglao-agent/SKILL.md`,
  `references/orchestration/operational-mechanics.md`.
- New test module: `tests/test_envelope_settle_1177.py`.
- Deployed surface: the deploy manifest is regenerated last.
