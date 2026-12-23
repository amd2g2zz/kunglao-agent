# Design: wire-terminal-delivery

## The seam decision

Three candidate seams were evaluated against the live failure:

1. **Decide-face terminal state (CHOSEN, primary).** `decide_face.decide_once`
   already orders "the terminal judgment first (the loop's only stop
   condition)"; the failure was that the terminal judgment only printed and
   returned rc 20. The delivery runs there and in the listen loop's
   `_decision_step` terminal branch (one shared `event_loop.terminal_deliver`).
   It is the only place where "the loop is terminal" is decided, it is
   deterministic, and it has the workspace path without a subagent. EVERY
   loop exit calls that one shared face: the terminal branch, the decide
   face's refs-empty returns after a chain/action step, and the listener's
   pre-loop and poll-beat refs-empty exits. The delivery judgment gates it
   (`terminal_delivery.delivery_due`): an initialized mission whose register
   is fully terminal but has no completed delivery owes the FULL delivery —
   the refs-empty shape the Stop interlock cannot catch (`owed=False`); an
   already-delivered mission is skipped (idempotent); a register with open
   claims is delivered PARTIALLY only at a terminal-by-judgment exit
   (converged / exhausted / budget), never at a refs-empty exit whose refs
   read already said no non-terminal claim remains.
2. **Stop hook (CHOSEN, safety net / partial mode).** The Stop shim is the
   only completion interlock and fires exactly when a session tries to end.
   It owns the stalled/undelivered case: queued claims with no terminal
   delivery are delivered PARTIALLY and the stop is refused. The shim is
   activation-gated, so the queued-work check is made TTL-independent: expiry
   may no longer silence delivery (explicit pause still passes).
3. **Round closure (REJECTED).** `hooks/round_closure.py` is SubagentStop —
   per-round, not task-terminal; running a task verdict there would deliver
   mid-mission and multiply verdicts per round.

`ACTION_SPACE` is unchanged: delivery is a terminal PHASE, not a policy arm
(there is no decision left to sample once the loop is terminal).

## Delivery pipeline (deterministic)

1. **Oracle cadence** (`oracle_cadence.run_cadence`, cwd pinned to the
   workspace): the mechanical reward channel's own face supplies
   `runs/oracle-status.json`, the machine source of the task row's
   `oracle_verdict` signal. No armed cases → no-op; a refusal is recorded,
   never fabricated.
2. **Verdict** (`verdict_scorer.score_workspace`): the v11 doc is written to
   `evidence/verdict.json` with an additive `delivery` marker (trigger,
   partial, undelivered claims). Input problems (`None` verdict) leave no
   file and record a `blocked` terminal record.
3. **Judge** (`completion_gate.judge` on `task-oracle.yaml`, workspace_path
   defaulted): rc + reason are recorded in the terminal record.
4. **Task rows** (`reward.emit_unified_rows`) for every terminal claim, so
   `task_signals` carries `oracle_verdict` from the machine source.
5. **Loud record**: `runs/terminal-delivery.json` (schema
   `terminal-delivery/1`, status delivered/partial/blocked/failed) and one
   `kunglao_log` row per claim naming the partial state.

## Completion interlock semantics

- `undelivered(ws)` is true only for an initialized mission (task_spec
  present) whose register still has non-terminal claims. Unreadable/absent
  inputs stay with the existing judge faces.
- At Stop: if queued claims exist and the hook is active OR the activation
  is expired → partial delivery, `warn` (stderr) + block JSON, exit
  `UNDELIVERED = 8`. No renewal, no state write (#613).
- Explicit pause (`paused_hooks` / `user_override: off`) and a delivered
  mission with an expired activation keep the old pass-through. An explicit
  pause outranks the expiry window: the operator's opt-out passes even when
  the activation has since expired, while expiry keeps its own one-shot
  warning face (#613).
- Second-stop adjudication, oracle checks, notes/summary gates and the
  production terminal settlement keep their existing precedence and faces.

## Failure posture

The delivery never raises into the loop or Stop faces. Every phase is
explicit: a scoring failure records `blocked`; a failed write records
`failed`; both print one loud stderr line and the Stop refusal carries the
delivery status. Silent success is not an available state.

## Non-goals

- No LLM judgment in delivery (existing deterministic faces only).
- No auto-renew of hook activation (#613 owner ruling).
- No new `ACTION_SPACE` arm.
- No change to the oracle runner's admission semantics.
