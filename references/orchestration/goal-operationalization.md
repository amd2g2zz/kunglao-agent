# Activation details — oracle backfill + goal operationalization (moved verbatim from SKILL.md)

Phase 1 details face. Read when executing activation (before the first
dispatch); SKILL.md carries the three-line summary and this pointer.

## 1.2 Oracle backfill (gate power-on)

Before the first dispatch, write the user's task VERBATIM into `<WORKSPACE>/task-oracle.yaml` `task_text:` (init registered the skeleton with a `pending-user-input-backfill` marker) — without it the completion gate judges nothing. The cockpit health face reports `oracle_registered`; false + marker still present = backfill skipped — do it now.

## 1.3 Goal operationalization pre-registration

`<WORKSPACE>/goal-operationalization.yaml` is a mechanical pre-registration. Before the first dispatch:

1. Fill `deliverables:` / `acceptance:` / `not_done:` / `diff_vs_verbatim:` / `generalization:` + `declared_ts:`; every `not_done` row carries a `constraint_witness` (schema `constraint-witness/1`: exactly one of `check: <command>` or `none: <reason>`).
2. Pass `goal_operationalization.py <WORKSPACE>/goal-operationalization.yaml` — it refuses an unaudited translation (empty counterexamples, missing diff declaration, unprobed `generalization`, undeclared `not-applicable`, missing timestamp, witnessless `not_done`).
3. State the oracle behavior statement: red is information feeding posterior updates; cases stay anchored to captured ground truth; acceptance is machine-judged.

The not-done counterexamples are the load-bearing half: concrete "X does not count as done" negatives — for protocol client simulation the fresh-input case IS the master oracle; replay is the verification ladder, never the closure. After `--stamp-dispatch` the file is append-only — the not_done constitution grows, never shrinks or rewords; delivery restates it (`--restatement`); other drift becomes a re-scope record; ambiguity escalates only through ask_for_direction.

## Layered tool diagnosis + script discipline (moved verbatim from SKILL.md)

**State-layered tool diagnosis**: diagnose AT the failing layer, never generalize one layer's symptom to total failure:

```
installed?   -> no -> install (ownership tiers)                        | yes v
registered?  -> no -> register (agent-do)                              | yes v
connects?    -> no -> connection-layer diagnosis (port/token/env/deps) | yes v
capable?     -> no -> capability probe (version/API/contract)          | yes v
input ready? -> no -> input completeness (path/permission/format)      | yes -> use it
```

Rules: (1) repair AT the failed layer — jumping tools is INVALID (the decompiler XOR family (issue 210) is a lane choice, never a layer-failure fallback); (2) gathered facts gate the next action (`echo '{"python_version": "3.14"}' | python <SKILL_DIR>/scripts/decision_lint.py "pip install idapro"`, exit 1 = BLOCKED); (3) a fallback while the primary is repairable is decision invalidity; (4) reports name the LAYER, never a "dead" verdict.

**Script discipline**: reusable logic references an existing CLI in `scripts/` or is written as a parameterized CLI there — never inlined as an inline `python -c` snippet or a heredoc in a dispatch prompt; one-off diagnostics may run inline. Checklist → `references/contracts/cli-script-checklist.md`.
