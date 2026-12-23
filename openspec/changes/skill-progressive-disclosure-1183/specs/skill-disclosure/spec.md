# skill-disclosure — delta spec

## ADDED Requirements

### Requirement: Every skill entry file respects the 40 KiB cap

Every `skills/*/SKILL.md` SHALL be at most 40,960 bytes (40 KiB). The cap
is a shrink-only ratchet: a skill may get smaller, never larger. The rule
is enforced by a mechanical test that globs the shipped skill entry files
without exemptions.

#### Scenario: a skill entry file exceeds the cap

- **WHEN** any `skills/*/SKILL.md` is larger than 40,960 bytes
- **THEN** the size-budget test fails naming the file and its size, and the
  fix is to move long-form narrative into `references/` behind a pointer

#### Scenario: a new skill entry file is added

- **WHEN** a new `skills/<name>/SKILL.md` lands in the tree
- **THEN** it is covered by the same cap automatically (the test globs the
  directory; no per-skill allowlist exists)

### Requirement: The main skill keeps the operational contract inline

`skills/kunglao-agent/SKILL.md` SHALL state inline: the subcommand surface
and no-args behavior; the Phase 0 entry gates and input contract; the
convergence-loop turn contract (`armed -> decide -> execute`) including
the decide rc meanings 0, 2, 10-13, 14, and 20; the settlement
requirement; the five action-space arms; the critical ledger locations;
and a routing table of when-to-read-what.

#### Scenario: a cold reader starts a turn

- **WHEN** the orchestrator reads only the main skill
- **THEN** it can identify the turn command, interpret the decide rc, find
  the settlement obligation, name the action arms, and locate the chain
  and experience ledgers without opening source files

### Requirement: Moved detail is reachable by a resolvable one-hop pointer

Long-form narratives (RL learning-system detail, hook/event-loop mechanics,
rollout-timer detail, skill-lifecycle detail, dispatch-runtime mechanics,
delivery/closeout detail) SHALL live under `references/` and be reachable
from the main skill by a one-line pointer or routing-table row.

#### Scenario: a routing target moved or was deleted

- **WHEN** a routing-table target or any inline-code repo path in the
  skill body does not exist on disk
- **THEN** the routing-resolvability test fails naming the dangling target

#### Scenario: a moved-detail reference is created

- **WHEN** a new reference file backs a moved section
- **THEN** it is registered in `references/_INDEX.md` and pinned in
  `references/_INDEX.yaml` by `scripts/re_pin_references.py`

### Requirement: Cited reference index names resolve

Any `references/_index-<domain>.md` cited by the main skill SHALL exist on
disk and SHALL be listed by `references/_INDEX.md`; every domain index the
generated `_INDEX.md` lists SHALL exist.

#### Scenario: a cited domain index is missing

- **WHEN** the main skill cites a domain index file that does not exist or
  is absent from `references/_INDEX.md`
- **THEN** the routing test fails naming the file

### Requirement: Critical disclosure is answerable from the skill surface

The skill surface SHALL lead a cold reader to the answer for: settling or
killing an over-envelope worker; the action arms and the rc-to-action
mapping; sanctioned PQ-claim creation; the fact-status vocabulary; and the
critical ledger locations, each as an inline fact or a one-hop pointer.

#### Scenario: an over-envelope dispatch is rejected

- **WHEN** the dispatch gate returns `TIER ENVELOPE TIMEOUT`
- **THEN** the skill names the settle/kill face (TaskStop plus the
  reconcile command) and the terminal-row triage, or the handoff records
  the missing lawful face as a capability gap instead of inventing prose

### Requirement: Behavior-critical text pins survive the rewrite

The rewrite SHALL preserve the vocabulary and contracts pinned by the doc
suites: the rollout-chain terms (`chain_decision`, `chain-decision/1`,
`prior_chains`, `cold_registry`), the action-space members, the
disposition vocabulary, PROVEN provenance and the CONVERGED checks, the
five hard prohibitions, the five behaviors, and the three-way
decision-rights matrix.

#### Scenario: a pin is stripped by a future edit

- **WHEN** any of the pinned terms disappears from the main skill surface
- **THEN** the corresponding doc-contract suite fails naming the term; the
  rewrite does not weaken these assertions to make the restructure pass
