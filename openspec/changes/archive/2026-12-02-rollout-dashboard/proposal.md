# Proposal

## Why

The display split reserves the deep-dive job for an opt-in dashboard:
full history, credit audit trail, curves, and chain drill-down. Today
the data exists only as append-only ledger rows with no human surface —
the HUD carries one line of NOW state and the TUI a bounded timeline,
so an audit question ("why did this chain settle at 0 credit?", "which
claims are bouncing off the dispatch gate at the retry bound?") needs
raw jq over four consolidated files. The rows are durable and
append-only, which makes the surface a pure read: no writer changes, no
new storage, and the full history replays from day one by
construction — enabling the dashboard mid-task must not blank the
past.

## What Changes

- **The read face** (`scripts/rlvr/dashboard.py`): `collect(ws)`
  joins the consolidated ledgers into one `dashboard-doc/1` snapshot —
  ACT (open chains + in-flight steps), CHAINS (per rollout chain:
  rounds/steps/terminal state/credit columns + full step drill-down),
  CURVES (the winrate face reused verbatim + steps-to-settle over the
  settlement-grain rows), EVENTS (bounded settlement/refusal/promotion
  tail), ATTENTION (ranked ≤ 3: exhausted reject streaks, budget
  overrun, posterior-frozen keys, censored rollouts).
- **The render face**: `render_html(doc)` produces one self-contained
  `runs/dashboard.html` — stdlib-only HTML/CSS, no script element,
  monochrome-safe (state rides the fixed glyph set ○ ✓ ✗ ▶ ▓ ░, never
  color), the five panels as fixed sections with per-chain anchors.
- **The opt-in gate**: the switch `KUNGLAO_DASHBOARD` (declared in the
  runtime-switch registry, ops direction, default off). Flag off: the
  CLI refuses before any collect — zero cost, zero writes. Flag on:
  one render to `runs/dashboard.html`; the tick host re-renders per
  tick while enabled (the wiring point is documented and refused at
  `--watch`; the tick-host wiring itself is a follow-up card).
- **No writer changes**: every panel is a JOIN of durable rows; the
  display is never the primary record. The frozen-key doc is read
  schema-checked via the key_freeze constants — the mint-on-read faces
  are never called from a read path.

## Impact

- New: `scripts/rlvr/dashboard.py`, `tests/test_rlvr_dashboard.py`,
  one declared runtime switch, a `scripts/README.md` row.
- Untouched: every ledger writer, `rlvr/__init__.py` (the module is
  submodule-direct; the facade's consumer-pinned `__all__` is not
  extended — the module is its own CLI entry), winrate (read-only
  reuse).
