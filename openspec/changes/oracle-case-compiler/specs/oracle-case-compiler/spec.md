# oracle-case-compiler — delta

## ADDED Requirements

### Requirement: One lawful case per primary question

The compiler SHALL emit one case per `primary_questions` entry whose
`target_pq` is that entry's declared question text (`question`, then
`q`; a string entry carries its text directly). It SHALL NOT serialize
a question mapping into `target_pq`. Each case SHALL carry the runner's
list shape for `expected` and `mutations`, a resolving evidence
reference under `evidence/`, and a quantified `verification` 4-tuple
with a mechanical criterion.

#### Scenario: dict-shaped questions compile into admissible cases

- **WHEN** the task spec carries two `{id, question}` entries and the
  compiler runs
- **THEN** it emits `case-pq-01` / `case-pq-02`, each `target_pq` is the
  question text, and `oracle_case_admission.admit_set` admits both with
  no refusal

#### Scenario: the canonical `q` field is accepted

- **WHEN** a question dict uses `q` instead of `question`
- **THEN** the compiled `target_pq` is the `q` text

#### Scenario: legacy string questions stay compilable

- **WHEN** `primary_questions` is a list of strings
- **THEN** each string is the case's `target_pq` and the compiled set is
  admissible

### Requirement: The compiled evidence reference resolves

The compiler SHALL write `<ws>/evidence/intake-anchors.yaml` from the
task spec and the goal-operationalization document, and every compiled
`evidence_refs` entry SHALL resolve to it under the runner's evidence
rule.

#### Scenario: the runner resolves every compiled ref

- **WHEN** the compiled cases are loaded by `oracle_runner.load_cases`
- **THEN** no evidence-ref resolution error is raised

### Requirement: Each case links its own live hypothesis pair

The compiler SHALL mint, or reuse by body marker, one OPEN PASS arm and
one OPEN FAIL arm per question in the `pq-<token>` competitor group. The
case SHALL link the PASS arm; `update_map.green_up` SHALL name the PASS
arm and `red_up` the FAIL arm, both OPEN in that group. Arm ids SHALL be
distinct per case.

#### Scenario: two questions get distinct linked arms

- **WHEN** two questions compile
- **THEN** their `hypothesis_ref` values differ and each `update_map`
  names two OPEN hypotheses of its own group

### Requirement: The compiled set runs the cadence to a decisive status

With a registered fixture client returning `verdict`, one
`oracle_cadence.run_cadence` pass over a compiled set SHALL write
`runs/oracle-status.json` with `pass` statuses for a green client and
`fail` statuses for a red client; `reward._oracle_verdict` SHALL return
`pass` / `fail` respectively, never `None` for a non-empty decided set.

#### Scenario: green and red fixture clients

- **WHEN** the cadence runs with a client returning `verdict: PASS`, then
  again with one returning `verdict: FAIL`
- **THEN** the status file carries all-pass, then all-fail, and the
  reward verdict face reads `pass`, then `fail`

### Requirement: An uncompilable spec is refused loudly before any write

When a question declares no question text, or a compiled doc fails the
admission/runner lints, the compiler SHALL return non-zero with a reason
naming the refusal and SHALL NOT write a case document.

#### Scenario: a text-less question dict

- **WHEN** a question entry carries only `id` and `need`
- **THEN** `compile_cases` raises a refusal and `arm` returns non-zero
  with no `oracle/cases` directory created

#### Scenario: a vague decision face

- **WHEN** the question text makes `verification.feeds_decision` vague
- **THEN** `arm` refuses with the `feeds_decision` reason and writes no
  case doc
