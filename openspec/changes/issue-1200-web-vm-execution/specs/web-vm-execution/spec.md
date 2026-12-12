# web-vm-execution — delta spec

## ADDED Requirements

### Requirement: The web playbook carries a first-class captured-VM execution route

`references/methods/web-re-worker.md` SHALL carry a first-class captured-VM
execution route: capture at the code-evaluation boundary, persist the
decoded stage under `evidence/runtime-scripts/`, run it in the pinned local
Node harness with the session inputs, replay the carrying request, and
grade a behavioral oracle (status flip). The route SHALL name the runner
template and the anti-hook self-check.

#### Scenario: a decoded second stage is captured

- **WHEN** the page ships a decoded second stage and the worker follows the
  playbook route
- **THEN** the stage source lands under `evidence/runtime-scripts/` with a
  sidecar input record, the runner template produces the dynamic cookie,
  and the replay records a status flip or a paired fresh-input accept

#### Scenario: the route is mistaken for static reconstruction

- **WHEN** a worker proposes to statically reconstruct the algorithm while
  the decoded stage is already available
- **THEN** the playbook states that static reconstruction is optional depth
  and the captured-VM route is the accepted reproduction path

### Requirement: Reproduction acceptance currency is runnable generator plus behavioral replay

The machine-check authority SHALL state, for reproduction-flavored
questions, that the accepted deliverable is a runnable generator plus a
behavioral replay result; static reconstruction is optional. Such
questions SHALL be phrased against a paired input->value sample or the
behavioral oracle, never "byte-exact vs rotating online values". The web
playbook SHALL point at that authority instead of restating a second copy.

#### Scenario: a reproduction question is declared

- **WHEN** a question is declared `reproduction: true` or
  `verification_method: reproduction`
- **THEN** the accepted evidence is a runnable generator plus a behavioral
  replay result, with the controlled-comparison record still produced by
  `scripts/replay_equivalence.py`

#### Scenario: a rotating online value differs from a stored one

- **WHEN** the live target's value rotates per session and a stored value
  differs
- **THEN** the difference is treated as documented target behavior, not a
  reproduction divergence; the paired sample or behavioral oracle is the
  comparison basis

### Requirement: A vm_detonation constraint collision surfaces a user choice

When `task_spec.constraints.vm_detonation` is `forbidden` and the route
needs a gated tool, the system SHALL emit a `kind="choice"` pending
decision (allow-for-task / keep-forbidden / static-reconstruction), collect
the answer through the native question capability, and re-enter with
`--resolve`. The choice SHALL be persisted and auditable; the constraint
SHALL change only through that resolve path, never by a silent self-edit.

#### Scenario: forbidden constraint plus a needed gated tool

- **WHEN** the route needs a gated tool while the task_spec forbids
  vm_detonation
- **THEN** a pending choice is emitted with the three options, the
  task_spec is unchanged, and the pending state plus an audit row are
  persisted

#### Scenario: the user chooses allow-for-task

- **WHEN** the collected answer is allow-for-task and the CLI is re-entered
  with `--resolve`
- **THEN** the constraint is set to allowed through the sanctioned
  single-writer setter, the tool gate admits the formerly refused tool,
  and the resolution is recorded in the audit ledger

#### Scenario: the user keeps the constraint

- **WHEN** the collected answer is keep-forbidden or static-reconstruction
- **THEN** the task_spec remains byte-identical, the tool gate still
  refuses the gated tool, and the resolution is recorded in the audit
  ledger

### Requirement: A mock fixture exercises capture -> run -> replay with a pinned runner template

The test suite SHALL exercise the captured-VM route end-to-end on a
loopback-only mock challenge surface: capture the stage from the page
wrapper, persist it, run it through the shipped runner template with a
local Node binary, and replay the generated cookie for a status flip. The
runner template SHALL be pinned as network-free and `node:vm`-based; the
execution test SHALL skip only when node is genuinely absent, recording
the probe reason.

#### Scenario: node is available

- **WHEN** the mock harness and node are available
- **THEN** the test captures, runs, and replays, and the mock server flips
  412 -> 200 only for the independently derived cookie

#### Scenario: node is absent

- **WHEN** `shutil.which("node")` returns nothing
- **THEN** the end-to-end test skips with the probe reason recorded, while
  the static template pins still run
