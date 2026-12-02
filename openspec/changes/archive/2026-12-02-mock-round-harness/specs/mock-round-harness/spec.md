# Spec Delta

## Purpose

Defines the mock-round gate instrument: a deterministic, channel-
independent driver of the full kunglao loop over a self-contained
fixture unit, emitting the S1-S5 checklist after each round, arming
the F1-F4 fault hooks as real-environment faults, and running the
learning on/off ablation — the runner the rc4 5-round release gate
executes on.

## ADDED Requirements

### Requirement: The harness drives the full loop through public faces

The harness MUST drive, per scripted round: the next-round selection
face (`PosteriorStrategyStore.method_sample`), the dispatch
transaction with its q-cell dispatch observation, the scripted worker
behavior, the production SubagentStop face (hooks/round_closure), the
blind settlement (sealed verdict + `settle_parked`), the growth faces
(mint-claim, mint-oracle, cadence), and `convergence_check.decide`.

#### Scenario: A two-round success scenario settles its claims

- **WHEN** the harness runs the default two-round scenario on the
  fixture unit with no faults
- **THEN** both rounds settle their claims PROVEN through the blind
  wire and the growth faces report minted + armed + cadence reason ok

### Requirement: The S1-S5 checklist emits one row per criterion per round

After each round the harness MUST emit five `round-verdict/1` rows
(S1 polarity settlement per terminal claim, S2 a posterior cell moved
from baseline, S3 the ablation delta, S4 triples a_arm/a_choices
non-empty, S5 the growth faces executed and cadence-run) and persist
them as one doc per round under `runs/round-verdict/`, stamped with
the seed and the round, with machine-independent evidence only.

#### Scenario: The success scenario emits all-PASS rows

- **WHEN** the harness runs the success scenario with the ablation
  pair completed
- **THEN** every round doc carries five criteria rows and the S1/S2/
  S4/S5 rows PASS in both rounds and S3 PASSes once the ablation
  annotation lands

#### Scenario: The evidence stays machine-independent

- **WHEN** the same seed replays the same scenario
- **THEN** the round-verdict docs are byte-identical (no wall clock,
  no absolute paths in any row)

### Requirement: Fault rounds ring and never pollute

The F1-F4 fault hooks MUST be real-environment faults (no
monkeypatch), and each armed fault MUST produce its ringing receipt:
F1 the pending launch stash visible plus the dispatch barrier
rejecting the next dispatch; F2 the bank receipt loud (appended=false
with reason) plus the shipped `q_cells.amend_settlement` reconcile;
F3 the cadence reason client_broken with zero green counts; F4 the
censored DEFERRED claim with zero posterior mass and a loud failing
S1 row.

#### Scenario: The silenced stop is visible and blocking

- **WHEN** F1 silences the stop face for a dispatched round
- **THEN** `pending_step` names the dispatched claim AND
  `worker_budget_gates.check_step_settled` rejects the next dispatch

#### Scenario: The dead worker censors without polluting

- **WHEN** F4 kills the scripted worker mid-round
- **THEN** the claim settles DEFERRED through the public defer face,
  the posterior mass stays at the baseline, and the round's S1 row
  FAILS loud (a polarity row is still owed)

### Requirement: The ablation is reproducible

The `--ablation` run MUST execute the same scenario twice (the armed
sampler vs the shipped `KUNGLAO_SCHEDULER=uniform` switch) over two
independent fixture workspaces, record both selection weight vectors
and their total-variation delta, and complete the S3 rows in both
runs' round docs in place; a same-seed replay MUST reproduce the
delta exactly.

#### Scenario: Learning moves the selection distribution

- **WHEN** the ablation pair runs the two-round scenario at the same
  seed
- **THEN** the accumulated weight vectors differ (delta > 0) and the
  replay reproduces both vectors and the delta identically

### Requirement: The fixture unit is self-contained

The harness MUST stage the in-repo fixture unit
(`tests/fixtures/mock-unit-v1/`) into a fresh workspace whose bytes
are the fixture bytes, and the staged workspace MUST pass
`convergence_check.decide`'s non-degenerate gate; the git-ignored
eval corpus is never a test dependency.

#### Scenario: The staged workspace is verdictable

- **WHEN** the harness seeds a workspace from the fixture unit
- **THEN** `convergence_check.decide` returns a verdict instead of
  exiting on the degenerate-workspace guard
