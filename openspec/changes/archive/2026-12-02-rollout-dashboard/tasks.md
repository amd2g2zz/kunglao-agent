# Tasks

## 1. RED — the contract pins

- [x] 1.1 `tests/test_rlvr_dashboard.py` RED (collection error,
  module absent): empty workspace → a valid `dashboard-doc/1` with
  empty panels, never a crash
- [x] 1.2 RED: full backfill — two generations of history written
  through the real producers (q-cell trajectory rows, step-record/2
  grains, dispatch rejects, censored row, settlement-wire + cost-event
  rows, roi intent + settlement) all present in ONE doc
- [x] 1.3 RED: attention ranked ≤ 3, exhausted reject streak first;
  curves reuse the winrate face + steps-to-settle over the settlement
  grain
- [x] 1.4 RED: render carries the five fixed panel titles + per-chain
  drill-down anchor, no script element, in-flight glyph present
- [x] 1.5 RED: the opt-in gate (off → refuse, no file; on →
  runs/dashboard.html written; `--html OUT` forces one render; watch
  refuses naming the wiring point)

## 2. GREEN — the faces

- [x] 2.1 `scripts/rlvr/dashboard.py`: collect (read-only JOIN,
  dashboard-doc/1, five panels) + render_html (stdlib-only,
  monochrome-safe glyphs) + CLI main (renders once; watch refused with
  the wiring-point note)
- [x] 2.2 The opt-in switch `KUNGLAO_DASHBOARD` declared in
  scripts/runtime_switches.py (ops, default off, owner
  scripts/rlvr/dashboard.py)
- [x] 2.3 Suite green: 9 passed (`tests/test_rlvr_dashboard.py`,
  -n 4); adjacent: runtime-switches + facade suites green (35 passed
  combined); ruff clean

## 3. Registration

- [x] 3.1 scripts/README.md row
- [x] 3.2 openspec change `rollout-dashboard` valid under
  `npx openspec validate rollout-dashboard --strict`
- [x] 3.3 deploy manifest regen LAST (`--write`, then `--verify`)
- [x] 3.4 Liveness fingerprint NOT added — recorded reasoning: the
  dashboard is not a loop face (no writer, no registered stamp of its
  own; it reads other faces' stamps), so the fingerprint registry's
  dead-writer detection does not apply
