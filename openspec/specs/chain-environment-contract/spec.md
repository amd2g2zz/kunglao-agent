# chain-environment-contract Specification

## Purpose
Defines the synchronous inner-loop environment contract: `ChainEnvironment.run_chain` is a callable environment step that executes ROLLOUT → VERIFY → SETTLE per chain step, returns one reward, and persists its phase for crash recovery — with settlement writes converged on one gate.

## Requirements

### Requirement: The role runner SHALL be injected, never hardwired

`run_chain(action, runner)` SHALL receive the role runner as an injected parameter and code against the `RunnerProtocol` seam only. No backend is hardwired inside the environment.

#### Scenario: The production binding is the CC dispatch adapter

- **WHEN** a chain runs with the production binding (`CCDispatchRunner`)
- **THEN** the dispatch transaction rides claims_store (register flip + launch stash), the envelope-declaration q-cell row lands, and the adapter invokes no spawn path of its own

#### Scenario: The bench/eval backend is the headless spawn

- **WHEN** an eval/bench run needs roles without a CC session
- **THEN** `AgentRunner` (the headless spawn extracted from the e2e runner) satisfies the same protocol

### Requirement: run_chain SHALL return synchronously with a single reward

One `run_chain(action, runner)` call SHALL execute the whole inner loop and return `{chain_id, claim, family, terminal, steps, reward, dispatch}`; `reward` SHALL equal the mean of the settled steps' `r_step` values (0.0 when nothing priced). No SubagentStop face or CLI face books settlement credit; the settlement write side converges on `rlvr.settlement_gate.settle` (the environment's SETTLE phase is its only production caller).

#### Scenario: One call runs the full inner loop

- **WHEN** the environment runs a chain with one settled step
- **THEN** the returned reward equals the mean of that step's r_step, and no hook face wrote a settlement row during the call

#### Scenario: A failed role act never settles

- **WHEN** a worker or redteam act fails or times out
- **THEN** no settle runs for that step, the chain closes `failed`, and the dispatch unwinds through the abort edge

### Requirement: The role order SHALL be ROLLOUT → VERIFY → SETTLE per step

Each chain step SHALL dispatch worker → redteam → settler in order through the injected runner. Multi-step chains loop until the claim turns terminal or the step cap hits; the cap leaves the chain OPEN (the crash-recovery face reports it).

#### Scenario: Multi-step loop to terminal

- **WHEN** step 1 settles nothing (no ruling) and step 2's REFUTED verdict mints the terminal
- **THEN** the role sequence is worker, redteam, settler twice, and the chain closes `failed`

#### Scenario: Cap without terminal leaves the chain open

- **WHEN** the step cap hits before the claim turns terminal
- **THEN** the chain stays open and `terminal(state)` is False for that projection

### Requirement: Every priced step SHALL emit exactly one q-cell-obs row

The SETTLE phase SHALL price the step ONCE through `reward_signal.compute_reward` (the cost-quadrant rule) and appends ONE `q-cell-obs` row via `q_cells.observe_step_reward` (scenario signature, arm key, signed r_step, measured cost). A REFUTED verification still prices its step; a FAIL verdict word floors the completion at zero (a failed step never banks positive credit). A replay books once.

#### Scenario: One row per priced step

- **WHEN** a chain prices two steps across a multi-step loop
- **THEN** the experience ledger carries exactly one step-reward row per step id, and a re-settle of the same step appends nothing

### Requirement: The settlement identity SHALL verify before anything books

A verdict SHALL book only when a verified `settler:<subagent id>` identity whose token names a launch the environment recorded (sealed rows in the telemetry family; an armed channel refuses a forged record). The verdict lands through the sanctioned writer (harness seal; a worker-forged ruling refuses at load). Sha drift refuses the settle.

#### Scenario: Self-declared identity refuses

- **WHEN** a verdict carries an identity token the environment never launched
- **THEN** the settle refuses with the named reason and no settlement, gate, or step-reward row lands

#### Scenario: Replay books once

- **WHEN** the same parked input + ruling + outcome settles four times
- **THEN** exactly one gate row and one step-reward row exist

### Requirement: The phase SHALL persist for crash recovery

The environment SHALL persist one state document per chain (phase, step index, settled steps) atomically per phase transition; `state()` projects the open chains, the closed count and the OPEN (dispatchable) claims; `terminal(state)` reports whether any work remains (no open chain and no open claim). An absent or unreadable state degrades to the empty projection without raising.

#### Scenario: Crash mid-phase reads recoverable

- **WHEN** the state document shows a non-terminal phase
- **THEN** `state()` reports the chain open with its phase and step index, and a resumed run can continue from the persisted phase

#### Scenario: The open claims are the outer loop's work projection

- **WHEN** the register carries an OPEN claim and no chain is in flight
- **THEN** `state()` lists the claim in `claims`, `terminal(state)` is False, and the four-step loop samples a `run_chain` action for it

### Requirement: Verification SHALL resolve through the single redteam record

The claim's canonical record SHALL be verification record is `runs/verify-redteam-<claim>.md` alone; a stale verify-note or old FAIL note never shadows a fresh verdict, and a decisive PROVEN mint requires a PASSED record through the unchanged trust spine.

#### Scenario: Stale FAIL note never shadows

- **WHEN** an old verification note carries PASSED and the redteam record carries REFUTED
- **THEN** the claim resolves NOT passed with the refuted word
