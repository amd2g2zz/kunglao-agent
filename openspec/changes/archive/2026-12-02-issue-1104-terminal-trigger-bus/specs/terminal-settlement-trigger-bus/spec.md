# Spec Delta — terminal-settlement-trigger-bus (issue #1104)

## ADDED Requirements

### Requirement: the transition layer SHALL emit the settlement event

Every APPLIED claim transition whose edge lands in `status_defs.TERMINAL`
MUST emit one `claim_settled` ledger row through
`register_proven_gate.emit_settlements` with actor `claims_store:<event>`,
regardless of whether the register was rewritten by an Edit/Write tool call
or by the store. A transition that is refused (the settlement wall, an
illegal edge, an unknown claim) MUST emit nothing. The emission MUST be
fail-open: it never moves the applied transition.

#### Scenario: a store-minted settlement wakes the bus

- **WHEN** `claims_store.apply` applies `settle_refuted`
  (IN_PROGRESS -> REFUTED) — no Edit/Write tool call involved
- **THEN** exactly one `claim_settled` row lands with actor
  `claims_store:settle_refuted` and detail `{from: IN_PROGRESS,
  to: REFUTED}`

#### Scenario: the settlement wall stays closed and silent

- **WHEN** `settle_proven` is applied without a verification record
- **THEN** the transition is refused (fail-closed) and no
  `claim_settled` row is emitted

#### Scenario: non-terminal churn emits nothing

- **WHEN** the `dispatch` event applies OPEN -> IN_PROGRESS
- **THEN** no `claim_settled` row is emitted

#### Scenario: the write_guard producer keeps its row shape

- **WHEN** `emit_settlements` is called from the register-carrier ALLOW
  path without the actor argument
- **THEN** the emitted row's actor is `hook:write_guard` (byte-identical
  to the pre-change shape)

### Requirement: the terminal sweep SHALL run on its pending set

The `notes_rollup` mechanism MUST be gated on its own pending set
(terminal claims lacking their ledger rollup row — gate
`terminal_pending`), NOT on the ledger event bus: an empty event batch
MUST NOT silence the sweep while a terminal claim pends, and a
fully-swept register MUST skip the sweep (no tick-cadence wall tax).

#### Scenario: empty event batch with a pending terminal claim

- **WHEN** the workspace register holds a terminal claim with no rollup
  row and the ledger event bus consumed zero wake-class rows
- **THEN** the scheduling pass runs `notes_rollup` and the sweep fires
  for the pending claim (a `rollup_sweep` row lands)

#### Scenario: nothing pending skips the sweep

- **WHEN** every terminal claim already carries its rollup row
- **THEN** the gate skips `notes_rollup` without spawning a subprocess

### Requirement: the stop boundary SHALL resolve the worker outcome by claim binding

The round-closure worker outcome MUST consider every
`runs/worker-status-*.md` file that binds the pending claim through its
structured `- claim: <claim>` line, in addition to the claim-named and
retry-suffixed candidates; the newest file (mtime) decides across naming
shapes; a file that binds no matching claim MUST NOT enter the
candidates; no candidates with a status token settle as `completed`
(fail-open, unchanged).

#### Scenario: the worker-id-named status file decides

- **WHEN** the dispatch face wrote `runs/worker-status-w1.md` carrying
  `- claim: C-004` and the last `status:` token `blocked`
- **THEN** the settled step's outcome is `blocked` (not the fail-open
  `completed`)

#### Scenario: a foreign worker's log never hijacks the outcome

- **WHEN** `runs/worker-status-w2.md` binds claim C-OTHER and the pending
  claim is C-004 with no matching file
- **THEN** the outcome settles as `completed`

### Requirement: the stop boundary SHALL scan the launch-stash namespace

Every SubagentStop self-check MUST scan `runs/dispatch-launch-*.json` for
orphan stashes (no transitions row for the stash's (claim, action_type))
via `incremental_reward.sweep_orphan_launches`, in its own fail-open cage.
The scan is read-only: it MUST NOT consume, settle or delete any stash
(the #799 fail-closed refusal for legacy unsealed stashes is untouched —
no backfill).

#### Scenario: an unconsumed stash is named loudly at the stop

- **WHEN** a SubagentStop fires while an unconsumed launch stash exists
  (e.g. a legacy unsealed stash the settle refused fail-closed)
- **THEN** the sweep names the orphan in ONE loud warn
  (op `incremental_reward.sweep_orphan_launches`) and the stash file is
  still on disk

#### Scenario: a scan fault never disturbs the stop path

- **WHEN** the sweep raises
- **THEN** the closure still returns rc 0 and the closure row still lands

### Requirement: the stop boundary SHALL carry the scalar settlement pass

Every SubagentStop self-check MUST run the scalar settlement pass
(`settle_round_credit.run` — dispatches assembled from the terminal claim
set) in its own fail-open cage, after the settle and sweep faces. The
pass banks the #433 ladder credit into the matching Q cell
(`q-cell-obs` with `source: settlement`) and keys the cross-task
posterior store row; the tick-host `credit_settle` mechanism row stays
(idempotent behind scalar's settlement-presence guard).

#### Scenario: the full sanctioned chain banks at the stop

- **WHEN** a claim runs the sanctioned chain in one session (dispatch
  observation row, dispatch-ledger rows, a store-minted terminal
  settlement) and the session stops
- **THEN** a `q-cell-obs` row with `source: settlement` lands for the
  dispatch and the cross-task posterior store carries the row keyed by
  the dispatch id

#### Scenario: a settlement-pass fault never disturbs the stop path

- **WHEN** the settlement pass raises
- **THEN** the closure still returns rc 0 and the closure row still lands

### Requirement: the trigger-bus faces SHALL carry liveness fingerprints

The three faces MUST be registered in `devkit/liveness_fingerprints.json`
(`store-settlement-event`, `terminal-sweep-pending`,
`orphan-sweep-loud`) with their human-readable rows in
`devkit/docs/liveness_fingerprints.md`.

#### Scenario: the fingerprints resolve against a replay workspace

- **WHEN** the liveness gate evaluates the three fingerprints on the
  fixed trigger bus's replay workspace
- **THEN** all three pass (the store event row, the rollup_sweep row and
  the orphan-sweep warn row each name their face's evidence)

### Requirement: the measured failure class SHALL ship as a replay fixture

The #1104 failure class MUST ship as a synthetic production-shape fixture
(`devkit/production_shapes/terminal-settlement-1104.json`) whose
registered assertion replays the empty event bus + pending terminal claim
through the fixed trigger bus and requires a polarity-bearing settlement.

#### Scenario: the replay fixture settles with polarity

- **WHEN** the production-replay gate replays the terminal-settlement-1104
  fixture through the registered assertion
- **THEN** the pending-set gate opens on the empty event batch, the sweep
  fires the pending claim only, and the rollout ledger carries the task
  row with band SETTLED_RED
