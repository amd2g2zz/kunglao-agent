# credit-keys delta — ADDED Requirements

## ADDED Requirements

### Requirement: One key join for the settlement credit

The settlement path SHALL resolve the learning key by joining the dispatch
row through ONE factory face (`rlvr.credit_keys.dispatch_row_key`), which
resolves the latest pending dispatch row carrying the identity, else the
dispatch-ledger resolved dispatch id, else the banked settlement row's own
key. When no row carries the identity the join SHALL return nothing, and
every consumer SHALL carry the explicit none-witness instead of a
fabricated key.

#### Scenario: A settled dispatch whose dispatch row is keyed

- **WHEN** the settlement pass settles a dispatch whose pending dispatch row
  carries an `arm_key`
- **THEN** the ledger row's signals include an `arm_key` signal whose value
  equals the dispatch row's key, and the settlement doc carries the same key
  as its witness

#### Scenario: A settled dispatch with no dispatch row

- **WHEN** the settlement pass settles an identity with no dispatch row
- **THEN** no `arm_key` signal is emitted, and the settlement doc carries
  `arm_key: null` with the explicit `arm_key_none_reason`

#### Scenario: A pruned dispatch row

- **WHEN** the identity exists only as a banked settlement row
- **THEN** the join resolves through the banked row's own key

### Requirement: The triples action columns read the settlement key

The triples extractor SHALL fill the round grain's `a_arm` from the
settlement's `arm_key` signal (the strategy telemetry join stays the
fallback) and `a_choices` from the settlement's `method_choices` signal.

#### Scenario: A real-shape workspace

- **WHEN** the triples are extracted from a workspace settled through the
  keyed settlement face
- **THEN** every settled round row carries a non-empty `a_arm` equal to the
  dispatch row's key and a non-empty `a_choices`

### Requirement: The learner read addresses the banked cell

The sampler's cell read SHALL run at the task-open frozen signature (the
same freeze face the dispatch write side keys its rows with) and SHALL be
keyed by the dispatch envelope's arm dims when supplied, so the candidate
cell the draw reads is the cell the bank wrote; the propensity weights are
computed at that same keyed address.

#### Scenario: State drift after task open

- **WHEN** the workspace state has moved past the task-open anchor and the
  learner draws with the envelope's arm context
- **THEN** the draw's candidate alpha/beta equal the extracted cell
  posterior at the frozen anchor and the keyed address

#### Scenario: The gate reconciles a declared family

- **WHEN** the dispatch gate reconciles a declared family with the envelope
  meta
- **THEN** the keyed candidate carries the read's `arm_key`, the declared
  face keeps the honest-unknown propensity, and the dispatched family's
  actual selection share rides the labelled conditional weight

### Requirement: Warm value admits only attributable rows

The warm store SHALL exclude rows the fold itself refuses — unkeyed,
censored, and attribution-inconsistent rows — and SHALL name every such
refusal (`{arm_key, reason}`); the silent skips (verification, infra,
unsettled) keep the pre-change posture. One admission predicate SHALL be
shared between the warm pool and the warm-source admissibility count.

#### Scenario: Unattributable rows present

- **WHEN** a store holds keyed, unkeyed, and inconsistent rows of one
  family
- **THEN** only the keyed row's tempered mass pools, and the exclusion face
  names the unkeyed and inconsistent rows

### Requirement: A warm claim refuses below the admissible floor

The warm-source refusal predicate SHALL count ADMISSIBLE rows through the
child's own read face (the sealed load over the staged store bytes) and
refuse below a named floor constant; the dry-run SHALL predict the same
refusal the launch enforces.

#### Scenario: An existence-only store

- **WHEN** the source store file exists but holds zero admissible rows
- **THEN** the warm arm refuses with the count and the floor named, in the
  plan as well as at launch

#### Scenario: A store at the floor

- **WHEN** the source holds at least the floor of admissible rows
- **THEN** the warm arm plans and launches

### Requirement: The ledger lint refuses a dropped key

`ledger.row_schema_lint` SHALL fail a row whose settlement doc carries a
key witness but whose signal face lacks the matching `arm_key` signal (or
carries a different one), and SHALL shape-check the `arm_key` and
`method_choices` signal values; rows without the witness stay clean, and
the signal-less settlement amendment row is the normal mid-flight shape.

#### Scenario: The witness without the signal

- **WHEN** a row's settlement doc carries an `arm_key` witness and its
  signal face carries no `arm_key` signal
- **THEN** the lint names the gap and the ledger read refuses the row

#### Scenario: A legacy row

- **WHEN** a row carries neither the witness nor the key signals
- **THEN** the lint stays clean
