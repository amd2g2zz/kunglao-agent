# Proposal: rollout-chain-b2-display

## Why

Card B2 of the rollout-chain cards: the chain id is the display key
everywhere, but the operator surfaces carry no chain face. The statusline
carries no chain progress or health alarm face, and the transcript carries
no chain narrative — an operator watching a session cannot answer "which
chain is running, how far along, is anything wrong" without opening
`runs/*.jsonl` by hand. The charter fixes the contract (three faces, one
job each, no overlap; fixed HUD template; a ≤16-line settle snapshot;
density caps pinned by tests); this change builds it display-only: zero
behavior change to any settlement/dispatch/decision face.

## What Changes

- Extend the #769 policy-state projection (`scripts/policy_state.py`)
  additively: the doc gains `chain` (the claim's open rollout chain from
  the chains() read face), `workers` (the worker-status protocol scan's
  identity counts), `budget` (the launch stash's declared `wall_s`
  priced against the chain age), `health` (the claim's dispatch-reject
  streak vs REJECT_RETRY_MAX, the degeneracy breaker's frozen verdict
  recomputed on the current credit series, the settled censored
  markers), and `activity` (the tick-summary join — a try-import stub
  with an explicit pending row until #1117 lands). Every join is
  fail-open; the #769 keys stay byte-identical; the dedup signature
  gains the display fields so a moved chain/health face refreshes the
  seam while an unchanged workspace stays deduped.
- Extend `scripts/statusline_render.mjs` with the chain HUD: the FIXED
  template `▶<claim> <w#> <age> │ R<n> s<k>/<total> │ BUD ▓▓▓░░ <p>% │
  <health flags>`, rendered from `runs/policy-state.json` ONLY (never a
  raw ledger). Honest-rendering law: absent projection → no segment;
  stale within liveness policy → the idle face; beyond policy → DOWN.
  Resolved flags vanish; no flags → no flag segment (no dangling
  separator). Density cap: one physical statusline line (pinned).
- Extend `scripts/rl_digest.py` to chain granularity: `chain_lines()`
  emits the pending chain-open line (claim register's plain-language
  statement + family + round), stage lines (plan-stage glyph ladder
  ✓/▶/○, or joined step ids when no plan), and the settle line (polarity
  glyph + status + credit + learned pointer + the posterior move
  `cell α a→a'`), with the charter's exact throttles: open/settle never
  round-throttled, intermediate steps once per round (the round axis)
  with content-hash dedup (marker `runs/.rl-digest-chain.json`).
  `settle_snapshot()` renders the ≤16-line settle view joining the
  chains() read view + the settle decomposition (ladder = step terms +
  residual → cell, read off the SAME fold the sampler consumes) + the
  judge-bonus row (#1108 stub: explicit pending row until the face
  lands) + the tick-summary join row (#1117 stub). `emit_transcript()`
  joins the rate-limited decision line + the pending chain narrative
  for the round-closure envelope.
- Extend the round-closure digest block (`hooks/round_closure.py`) to
  print the joined transcript block — a display-only addition inside
  the existing cage; the decision line's rate limit is untouched.

## Non-Goals

- No history tables in the transcript flow (the actions/credit tables
  live in B3's dashboard).
- No new durable store: the display is NEVER the primary record (N0
  doctrine) — every field is a JOIN of durable rows.
- No behavior change to any settlement/dispatch/decision face.
- Per-stage credit join: the bank receipt's `step_ref` does not ride the
  durable credit row, so per-stage credit is not joinable by step_id —
  the credit axis renders at chain grain (the decomposition line); the
  face upgrades when a later merge makes the join durable.
