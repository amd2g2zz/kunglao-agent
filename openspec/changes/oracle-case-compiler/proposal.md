# oracle-case-compiler — init's armed cases must be lawful at birth

## Why

The reward channel is retired at birth in every real run. The init tail
calls `arm_oracle_cases.arm`, but the compiler emits shapes no consumer
accepts:

- `target_pq = str(q)` turns a `primary_questions` dict into a Python
  repr string;
- `evidence_refs: ["anchor:success_criterion[n]"]` is a form that appears
  only in this compiler — neither `oracle_runner` nor
  `oracle_case_admission` resolves it;
- every case hardcodes `hypothesis_ref: H-001`;
- `mutations: [{kind: omit, target: ...}]` lacks the runner's required
  `field` key;
- no `verification` block exists, so the semantic admission lint refuses
  the case as `missing-verification` / `category-existence`.

Observed consequence: the case set is refused at admission (or retired by
the legacy sweep), `_has_armed_cases` stays effectively false,
`oracle_cadence` never produces a decisive verdict, `runs/oracle-status`
stays empty, and `reward._oracle_verdict` returns `None` forever — task
settlement can never carry an oracle signal. The closure-bench experiment
pinned the current failure: init-compiled `case-pq-01/02` are armed but
`oracle_case_admission` refuses them.

The admission lints are correct. The compiler is wrong.

## What Changes

1. **Parse the question contract properly.** Each `primary_questions`
   entry compiles into one case whose `target_pq` is the DECLARED
   question text (`question`, then `q`; legacy string entries carry the
   text directly). A dict with no question text is refused — never
   silently degraded to its id or to a serialized mapping.
2. **Emit a lawful case contract.** Every compiled case carries:
   - `expected: [{field: verdict, value: PASS, evidence_refs:
     [evidence/intake-anchors.yaml]}]` — a ref the runner resolves under
     `evidence/`;
   - `mutations: [{field: verdict, kind: omit}]` — the runner's shape;
   - a `verification` 4-tuple: `artifact_kind: hook-state`,
     `criterion: canary-agreement`, `threshold: {all: true}`,
     `feeds_decision: <the question>`;
   - `channel` derived from `verification_method`.
3. **Write the anchor evidence artifact.** `arm` writes
   `<ws>/evidence/intake-anchors.yaml` from `task_spec.yaml` +
   `goal-operationalization.yaml` (goal, success criterion, method,
   acceptance, questions). This is the lawful evidence source the
   compiled refs point at.
4. **Mint the hypothesis arms.** For each question, two OPEN hypotheses
   in the `pq-<qid>` competitor group: a PASS arm and a FAIL arm. The
   case links the PASS arm; `update_map` raises PASS on green and FAIL on
   red. Arms are reused by a body marker, so re-running the compiler is
   idempotent; no candidate strings are invented.
5. **Refuse unlawful cases loudly.** Before writing a single case file,
   `arm` validates every doc through `oracle_case_admission.lint_case`
   and through the runner's full `oracle_runner.load_cases` battery over
   a staging directory. Any refusal returns non-zero with the named
   reason and writes no case doc. Retirement is not a fallback for a
   compiler defect.
6. **Tests and regression.** An acceptance test compiles a real-shaped
   spec, passes admission, runs one cadence pass with a fixture client
   (green and red), reads `reward._oracle_verdict`, runs init end to end
   with the real CLI, and pins the loud-refusal faces.

## Capabilities

### New Capabilities

- `oracle-case-compiler`: intake anchors -> lawful armed oracle cases,
  with a loud refusal face.

### Modified Capabilities

None.

## Impact

- `scripts/arm_oracle_cases.py` (the compiler).
- `tests/test_issue_1198_oracle_case_compiler.py` (acceptance + refusal).
- Hygiene baselines shrink: the rewritten module docstring no longer
  carries tracker/date markers.
- `scripts/README.md` documents the new contract.
- The init tail wiring and the admission lints are unchanged.
