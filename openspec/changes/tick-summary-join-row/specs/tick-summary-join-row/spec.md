# Spec Delta

## Purpose

One audit row per loop tick joins the causal chain (decision ->
targets -> launched -> landed -> skipped -> promotions -> round
index), emitted fail-open at the end of the tick by whichever host ran
it. The row is a derived JOIN of durable rows and never becomes the
primary record — the ledgers win on any disagreement. Three gap events
become loud at the moment they happen as controlled-vocabulary words.

## ADDED Requirements

### Requirement: One summary row per tick from every host

Each tick host (the convergence decide face, the round-closure kernel,
the heartbeat tick) MUST emit exactly one `tick-summary/1` row at the
end of its tick, carrying the decision word, targets, launched
dispatch ids, landed completions, skipped dispatches, promotions with
their gate verdicts, and the round index. The row MUST carry its host
name. A fault inside the join or the emit MUST NOT change the host's
verdict or exit code.

#### Scenario: The decide host's row matches the verdict

- **WHEN** the decide host computes a verdict on a verdictable
  workspace
- **THEN** exactly one summary row lands whose decision word equals
  the verdict just computed, with host set to `decide`

#### Scenario: The closure host's row exists

- **WHEN** the round-closure kernel runs its faces on a workspace
- **THEN** a summary row with host `round_closure` lands after the
  kernel faces

#### Scenario: A fault never gates the tick

- **WHEN** any joined source is unreadable or dirty
- **THEN** the row degrades to the empty join face and the host's
  verdict and exit code are unchanged

### Requirement: The summary joins the ledgers, never re-decides

The launched set MUST equal the dispatch ledger's committed
(non-aborted) ids past the join cursor; the landed set MUST equal the
face-span end rows; the skipped and promotions sets MUST equal the
corresponding unified-stream rows. When the row and the ledgers
disagree, the ledgers win.

#### Scenario: Launched mirrors the committed ledger ids

- **WHEN** a dispatch intent is committed and the summary is emitted
- **THEN** the summary's launched set equals the ledger's committed
  dispatch ids, with no id outside the ledger

#### Scenario: Landed joins the closure-span rows

- **WHEN** a dispatch face span ends completed
- **THEN** the summary's landed set carries that claim with the
  observed event

### Requirement: A gate refusal is loud at the moment it happens

Every worker_budget gate hard-REJECT MUST land exactly one
`dispatch_skipped` row (gate name in matched_rule) without changing
the reject verdict; the dispatch gate's hard-reject tail MUST land a
claim-scoped `dispatch_skipped` row; a demoted (non-blocking) face
MUST NOT land a row.

#### Scenario: A gate reject lands the skip row and keeps its verdict

- **WHEN** a worker_budget gate rejects a dispatch (rc=2)
- **THEN** one `dispatch_skipped` row naming the gate lands and the
  reject verdict stays rc=2

#### Scenario: The hard reject tail scopes the claim

- **WHEN** the dispatch gate hard-rejects a parsed dispatch
- **THEN** the skip row carries the refused claim id

### Requirement: A refused promotion is loud at the moment it happens

Each ->PROVEN transition attempt the register evidence gate refuses
MUST land one `promotion_refused` row per refused claim; structural
post-image refusals MUST NOT land a row; the refusal verdict itself
MUST NOT change.

#### Scenario: Evidence-less promotion names the claim

- **WHEN** a register post-image flips a claim to PROVEN with no
  evidence
- **THEN** one `promotion_refused` row scoped to that claim lands

#### Scenario: Structural refusal lands no promotion row

- **WHEN** the register post-image does not parse as a mapping
- **THEN** the gate refuses but no `promotion_refused` row lands

### Requirement: A landed register write is observable

A claims-register write that passes every gate MUST land exactly one
`register_mutated` row; a BLOCKED register write MUST NOT land a row.

#### Scenario: The allow face lands the row

- **WHEN** a canonical register write passes the gate chain (rc=0)
- **THEN** one `register_mutated` row lands

#### Scenario: The block face lands no row

- **WHEN** the register write is refused by the evidence gate (rc=2)
- **THEN** no `register_mutated` row lands

### Requirement: The gap words are controlled vocabulary

The three gap words and the summary word MUST be members of the
controlled emit-action vocabulary, registered in the same change as
their emit sites; the vocabulary stays sorted and unique, and the
repo-wide literal anchor stays green.

#### Scenario: The words are registered with their sites

- **WHEN** the emit sites land
- **THEN** the four words are present in the vocabulary table and the
  repo anchor scan finds no unregistered literal

### Requirement: The faces prove they fired

Each new mechanical face MUST carry a liveness fingerprint (the
fired-evidence check over its unified-stream row class), registered in
the same change; the live-workspace contract grows with the registry.

#### Scenario: The live fixture stays green

- **WHEN** the fingerprint ledger runs on the live fixture workspace
- **THEN** every registered fingerprint including the four new faces
  passes
