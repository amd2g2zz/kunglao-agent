# learning-keys-1201 — delta

## ADDED Requirements

### Requirement: The dispatch arm key SHALL record the effective arm

The dispatch observation's `arm_key` SHALL be built from the arm that
executed: the recipe sampler's accepted recipe id (or the dispatch's
declared recipe id) as the recipe dim, the effective verification mode as
the verif dim, and the dispatch's real tier as the tier dim. The envelope
context recipe SHALL be the recipe fallback only when the recipe view is
the none gap. Owner: P2 #1201 (closure-bench A4).

#### Scenario: a sampled recipe and the real tier reach the key

- **WHEN** a v2 dispatch envelope is recorded with a recipe-arm family,
  a sampled recipe, `verification_mode: static`, and a tier-1 dispatch
- **THEN** the observation row's arm key segments are
  `family|recipe_id|static|1` and its recorded tier is 1

#### Scenario: a declared recipe deviation keys the declared arm

- **WHEN** the envelope declares a recipe id the sampler did not draw
- **THEN** the row records `recipe_source: declared` and the arm key's
  recipe segment equals the declared id

### Requirement: A missing v2 action field SHALL be loud

A dispatch envelope missing a v2 action field SHALL NOT silently key the
cell with a default: the schema default MAY still be served, but the
observation row SHALL carry `arm_defaulted: true` and one canonical warn
SHALL name the defaulted dims. Owner: P2 #1201 (closure-bench A5).

#### Scenario: verification_mode omitted

- **WHEN** a v2 envelope omits `verification_mode`
- **THEN** the observation row is marked `arm_defaulted` and the warn
  names the missing field

#### Scenario: a complete v2 envelope stays unmarked

- **WHEN** the envelope declares the v2 action tuple
- **THEN** the row carries no `arm_defaulted` key

### Requirement: Credited rows SHALL carry cost and the family cost prior SHALL learn

The settlement bank SHALL record `cost_t` (finite, non-negative) and its
source on credited rows, from the spend measured at settle: dispatch
usage, the worker's terminal status tokens/duration, or the step ledger's
wall time. No source SHALL fabricate a value; absence stays visible with
one canonical warn. After at least two settled rounds at the task-open
anchor, `family_cost_prior` SHALL report `settled-median`. Owner: P2
#1201 (closure-bench A6).

#### Scenario: two settled rounds reprice the family

- **WHEN** two dispatches with measured worker usage settle at the same
  task-open anchor
- **THEN** both credited rows carry `cost_t` and the family cost prior's
  source is `settled-median`

#### Scenario: absent spend is not fabricated

- **WHEN** a dispatch settles with no worker usage and no step rows
- **THEN** the credited row carries no `cost_t` column and one warn names
  the absence

### Requirement: Settlement credit SHALL reach the Thompson policy

A successful terminal settlement bank SHALL emit a `settle.appended`
event carrying the credit and the arm receipt so the event loop's
observation face feeds `ThompsonPolicy.observe`; a workspace without an
event-loop document SHALL stay quiet. Owner: P2 #1201 (closure-bench A8).

#### Scenario: a settled credit moves the policy posterior

- **WHEN** a settlement credit banks in a loop-enabled workspace and the
  loop consumes its pending events
- **THEN** at least one credit-bearing observation reaches
  `ThompsonPolicy.observe` and the alpha/beta posterior moves

#### Scenario: a pending dispatch feeds nothing

- **WHEN** only pending dispatch rows exist
- **THEN** the event stream carries no credit-bearing observation

### Requirement: Selection and the bank SHALL share one key space

The recipe-arm policy's selection id, the banked settlement row's recipe
dim, and the claim selection's family projection SHALL address the same
key space, so credit banked through the effective arm is readable by
selection. Owner: P2 #1201 (replay pin).

#### Scenario: a credited recipe is readable end to end

- **WHEN** a dispatch sampled a recipe and its settlement credit banks
- **THEN** the recipe fold counts the credit under that recipe id, the
  settlement arm key's recipe segment equals it, and the claim selection
  reads the row's family projection
