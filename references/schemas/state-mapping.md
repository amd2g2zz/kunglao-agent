# State Mapping — kunglao claim workflow ↔ note schema two-layer mapping (#336)

kunglao tracks claims in `claim-register.yaml` with workflow states; facts carry
the malware-veri-notes schema (`status` = claim strength, `verify_status` =
verifier gate). Before #336 these vocabularies collided (facts used
`PARTIALLY-VERIFIED` as a schema status). This document is the explicit mapping
both consumers must implement.

## 1. Two-layer mapping table

| claim-register workflow state | fact `status` (claim strength) | `confidence_band` | `verify_status` (verifier gate) | `confidence` | `confidence_zh` |
|---|---|---|---|---|---|
| OPEN | OPEN | (omit) | pending | (omit) | (omit) |
| STAMP (claimed, unverified) | VERIFIED (direct, high-confidence evidence) or INFERRED (medium) | (omit) | pending | high or medium | 可确认 or 倾向于 (leans-toward) |
| INFERRED (maker produced, no L1 yet) | VERIFIED (direct, high-confidence evidence) or INFERRED (medium) | (omit) | pending | high or medium | 可确认 or 倾向于 (leans-toward) |
| PARTIALLY-VERIFIED (L1 passed, L2 pending) | VERIFIED or INFERRED | (omit) | partial | high or medium | 可确认 or 倾向于 (leans-toward) |
| PARTIALLY-VERIFIED + `boundary_type: pure_negative` | NEGATIVE | (omit) | partial | high | 不支持 (does-not-support) |
| PROVEN (maker + independent checker passed) | PROVEN (verifier-side) | PROVEN-FULL | passes | high | 可确认 (confirms) |
| DEFERRED | DEFERRED | (omit) | pending | (omit) | (omit) |
| REFUTED | REFUTED | (omit) | passes | high | 可确认 (confirms) |

**Who writes which status (the canonical contract).** MAKER-authored facts
use `status: VERIFIED` (direct, high-confidence evidence) or `INFERRED`
(medium), or `NEGATIVE`/`REFUTED`/`OPEN`/`DEFERRED`. `status: PROVEN` (+
`confidence_band: PROVEN-FULL`) is the VERIFIER-side post-verification
shape on the fact a claim links — the promotion write-back
(`scripts/fact_status_sync.py`) writes it after the claim settles. The
maker never writes `PROVEN`; verifier/method provenance rides
`provenance` / `creator` / `verified`, never the status token.
`verify_status` is the separate verifier-gate field and is never inherited:
a maker fact stays `pending` until the gate runs. The delivery face
(`hooks/dispatch_gate.py::_delivery_verified`) accepts a fact as
verified-delivery when its `status` is `PROVEN` or `VERIFIED`, or its
`verify_status` is `passes`.

Note: `confidence_zh` values are the schema's literal five-verb glosses, pinned by
`scripts/lint_facts.py` (`VALID_CONFIDENCE_ZH` / `CONFIDENCE_ZH_RULES`) — they stay Chinese
by contract; the parenthesized English is the semantic translation, not a legal value.

Notes:
- `PARTIALLY-VERIFIED` and `STAMP` are workflow states and MUST NOT appear in
  fact frontmatter (`lint_facts.py` errors with `BAD_STATUS`).
- `status` ≠ verification. `verify_status: passes` on an `INFERRED` fact means
  the applied gate passed but promotion is incomplete — that is what
  `partial` encodes; the register stays authoritative.
- Migration policy (migrate_facts.py): fact-file truth wins over `_INDEX.md`
  claims; claim strength is preserved (`PROVEN` stays `PROVEN`,
  `PARTIALLY-VERIFIED` → `INFERRED/partial`). Re-verification is never done by
  the migration.

## 2. Which layer each consumer reads

| Consumer | Layer | Reads |
|---|---|---|
| `scripts/convergence_check.py` (#331, #500) | workflow + schema bridge | `claim-register.yaml` statuses + `facts/_INDEX.md` status column: a row counts as partial under the workflow vocabulary (`PARTIAL_STATUSES`) OR under the schema vocabulary (`INFERRED` + the fact file still owes verification — `verified:` pending/partial) |
| `scripts/fact_contradiction_gate.py` | workflow | `facts/_INDEX.md` rows with status `PROVEN` |
| `scripts/kunglao_verify.py` (#332) | schema + extension | `claim_id`/`reproduce`/`expected`/provenance `recompute_script` |
| `scripts/lint_facts.py` (this change) | schema | all 12 mandatory + extension presence |
| malware-veri-notes `lint-notes.py` | schema + extension | fact fields incl. kunglao extension keys |
| malware-veri-notes `handoff-check.py` | schema | `verify_status` on cited notes |

`facts/_INDEX.md` status column carries the schema-layer fact status
(`PROVEN`/`INFERRED`/`NEGATIVE`/`REFUTED`/`OPEN`/`DEFERRED`/`VERIFIED` —
the #538 single-schema write gate `tools/_lib/index_schema.py:
FACT_STATUSES` refuses anything else, and `scripts/update_index.py`
upserts through it). `migrate_facts.py` regenerates `facts/_INDEX.md`
from the migrated frontmatter via `_workflow_status()`. Because both
vocabularies have been observed in the column across workspaces, the
convergence reader (#500) bridges them: workflow rows match
`PARTIAL_STATUSES`; schema rows match on `INFERRED` + the fact file's
own `verified:` field still owing (pending/partial). Verified facts
never count under either vocabulary.

## 3. kunglao extension layer

`claim`, `reproduce`, `expected`, `verified` are kunglao extensions declared
ABOVE the schema (the schema's 12 mandatory fields are the contract; these four
are the kunglao L1-mechanical-verification contract, owned by #332). They are
required on every kunglao fact, validated for key presence by
`lint_facts.py`/`lint-notes.py`, and their value semantics belong to
`kunglao_verify.py`. `reproduce`/`expected` never double as `promotion_gate`.

## 4. ICD-203 nine rules → landing fields

| # | ICD-203 rule | Landing fields |
|---|---|---|
| 1 | Source quality & credibility | `provenance[].credibility` (Admiralty A1-F6) + `evidence/_index.json` `source_reliability` (icd203-source-reliability) |
| 2 | Uncertainty expression | `confidence` (high/medium/low, mandatory) + `confidence_zh` 5-verb mapping |
| 3 | Information vs judgment separation | `type: fact` vs note types; `source: analyst-judgment` singled out; `inference` excluded from PROVEN |
| 4 | Alternative hypothesis analysis | `alternatives: [{hypothesis, rejected_because}]` (ACH trace on major judgments) |
| 5 | Customer relevance | `claim_id` ↔ `claim-register.yaml` `answers_question` ↔ `task_spec.yaml` primary questions |
| 6 | Logical argumentation | body convention claim/evidence/warrant + `depends_on` edges + `## Code excerpt` |
| 7 | Judgment consistency / change | `supersedes` / `superseded_by` / `amends` (two-way, lint-checked) + #331 retraction chain |
| 8 | Accuracy | verification chain: `verify_status` + `verified` + `reproduce`/`expected` L1 oracle (#332) |
| 9 | Visual evidence | `provenance` `role: screenshot` entries |

## 5. Follow-up hooks (not part of this change)

- `agents/kunglao-worker.md` (#310 domain): point the fact-writing section at
  `templates/fact-frontmatter.md` and the slugged id convention.
- `scripts/convergence_check.py` / `scripts/priority_ratio.py` (#331 domain;
  `priority.py` renamed by #499): consume this mapping when reconciling
  register statuses with fact statuses.
- `handoff-check.py` (malware-veri-notes, live dir): integration hook is a
  one-liner — run `lint_facts.py <workspace>` before the notes gate; lint
  failure = non-conforming (wrapper is independent until then).
- Fact FILE renaming to `F<NNN>-<slug>.md` (the canonical layout per
  convergence_check v1.9.8 note) needs coordinated register/worker/prompt
  updates; #336 slugs the frontmatter `id` only. New facts should use the
  slugged filename from the start.
- `claim-register.yaml` `fact:` fields keep the old ids for now (kunglao_verify
  resolves `facts/<id>.md`); update together with the file rename.
