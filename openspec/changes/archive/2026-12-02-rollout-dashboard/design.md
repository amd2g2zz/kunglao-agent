# Design

## Context

The charter's display contract splits three faces: HUD (1 line NOW),
TUI (bounded timeline), dashboard (full history + deep dive, opt-in).
Card B's chain-identity face is not merged yet, so the dashboard
aggregates the chain grain itself from the rows that already exist:
the q-cell trajectory rows carry `rollout_id` on both the action and
the result half, which IS the rollout chain (one subagent session =
one chain). When the chain-identity card lands, `collect` can re-point
at its read face without a doc-schema change — the panel shapes stay.

## Goals / Non-Goals

- Goals: pure read-only JOIN; full backfill; opt-in gating with a true
  zero-cost off state; monochrome-safe static HTML; ranked ≤ 3
  attention.
- Non-Goals: writing any ledger row; per-tick host wiring (documented,
  follow-up card); a JS chart library (the winrate page already owns
  the plotted-curve rendering; the dashboard's CURVES panel is a
  numbers face — it embeds the winrate face's aggregation, not a
  re-plot).

## Decisions

- **One file** `scripts/rlvr/dashboard.py` carries collect +
  render_html + the CLI main — the rlvr precedent (censored_review /
  expansion / l1_value / key_freeze / termination all carry mains),
  and the stdlib-only render needs no template dependency, so package
  placement stays dependency-clean.
- **Facade untouched**: `rlvr/__init__.py`'s `__all__` is pinned to
  externally-consumed submodules by test; the dashboard module is its
  own entry point and is imported submodule-direct. Adding an
  unconsumed name would fail the facade contract.
- **Chain identity = rollout_id**, claim joined best-effort: first
  non-empty action `target`, else the censored rows' claim for that
  rollout; terminal state joined from the LATEST settlement-wire row
  per claim (append order wins).
- **Attention ranking** is severity-first (blocked-boundary before
  watch) then a fixed kind priority (reject-streak → budget-overrun →
  posterior-frozen → censored-runs) then subject — stable, clock-free.
  The exhausted/active classification reuses the reject feedback face
  (register-scoped, fail-open) instead of re-deriving the retry
  algebra.
- **Zero-cost off**: the gate is read BEFORE any ledger read; the CLI
  refuses with one line and exit 0. An explicit `--html OUT` overrides
  (operator intent), matching the winrate CLI's explicit-output face.
- **`--watch` refuses** with exit 2 and names the wiring point: the
  tick host loop calls collect + render_html + write while the flag is
  on. Wiring it here would put a loop inside a read face's CLI.

## Risks / Trade-offs

- The steps-to-settle series counts the settlement-grain rows
  (step-record/2 by claim_ref) while chain steps count trajectory-row
  step ids — two grains, stated in the docstrings; the drill-down and
  the curve answer different questions.
- Chain claim join is best-effort (targets are free-form); a chain
  with no dispatch-shaped action shows an empty claim and stays OPEN
  — honest absence, never a fabricated settlement.

## Migration Plan

Additive only. No schema cutover, no writer change, no flag flip.

## Open Questions

- Whether the tick host should re-render per tick or per settle event
  (content-hash dedup) — the follow-up wiring card decides; the doc
  carries a `generated` stamp either way.
