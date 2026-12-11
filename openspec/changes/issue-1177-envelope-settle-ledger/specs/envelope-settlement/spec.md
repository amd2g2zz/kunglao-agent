# envelope-settlement delta — issue-1177-envelope-settle-ledger

## ADDED Requirements

### Requirement: A sanctioned settle command repairs the admission ledger

`scripts/reconcile_workers.py` SHALL expose `--settle <worker_id>` and
`--settle-over-envelope` as the sanctioned face for clearing an
over-envelope or zombie worker. The face SHALL land or reuse the
admission gate's one `envelope_timeout` terminal row, SHALL classify the
timeout through `rlvr.timeout_triage`, SHALL remove the worker's
`analysis_state.txt [active_workers]` entry through the same segment
writer the dispatch gates use, and SHALL print what it settled.

#### Scenario: a leaked row no longer wedges dispatch admission

- **WHEN** `analysis_state.txt [active_workers]` carries a worker row whose
  terminal hook never fired and whose wall exceeds its tier envelope
- **THEN** `check_tier_envelope` rejects with a reason naming
  `--settle-over-envelope`
- **AND** one `--settle-over-envelope` run clears the row
- **AND** the next `check_tier_envelope` passes
- **AND** exactly one `envelope_timeout` row and one `worker_settled` row
  exist for the worker

#### Scenario: explicit id settle is honest about the overrun dimensions

- **WHEN** `--settle <worker_id>` names a worker inside its envelope
- **THEN** the row is cleared and the terminal row reports no exceeded
  dimension (never a fabricated overrun)

### Requirement: The rebuild excludes dead workers

The `[active_workers]` rebuild SHALL treat a worker whose status file (or
plan-only slot) is silent beyond
`liveness_policy.DEAD_WORKER_MINUTES` as inactive. The predicate SHALL be
`worker_death.is_dead`, shared with the death-event path.

#### Scenario: a silent in-progress status does not resurrect a slot

- **WHEN** `runs/worker-status-*.md` says `in-progress` and its mtime is
  older than the death line
- **THEN** `reconcile_workers` reports zero active and the rebuilt
  `[active_workers]` segment is empty

#### Scenario: a fresh in-progress status stays active

- **WHEN** the status file is inside the death line
- **THEN** the worker remains in `[active_workers]`

### Requirement: Every registered dispatch owns one one-shot timer

Worker registration SHALL arm a one-shot rollout timer for every
registered dispatch, including dispatches that do not transition a claim.
The base estimate SHALL derive from the worker's tier envelope wall cap.
A dispatch ledger id that already owns an armed timer SHALL NOT be
double-armed by the registration face. The worker terminal path SHALL
cancel the worker-derived timer and the claim's latest committed dispatch
timer.

#### Scenario: a non-rollout dispatch arms and can be woken

- **WHEN** a redteam / remediation / probe dispatch registers a worker
- **THEN** a `rollout-timer/1` armed row exists under the worker-derived
  rollout id, with the tier-derived base estimate
- **AND** `rollout_timer_wake.py --wake <rollout_id>` fires it at its
  deadline

#### Scenario: a claim-transition dispatch keeps its single timer

- **WHEN** the dispatch commit already armed the dispatch ledger id
- **THEN** the registration face reports `skipped` and the ledger still
  holds exactly one timer for that dispatch

#### Scenario: the terminal path leaves no orphan timer

- **WHEN** the worker row is removed at its terminal hook
- **THEN** the worker-derived timer is canceled and its wake contract is
  removed

### Requirement: The envelope remedy names the executable command

The tier-envelope reject reason and the `additionalContext` guidance SHALL
name the sanctioned settle command; a remedy without a command face is not
an acceptable disclosure.

#### Scenario: the rejection is actionable

- **WHEN** `check_tier_envelope` rejects an over-envelope worker
- **THEN** the reason contains `reconcile_workers.py` and
  `--settle-over-envelope`
- **AND** `REJECT_FIXES["envelope"]` names both
  `--settle-over-envelope` and `--settle <worker_id>`
