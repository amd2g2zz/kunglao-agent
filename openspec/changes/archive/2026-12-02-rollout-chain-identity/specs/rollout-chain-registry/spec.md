# rollout-chain-identity Specification

## ADDED Requirements

### Requirement: The chain registry mints, joins and closes one chain per dispatch

The system SHALL provide `scripts/rlvr/rollout_chain.py` whose `open()`
mints the chain id `rl-<n>` monotonic off the ledger's open-row count
(never a wall clock) and refuses a second open row for one
`dispatch_id`, whose `append_step()` appends a reference line
(`step_id` only — no step content), and whose `close()` back-fills one
terminal of {solved, failed, censored, abandoned} per chain (a second
close refused), joining the claim's settled `round_credit/<claim>` row
as reference fields only.

#### Scenario: A dispatch mints exactly one chain

- **WHEN** a dispatch is recorded at the ALLOW tail and the same dispatch
  id opens a chain twice
- **THEN** the second mint is refused and returns the first chain's id,
  and the ledger holds exactly one open row for the dispatch

#### Scenario: The terminal is a reference, never a content copy

- **WHEN** the claim's `round_credit` row is settled and the chain closes
- **THEN** the close row carries `credit_ref`, `credit_units` and
  `credit_band` as references, never the credited/demoted content, and
  carries no credit fields at all when the claim is not settled

#### Scenario: Terminal vocabulary is closed

- **WHEN** a close names a word outside {solved, failed, censored,
  abandoned} (or its case variant)
- **THEN** the close is refused and the chain stays open

### Requirement: The chain ledger is the chains family of the consolidated ledger

The chain rows SHALL live in `runs/rollout-chains.jsonl` under the
consolidated-ledger row contracts (append-only, `rollout-chain/1` stamp,
fail-open read), with the family registered in `NATIVE_SCHEMAS` so a dead
chain writer reads 0, never absent.

#### Scenario: A bare workspace reports the stamp

- **WHEN** liveness runs on a workspace that never wrote a chain row
- **THEN** `chains:rollout-chain/1` reads 0 (registered, not absent)

#### Scenario: A stampless chain row is refused

- **WHEN** a write bypasses the registry and appends a row without a
  valid `<name>/N` stamp into the chains family file
- **THEN** the consolidated append face refuses the row with one warn

### Requirement: The three production wires are fail-open

The registry SHALL be wired at exactly three chokepoints — the dispatch
ALLOW tail, the SubagentStop face, the settle pass — each wrapped in its
own fail-open cage: one canonical warn, never a raise into the dispatch
gate, the stop path or the settle pass.

#### Scenario: A chain failure never breaks dispatch

- **WHEN** the chain face raises at the dispatch ALLOW tail
- **THEN** the dispatch observation result keeps its meaning and the
  dispatch decision file's consume path is untouched

#### Scenario: A stop without a chain stays silent

- **WHEN** the stop face fires for a session whose dispatch opened no
  chain (pre-wire workspace, non-worker stop)
- **THEN** the face returns False without warning, and the stop path is
  undisturbed

#### Scenario: The step line joins by the dispatch id from the launch stash

- **WHEN** the stop face fires for a settled step and the launch stash
  carried the dispatch id before the settle consumed it
- **THEN** the step line joins the chain minted for that dispatch id,
  falling back to the claim's unique open chain when no dispatch id is
  resolvable

#### Scenario: The settle pass closes chains per route

- **WHEN** the settle pass runs for a terminal claim
- **THEN** a PROVEN/VERIFIED claim closes its chains solved, a
  NEGATIVE/REFUTED/DEAD claim closes them failed, a censored route
  closes them censored (never solved), and a pending rule-out route
  leaves them open

### Requirement: The read view folds the append-only rows into one view per chain

The system SHALL provide `chains(ws, status=None)` — one dict per chain
(identity fields, the joined step ids in append order, the terminal
back-fill as `terminal`), filtered by `status` (None = all, `open` = the
open ones, a terminal word = that terminal), tolerant of an absent or
dirty ledger (-> `[]`), never raising.

#### Scenario: The view lists open and closed chains

- **WHEN** one chain holds two step lines and another is closed
- **THEN** the view shows both chains, the open one with its steps in
  order, the closed one with its terminal

#### Scenario: A dirty ledger reads as empty

- **WHEN** the chain ledger file is corrupt
- **THEN** `chains()` reads `[]`
