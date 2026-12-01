# Design

## Context

Owner-approved observability card: light up the four dark modules at
their DECISION points, not every line. Class: observability only — zero
behaviour change to scoring, timing, scheduling, or extraction.

## Goals / Non-Goals

Goals: one loud row per ruling / budget transition / slot decision /
regen, each one-grep diagnosable from `runs/logs/kunglao-*.jsonl`.

Non-Goals: changing any decision branch, adding a retry, altering the
score, the timer state machine, the selection, or the CSV bytes.

## Decisions

### 1. Additive-only envelope

Every emit is wrapped in the rlvr fail-open envelope (lazy
`import kunglao_log`, try/except warning face): a logging failure
degrades to a stderr warning. `settle_blind` emits on every exit path
except the no-workspace refusal (nothing to log into); the timer emits
after its lock releases; `select_batch` emits only when the caller
passes a workspace (default None keeps every existing call shape pure);
`extract` emits after the CSV is written.

### 2. One word per face, refusal rails as data

Six new EMIT_ACTIONS words (settlement_ruled, rollout_budget_armed,
rollout_budget_expired, rollout_budget_canceled, slot_decision,
triples_regenerated), registered and sorted. Free text rides `detail`
as JSON; the refusal rail additionally lands in `matched_rule` (the
gate-rule field a REJECT face matches).

### 3. Refusal-rail vocabulary

blind_gate (the exclusion wall before the validator), cost_binding (a
settler cost without its claim), citation_wall (unresolved citations),
verdict_doc (a malformed or empty verdict document), ledger_write (a
duplicate or unknown rollout). Derived from the validator stack's own
result; no new judgment.
