# Spec Delta

## Purpose

Defines the opt-in extended dashboard: one read-only JOIN snapshot
over the append-only ledgers rendered to a single self-contained HTML
page, with full-history backfill, five fixed panels, ranked attention,
and a true zero-cost off state.

## ADDED Requirements

### Requirement: The dashboard is a pure read-only JOIN

The dashboard face MUST NOT write any ledger row. Every panel value
MUST be derived from durable rows (the consolidated ledgers, the roi
settlement stream, the frozen-key doc); the display is never the
primary record. Reading the frozen-key doc MUST NOT mint it: the
mint-on-read faces (task_signature / frozen_key) are never called from
the dashboard's read path.

#### Scenario: Empty workspace yields empty panels

- **WHEN** collect runs on a workspace with no ledgers
- **THEN** the doc carries schema `dashboard-doc/1`, zero counts, and
  every panel empty — no error raised

#### Scenario: No writer side effects

- **WHEN** collect runs on any workspace
- **THEN** no consolidated-ledger row is appended and no workspace
  file other than the rendered page (opt-in gated) changes

### Requirement: Full backfill from day one

One collect MUST reflect the ENTIRE ledger history (append-only file
order = chronology), never a window starting at enable-time. History
written before the dashboard was enabled MUST appear in the doc.

#### Scenario: Two generations of history

- **WHEN** a workspace carries a settled chain (trajectory rows →
  settlement wire → promotion) and a later open chain (trajectory rows
  with one in-flight step and a censored record)
- **THEN** one collect returns BOTH chains in append order, the first
  settled with its oracle verdict and transition target, the second
  open with its in-flight step and censored count

### Requirement: Five fixed panels in the doc

The doc MUST carry exactly the panels ACT (open chains + in-flight
steps), CHAINS (per chain: id, claim, state, rounds, steps, credit
columns, full step drill-down), CURVES (the winrate face reused
verbatim + the steps-to-settle series over the settlement-grain rows),
EVENTS (a bounded settlement/refusal/promotion tail), and ATTENTION
(ranked ≤ 3).

#### Scenario: Curves reuse the winrate face

- **WHEN** the workspace's roi settlement stream holds scored
  settlements
- **THEN** the doc's curves panel carries the winrate face's own
  counts and rates (not a re-implementation) plus one steps-to-settle
  entry per settled settlement event

#### Scenario: Attention ranks the BLOCKED boundary first

- **WHEN** a live claim's same-reject count reaches the retry maximum
- **THEN** attention's first item is that claim's reject streak with
  severity `blocked-boundary`, and the panel never exceeds three items

### Requirement: The rendered page is static, self-contained, monochrome-safe

The rendered page MUST carry the five panels as fixed sections, be a
single self-contained file, contain no script element, and carry state
by the fixed glyph set (○ ✓ ✗ ▶), never by color.

#### Scenario: The page carries the panels and no script

- **WHEN** render_html runs on a collected doc
- **THEN** the page contains the five panel headings, a per-chain
  drill-down anchor, the in-flight glyph, and no script element

### Requirement: Opt-in gate with a zero-cost off state

The rendered page MUST be written only when the operator opts in:
the declared runtime switch `KUNGLAO_DASHBOARD` set to exact 1, or an
explicit `--html OUT` path. With the flag off and no explicit output,
the CLI MUST refuse before any ledger read (zero cost) and write
nothing. The per-tick re-render wiring belongs to the tick host; the
CLI renders once and MUST refuse `--watch` while naming the wiring
point.

#### Scenario: Flag off refuses cleanly

- **WHEN** the CLI runs with the flag unset and no --html
- **THEN** it exits 0, prints the opt-in line naming the switch, and
  writes no file

#### Scenario: Explicit output forces one render

- **WHEN** the CLI runs with the flag unset but an explicit --html OUT
- **THEN** exactly one page is written to OUT regardless of the flag
