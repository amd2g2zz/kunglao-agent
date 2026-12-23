# gc-trigger-ratchet — delta spec

## ADDED Requirements

### Requirement: The gc legs run from an existing CI gate

The release-check integration gate SHALL run the gc sweep and SHALL
print every leg's candidate count in the job log. The legs SHALL keep
their report-only scan behaviour; the trigger adds no deletion or write
path to a leg.

#### Scenario: the release gate runs the sweep

- **WHEN** the release-check integration job runs on a push or pull
  request
- **THEN** `devkit/gc/ratchet.py check` executes and reports a count
  for every registered leg

#### Scenario: a leg scan stays report-only

- **WHEN** the ratchet runs
- **THEN** no gc leg writes, moves, or deletes a file

### Requirement: Candidate counts are shrink-only

A committed baseline SHALL record each leg's candidate count. The check
SHALL fail when any repository-content leg's count exceeds its recorded
count. A decrease SHALL pass and be reported; it SHALL NOT rewrite the
baseline. `--write` SHALL be the only re-baseline path.

#### Scenario: a candidate-count increase fails

- **WHEN** a leg reports more candidates than the baseline records
- **THEN** the ratchet exits nonzero and names the leg and both counts

#### Scenario: a candidate-count decrease passes

- **WHEN** a leg reports fewer candidates than the baseline records
- **THEN** the ratchet exits zero and notes that the baseline may be
  tightened

#### Scenario: checking never rewrites the baseline

- **WHEN** the check runs
- **THEN** `devkit/gc/baseline.json` is byte-identical afterwards

#### Scenario: a missing baseline fails closed

- **WHEN** the baseline file is absent or has an unknown schema
- **THEN** the check exits nonzero and instructs the operator to record
  it with `--write`

### Requirement: Environment-bound counts are not ratcheted off-machine

The worktree leg measures the live worktree farm. Its count SHALL be
recorded and displayed, and SHALL be gate-bearing only in a
single-worktree checkout. The spec leg's issue-state lifecycle SHALL be
excluded from the recorded count so the number is independent of
network and CLI authentication.

#### Scenario: a multi-worktree developer checkout is not failed

- **WHEN** the ratchet runs in a checkout with more than one worktree
- **AND** the worktree leg's count exceeds the baseline
- **THEN** the ratchet does not fail on that leg and marks it
  environment-bound
