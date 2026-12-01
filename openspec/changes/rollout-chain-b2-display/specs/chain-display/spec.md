# chain-display Specification

## ADDED Requirements

### Requirement: The HUD renders the fixed chain template from the policy-state projection only

The statusline renderer (`scripts/statusline_render.mjs`) SHALL render
the chain HUD as the FIXED token template `▶<claim> <w#> <age> │
R<n> s<k>/<total> │ BUD ▓▓▓░░ <p>% │ <health flags>`, reading ONLY
`runs/policy-state.json` (never a raw ledger). Health flags SHALL be
the reject streak (`reject <n>/<REJECT_RETRY_MAX>`), `FROZEN`, and the
censored markers (`censor <claim>`); they persist while the condition
holds and vanish when resolved.

#### Scenario: The template renders from a seeded projection

- **WHEN** the projection carries a live chain, workers, budget and
  health flags
- **THEN** the rendered statusline stays ONE physical line carrying the
  fixed tokens (claim, worker count, chain age, round, step
  progress, budget bar + percent, flag tokens) with the `│` separators

#### Scenario: The honest-rendering law holds

- **WHEN** the projection is absent, aged within liveness policy, or
  beyond policy
- **THEN** no segment, the idle face (no live budget bar), and the DOWN
  face render respectively; a workspace with no health condition
  renders no flag segment and no dangling separator

### Requirement: The projection extends additively with the chain display fields

The policy-state projection (`scripts/policy_state.py`) SHALL gain the
additive fields `chain`, `workers`, `budget`, `health`, `activity`
(every join fail-open, the #769 keys byte-identical), and its dedup
signature SHALL include the display fields so a moved chain/health face
refreshes the seam while an unchanged workspace stays deduped.

#### Scenario: A moved chain refreshes, an unchanged workspace dedups

- **WHEN** a step joins the claim's open chain between two projection
  runs, and when nothing moves between two runs
- **THEN** the first rewrite lands (the seam refreshed) and the second
  is skipped (the dedup held)

#### Scenario: The tick-summary join is a stub with an explicit pending row

- **WHEN** the tick-summary face is not merged into the base
- **THEN** the activity field carries the explicit pending row naming
  the gap (never a fabricated value), and the stub activates when the
  merge lands

### Requirement: The TUI emits the chain narrative with the charter throttles

`scripts/rl_digest.py` SHALL emit the chain-granular lines: the
chain-open line (claim register's plain-language statement + family +
round), stage lines (the plan-stage glyph ladder ✓/▶/○; joined step ids
when no plan), and the settle line (polarity glyph + status + credit +
the learned pointer + the posterior move). Open and settle lines SHALL
NOT be round-throttled; intermediate stage lines SHALL print at most
once per round (the round axis) AND only on changed content
(content-hash dedup).

#### Scenario: The throttle contract holds

- **WHEN** the narrative emits twice in one round with unchanged
  content, and again in a new round still with unchanged content
- **THEN** both stay silent; a new step in a new round re-emits, and a
  chain minted mid-round prints immediately (open never throttled)

#### Scenario: The settle line carries polarity, pointer and posterior move

- **WHEN** a chain closes solved with a banked credit row on its claim
- **THEN** the settle line carries ✓, the SOLVED word, the credited
  units, the learned pointer and `cell α <before>→<after>` read off the
  fold the sampler consumes; a failed close renders ✗

### Requirement: The settle snapshot is capped at 16 lines and joins the settle decomposition

`settle_snapshot()` SHALL render the ≤16-line settle view (chain-open
line, facts/tier, plan, stage block, learned/posterior line, the credit
decomposition `ladder <r> = step ... + residual → cell`, the judge-bonus
row, the tick-summary join row) joining the chains() read view + the
settled credit + the step-credit rows; the cap SHALL be hard (pinned by
test; the stage block truncates first), and the two not-yet-merged faces
(judge bonus, tick summary) SHALL render the explicit pending rows.

#### Scenario: The cap holds under a flooded chain

- **WHEN** the chain carries more steps than the stage budget
- **THEN** the snapshot stays at most 16 lines with the ladder line
  present

#### Scenario: The decomposition joins the real rows

- **WHEN** the claim's round_credit row is settled and its step credits
  banked
- **THEN** the ladder line carries the settled value, each banked step
  term, the residual, and the cell counts read off the fold the
  sampler consumes

### Requirement: The round closure prints the joined transcript block

The round-closure digest block SHALL print ONE `systemMessage` envelope
carrying the decision line (its rate limit untouched) + the pending
chain narrative + (at settle events) the settle snapshot. A closure on
an unchanged workspace stays silent exactly as before.

#### Scenario: The closure envelope stays one message

- **WHEN** a closure lands with a new decision and a pending settle
- **THEN** one envelope carries the digest line leading and the settle
  snapshot inside it, and an unchanged re-closure prints nothing
