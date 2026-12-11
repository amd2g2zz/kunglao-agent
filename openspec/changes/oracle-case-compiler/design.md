# oracle-case-compiler — design

## Question extraction

`primary_questions` accepts three item shapes (the canonical parse plus
a text face):

| item | qid | target_pq |
| --- | --- | --- |
| `str` | none (its competition token is the case id) | the string |
| `{id, question, ...}` | `id` | `question` |
| `{id, q, ...}` | `id` | `q` |
| one-key legacy `{qid: text}` | the key | `text` (the key when null) |

Precedence inside an id-bearing dict is `question` then `q`. A dict that
declares neither is REFUSED: the compiler cannot make `target_pq` "the
question text" out of an id or a serialized mapping, and silently doing
so is the defect this change removes. Duplicate ids and empty strings are
refused for the same reason.

String entries keep the historical case ids (`case-pq-01`, ...). They
declare no question id, so their competition token is the case id
(`pq-case-pq-01`); dict entries use `pq-<id>`, matching the hypothesis
seeder's convention.

## Case anatomy mapped onto the runner's admission lints

The runner's own faces define the contract; the compiler satisfies them
instead of relaxing them:

| runner lint | compiled doc |
| --- | --- |
| expected shape (`field` + `value` + refs or pending) | `{field: verdict, value: PASS, evidence_refs: [evidence/intake-anchors.yaml]}` |
| refs resolve under `facts/` or `evidence/` | the compiler writes `evidence/intake-anchors.yaml` |
| mutations non-empty with `field` | `{field: verdict, kind: omit}` |
| hypothesis_ref resolves | a minted OPEN PASS arm |
| update_map non-empty, ids OPEN in the same group | `green_up: [pass arm]`, `red_up: [fail arm]` |
| competitor group has >=2 OPEN members | the PASS/FAIL pair lives in `pq-<token>` |
| channel declared | mapped from `verification_method` |
| action-signature dedup | one case per group; distinct tokens |
| semantic 4-tuple | `hook-state` / `canary-agreement` / `{all: true}` / the question |

`canary-agreement` is the right mechanical criterion: the registered
client's `verdict` output must agree with the declared completion anchor
(PASS) that the intake pre-registered. The comparator is a field
comparison — no LLM.

## Hypothesis arms

Reusing the seeder's single scaffold is not enough: the runner requires a
live competition of at least two OPEN hypotheses in the linked group.
The compiler therefore mints one pair per question:

```
pq-<token>
  H-NNN  PASS arm  body marker: oracle-case-arm:<token>:pass
  H-MMM  FAIL arm  body marker: oracle-case-arm:<token>:fail
```

The case links the PASS arm. Green raises the PASS arm; red raises the
FAIL arm — a genuine cross-candidate update, not a vacuous one. Each arm
body also carries `pq:<id>` when the id is a bare token, so the store's
PQ binding sees it and the seeder does not add a redundant singleton.

Arms are reused by body marker when they are already OPEN. A terminal
marked arm is history and is never reopened; the compiler mints a fresh
one. Ids are allocated from the free `H-NNN` range (file stems counted,
so a malformed file cannot cause a silent overwrite).

No candidate strings are written: the bets are the two verdict faces of
the declared anchor, not invented analysis content.

## Anchor evidence artifact

`arm` writes `<ws>/evidence/intake-anchors.yaml` (schema
`oracle-case-anchors/1`) with the goal, success criterion, method,
acceptance rows, and the compiled questions. Every case points its
`evidence_refs` at this one artifact. It is a DECLARATION file produced
from the intake contract — the lawful source named by the issue — and it
resolves under the runner's evidence-root rule.

The file is regenerated atomically on every arm call; case files remain
write-once.

## Refusal and retention

`arm` validates in this order:

1. parse the anchors (question/refusal faces fire before any write);
2. pre-build the docs and run `oracle_case_admission.lint_case`;
3. write the evidence artifact and ensure the hypothesis arms exist;
4. rebuild the docs from the actual ids, run the semantic lint again,
   then run `oracle_runner.load_cases` over a unique staging directory
   under `runs/` (the runner derives the workspace from
   `<ws>/oracle/cases`, and the staging path preserves that depth);
5. only then write the missing case files.

Any refusal returns `(1, "refused: <named reason>")` and leaves no case
doc behind. The staging directory is removed in a `finally`. A failed
compile is therefore visible at the init tail (WARN) and re-runnable,
never a silently retired case.

## Decisions beyond the spec

- **Missing question text is a refusal, not an id fallback.** The issue
  says `target_pq` is the question field; falling back to an id would
  reintroduce a "target is not a question" case by another name.
- **One shared evidence artifact.** The ref grammar has no fragment
  addressing, so per-question granularity inside one file would be
  cosmetic. One file keeps all refs resolvable and auditable.
- **String entries get a synthetic competition token.** They declare no
  id, and using the raw string (spaces) would break the store's bare
  token binding. The case id is stable and idempotent.
- **The full runner lint runs over staging before writes.** The semantic
  lint alone cannot see ref resolution or hypothesis width; staging gives
  the exact `load_cases` acceptance without publishing a half-lawful set.
- **Existing case files stay untouched.** The compiler repairs new
  output; legacy docs are the admission sweep's business.
