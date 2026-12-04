# Spec Delta — judge-capped-bonus (issue #1108)

## ADDED Requirements

### Requirement: the judge bonus SHALL be a capped, non-negative, extra channel only

The judge bonus MUST clamp into [0, the claim's remaining per-claim
budget] and MUST stay non-negative (the judge never punishes; negative
signals remain script-owned). Script credit stays byte-identical.

#### Scenario: an above-budget proposal clamps to the remaining budget

- **WHEN** the judge proposes more than the claim's remaining budget
- **THEN** the effective bonus is the remaining budget and the receipt
  names the clamp

#### Scenario: a negative proposal floors to zero

- **WHEN** the judge proposes a negative value
- **THEN** the effective bonus is 0 and the script-owned negative
  signals are untouched

#### Scenario: the anchors never move the grade

- **WHEN** two identical docs differ only in the echoed rubric anchors
- **THEN** both grade the same effective bonus

### Requirement: the bonus verdict SHALL pass the citation wall and the mechanical novelty dedup

Every evidence_ref MUST resolve to an existing fact/claim id in the
workspace; ONE uncitable id MUST refuse the WHOLE doc (nothing banks,
nothing emits, one loud warn). Evidence ids an earlier settlement
credited (or a banked bonus already paid for) MUST count as known
conclusions that force the bonus to 0 when nothing novel remains.

#### Scenario: an uncitable citation refuses the whole doc

- **WHEN** the doc cites an id that resolves to nothing in the workspace
- **THEN** the doc refuses whole and nothing banks

#### Scenario: repeating a known conclusion earns zero

- **WHEN** every cited id is already in the credited set
- **THEN** the bonus is forced to 0 and the grading records a zero-delta
  row

#### Scenario: a grading without citations is F-class noise

- **WHEN** the doc carries an empty evidence_refs list
- **THEN** the grading refuses loudly and banks nothing

### Requirement: the banked bonus SHALL never push the terminal past the oracle lock

A passing bonus MUST bank as a `credit_kind: judge_bonus` q-cell row
keyed on the producing dispatch's arm_key, MUST join the claim-terminal
residual operand, and MUST own no settlement mass of its own (the
terminal round-credit bank is never pre-empted by bonus mass). No
matchable dispatch is the honest gap: nothing fabricated.

#### Scenario: the terminal endpoint is independent of banked bonus

- **WHEN** a claim banks one step credit and one capped bonus, then the
  claim-terminal calibration runs over the ladder value
- **THEN** the folded cell endpoint equals the step-less/bonus-less
  endpoint (success = ladder, failure = 1 − ladder)

#### Scenario: bonus mass never pre-empts the terminal round-credit bank

- **WHEN** the claim's only banked rows are judge_bonus rows
- **THEN** the mass read the terminal bank consults reports zero, so the
  ladder settles whole and the residual runs

### Requirement: the saturation detector SHALL emit the signal only

SATURATION_ROUNDS consecutive zero-delta gradings on one claim MUST emit
ONE `judge-bonus-saturated/1` telemetry row; the machine MUST NOT mint
the claim itself. A paying grading MUST break the streak; the detector
MUST stay stateless (the grading rows are the counter) and idempotent
per episode.

#### Scenario: the streak trips one signal

- **WHEN** the claim accumulates the trigger streak of zero-delta
  gradings
- **THEN** exactly one saturated signal row lands for the episode

#### Scenario: a paying grading resets the episode

- **WHEN** a bonus pays between zero-delta rounds
- **THEN** the streak restarts and no signal fires for the short streak

### Requirement: the grading face SHALL fail closed with one frozen-model call

Exactly ONE executor call MUST be spent per grading (the cost contract
counts the attempt); any executor fault, parse fault or validation
refusal MUST bank nothing, emit nothing, and warn once on stderr. The
judge identity MUST be required and MUST ride every grading row and the
banked credit row's reason column (maker-checker: the judge acts in its
own agent context, distinct from the worker's).

#### Scenario: an executor fault banks nothing

- **WHEN** the executor raises mid-grading
- **THEN** the receipt reports an ungraded zero-bonus round with the call
  counted, no grading row lands, and one warn is loud on stderr

#### Scenario: the judge identity rides the banked row

- **WHEN** a passing bonus banks into the q cell
- **THEN** the banked row's reason carries the judge identity
