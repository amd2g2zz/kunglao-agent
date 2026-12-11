# oracle-case-compiler — tasks

- [x] Parse `primary_questions` dict items: `target_pq` from
      `question`/`q`; legacy strings and one-key mappings kept; duplicate
      / empty / text-less entries refused.
- [x] Emit the runner list shape: `expected` (verdict PASS + resolving
      evidence ref), `mutations` (`field: verdict, kind: omit`), and the
      semantic verification 4-tuple.
- [x] Write `evidence/intake-anchors.yaml` from task_spec +
      goal-operationalization and point every case ref at it.
- [x] Mint/reuse one OPEN PASS arm and one OPEN FAIL arm per question;
      `update_map` raises both directions; ids allocated from the free
      `H-NNN` range.
- [x] Refuse loudly before writing: semantic lint + staged
      `oracle_runner.load_cases`; non-zero rc with the named reason.
- [x] Tests: real-shaped compile -> admission; cadence green/red ->
      `oracle-status`; `reward._oracle_verdict` pass/fail; fresh init ->
      armed + admitted + one cadence pass; refusal faces.
- [x] Shrink the hygiene baselines the rewritten module no longer needs.
- [x] Document the contract in `scripts/README.md`.
