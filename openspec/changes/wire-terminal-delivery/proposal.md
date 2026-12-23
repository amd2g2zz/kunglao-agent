# Proposal: wire-terminal-delivery — the terminal judgment delivers

## Why

`scripts/verdict_scorer.py::score_workspace` had zero production callers: its
CALLS in-edges were its own `main` and tests. Two live runs ended with no
`evidence/verdict.json` and no task-level delivery (cc-cleanner: 16 PROVEN
facts, no verdict; bench: 14 facts, session ended at "stalled 2"). The only
completion interlock, the Stop-hook shim, was activation-gated: its 30-minute
TTL expired during the loop's own idle gaps ("hooks asleep" 34 min / 242 min
before the end), and a Stop with queued claims passed silently. The action
space has no delivery arm, and "CONVERGED → deliver" was prose in a comment.

Issue #1199. Owner constraint: the completion fix is **block-on-stop with a
loud refusal** when undelivered work exists — not a silent pass and not
auto-renewal (#613: expiry stays loud and orchestrator-owned).

## What Changes

- **A production terminal delivery face** (`scripts/rlvr/terminal_delivery.py`)
  runs on the decide face's terminal judgment (converged / budget exhausted /
  refs-empty) and on the listen loop's exit: oracle cadence →
  `verdict_scorer.score_workspace` → `evidence/verdict.json` (analysis_verdict
  schema v11) → `completion_gate.judge` → task rollout rows carrying
  `oracle_verdict` → a durable loud `runs/terminal-delivery.json` record.
  Deterministic code; no LLM in the loop.
- **Partial delivery**: a queue that cannot settle (non-terminal claims at
  Stop) is delivered as a PARTIAL verdict — per-PQ `answered`/`gap` entries
  and `analysis_verdict.unresolved` — plus a loud terminal record and one
  unified-log row per claim. The session never ends silently at "stalled N".
- **The completion interlock is TTL-independent for queued work**: with
  non-terminal claims, the Stop shim runs the partial delivery and refuses
  with a new registered exit code `UNDELIVERED = 8`. This applies whether the
  activation is active or expired. Expiry keeps its #613 semantics (one-shot
  slept marker + warning, no auto-renew); an explicit pause and a delivered
  mission still pass.
- **Loop exit semantics**: the terminal phase is explicit at both exits
  (`decide_once` and `_decision_step`). `ACTION_SPACE` gains no arm — the
  terminal judgment already owns the stop; it now performs its delivery.
- **Instruction surface**: the rc=20 row names the delivered artifacts and
  the queued-claim refusal (under the 40,960-byte skill cap).

## Capabilities

### New Capabilities

- `terminal-delivery`: the terminal delivery phase (verdict/judge/task-row/
  terminal record), its partial mode, and the TTL-independent Stop interlock.

### Modified Capabilities

- (none)

## Impact

- `scripts/rlvr/terminal_delivery.py` (new) — the delivery face.
- `scripts/rlvr/__init__.py` — the package line + export.
- `scripts/event_loop.py` — `terminal_deliver` and the loop-exit call.
- `scripts/decide_face.py` — the decide face's terminal delivery call.
- `hooks/completion_gate.py` — the queued-work interlock (`UNDELIVERED`).
- `scripts/hook_exit_codes.py` — `ExitCode.UNDELIVERED = 8` + semantics.
- `skills/kunglao-agent/SKILL.md` — rc=20 disclosure.
- `tests/test_terminal_delivery_1199.py`, `tests/test_hook_exit_codes.py`.
