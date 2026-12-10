# Fact Frontmatter Template — kunglao × malware-veri-notes aligned schema

Authoritative template for kunglao fact files (`facts/F<NNN>-<slug>.md`).
The schema is defined by `malware-veri-notes/references/frontmatter-schema.md`
(live skill dir, not this repo). This template is the kunglao-side projection:
the 12 mandatory fields of the schema, plus the documented kunglao extension
layer. Validation: `python scripts/lint_facts.py <WORKSPACE>` — a fact that
fails lint is unqualified and must not enter the fact base.

Lane scope (issue 208): the 12 mandatory fields + the kunglao extension
layer are the STRUCTURAL core — they hold for every lane. The
`malware-veri-notes` import is the MALWARE projection of that core: its
`source` enum, its ICD-203 credibility defaults and the `role: sample_raw`
provenance entry assume a binary sample under `bins/<sha>`. A non-malware
lane (algorithm / protocol / web / data / app) keeps the same structural
fields and re-labels the provenance roles to its own material (see
"Lane-scoped provenance roles" below); it never fabricates a `sample_raw`
entry for an artifact it does not have.

## 12 mandatory schema fields

| # | Field | Rule |
|---|-------|------|
| 1 | `id` | `<FNNN>-<slug>`; unique in the whole project; the file is `facts/<id>.md` for new facts |
| 2 | `type` | `fact` |
| 3 | `title` | Human-readable, unicode allowed |
| 4 | `status` | Claim strength: `PROVEN`/`INFERRED`/`NEGATIVE`/`REFUTED`/`VERIFIED`/`OPEN`/`DEFERRED`. The maker writes `VERIFIED` (direct, high-confidence evidence) or `INFERRED` (medium); `PROVEN` (+ `confidence_band: PROVEN-FULL`) is the verifier-side post-verification shape, never the maker's token. Workflow states (`PARTIALLY-VERIFIED`, `STAMP`) are NOT legal here — see `references/schemas/state-mapping.md` |
| 5 | `created` | ISO date the node was first written. Never backdate |
| 6 | `last_reviewed` | ISO date of last audit; ≥ `created` |
| 7 | `source` | 8-value enum (below) |
| 8 | `confidence` | `high`/`medium`/`low` — must match the status×source matrix (below) |
| 9 | `claim_id` | `C-NNN` stable claim id (matches claim-register.yaml) |
| 10 | `boundary_type` | One of 9 values (below) |
| 11 | `promotion_gate` | The promotion CONDITION, not a verification command. Empty exactly for `confirmed`/`pure_negative`/`contradiction`/`coordinate` |
| 12 | `provenance` | ≥1 entry, each with `role` + `path`/`url`/`bytes` + `content_sha256` + `credibility` |

Plus the schema pin: every fact carries `schema_rev: 2` in its
frontmatter — the revision of THIS template it was written against. The
schema authority lives in the live skill dir
(`malware-veri-notes/references/frontmatter-schema.md`); the pin makes
silent semantic drift mechanically detectable (`lint_facts` reports
`active_schema_rev: 2` so consumers can compare).

## source enum (8 values)

`static-decompile` · `dynamic-trace` · `frida-capture` · `qiling-emu` ·
`vt-pivot` · `public-osint` · `inference` · `analyst-judgment`

## status × source × confidence matrix

| status | legal source | confidence |
|--------|--------------|------------|
| PROVEN | any except `inference` / `analyst-judgment` | `high` only |
| INFERRED | any | `medium` only |
| NEGATIVE | static-decompile / dynamic-trace / qiling-emu / vt-pivot / public-osint | `high` only |
| REFUTED | any except `inference` / `analyst-judgment` | `high` only |
| OPEN / DEFERRED | omit both fields | omit |

## boundary_type (9 values) + promotion_gate

- Open boundaries (`capability_not_executed`, `link_not_closed`, `source_derived`, `observation`, `numeric`): gate MUST be non-empty — write the exact evidence that would reclassify this fact as `confirmed`. NOT `L1 sha256 reproduce via …`.
- Empty-gate types (`confirmed`, `pure_negative`, `contradiction`, `coordinate`): gate MUST be empty.
- `pure_negative` pairs with `status: NEGATIVE` and (if set) `confidence_zh: 不支持`.

## provenance entry (with ICD-203 #1 credibility)

```yaml
provenance:
  - {role: sample_raw,        path: bins/<sha1>, content_sha256: "<64-hex>", credibility: A1}
  - {role: decompiled_c,      path: evidence/static-ghidra.json, content_sha256: "<64-hex>", credibility: A2}
  - {role: recompute_script,  path: runs/verify-fNNN.py, content_sha256: "<64-hex>", credibility: A2}
```

### Lane-scoped provenance roles (issue 208)

`role: sample_raw` + `path: bins/<sha1>` is the MALWARE-lane shape. Other
lanes name their own material with the same entry structure (`role`,
`path`, `content_sha256`, `credibility`):

| lane | first provenance role | `path` points at |
|------|----------------------|------------------|
| malware | `sample_raw` | `bins/<sha1>` |
| algorithm | `reference_pair` / `trace_dump` | the recorded input→output pairs and trace dumps under `corpora/` (or the lane's own dir) |
| protocol | `capture_log` | the pcap / frame capture under `evidence/` |
| web | `capture_log` / `page_snapshot` | the recorded request/response or page snapshot |
| data | `dataset` | the dataset path (record format + row count in the fact body) |
| app | `package_raw` | the package file + its declared contract surface |

A non-malware lane never writes a `sample_raw` entry for a sample it does
not mount (the lane check set does not require `bins/`, and init seeds no
sample claim); the credibility letter/number rules above are unchanged.

## Web-lane slim contract (issue 803)

On a workspace whose `task_spec.yaml` declares `lane: web`, the mandatory
set slims to the **6 load-bearing fields** — `id`, `type`, `title`,
`status`, `source`, `claim_id` (type stays through the structural
`type: fact` check; `created`/`last_reviewed`/`confidence`/
`boundary_type`/`promotion_gate`/`provenance` and the kunglao extension
layer are OPTIONAL — writable, never mandatory). The `source` enum gains
the web-native values registered by `scripts/evidence_certify.py`
(single source):

`capture` · `replay` · `fresh-input` · `offline-execution`

These are observational evidence classes and are legal wherever the
malware observational set is (PROVEN/VERIFIED/REFUTED included); off the
web lane they are NOT in the enum. Evidence-strength certification on
the web lane rides the certification row
(`evidence/cert-<claim>.json`, schema `evidence-cert/1`) — the
replayable declaration whose replay instruction the face executes; see
`scripts/evidence_certify.py`.

- `content_sha256` = sha256 of the artifact bytes (migrate_facts.py computes it).
- `credibility` = Admiralty code `{letter}{digit}`: source reliability A (completely
  reliable) → F (unreliable) × information credibility 1 (confirmed) → 6 (cannot be
  judged). Role defaults: sample_raw/capture_log/screenshot/hex_bytes_inline → `A1`;
  decompiled_c/disassembled_s/recompute_script → `A2`; `other` → `B3`; `cti-*` files → `C5`.
- Hard rule: any script called from `reproduce:` MUST be a provenance entry with
  `role: recompute_script`.

## kunglao extension layer (above the schema)

kunglao keeps six fields the schema does not define. They are an explicit
extension layer — consumed by `scripts/kunglao_verify.py` and the #379
round-credit settlement, NOT part of the 12 mandatory fields; all six are
known to `lint_facts` (`creator` is optional at the schema level, the rest
are REQUIRED on every kunglao fact). Above them sit two OPTIONAL hypothesis
fields — `uncertainty` and `next_probe`, the open-hypothesis pair documented
below.

`creator` carries CREATION-TIME expectations the schema layer cannot
express: the worker echoes it into the fact frontmatter the moment the
fact is written (same channel as `claim_id` / `trace_id`), and
`lint_facts` emits `MISSING_CREATOR` (warning, never error — existing
facts are write-guarded carriers and are never backfilled by tooling)
when a fact lacks it while its claim has dispatch anchors
(`runs/.dispatch-anchor-<key>.jsonl`).

| Field | Meaning |
|-------|---------|
| `claim` | kunglao claim summary line (kept for worker/verify compatibility) |
| `reproduce` | L1 mechanical reproduce command (runs with cwd=facts/) |
| `expected` | L1 oracle: sha256 of reproduce stdout, or assignment-class `field=value` assertions |
| `verified` | date of last L1 pass (`pending` when none yet) |
| `trace_id` | #879 mission chain id `tr-<mission>-<seq>` (optional; worker echo, same channel as `claim_id`) |
| `creator` | #379/#648 round-credit provenance: the dispatch claim id that wrote this fact — `creator: C-<NNN>` (the claim the dispatch executed; the live #634 settlement feed keys its `dispatch_id` on exactly this id). Optional in the schema; written by the worker AT CREATION whenever the dispatch carries a claim id. A fact that lands without it while its claim has dispatch anchors (`runs/.dispatch-anchor-<key>.jsonl`, key = claim id without dashes) draws a `MISSING_CREATOR` lint WARNING — the trace_id fallback attributes to the mission, never to the dispatch |
| `created_by_dispatch` | Harness stamp: the dispatch that created this fact (the dispatch-ledger id), written at fact-write time by the harness — never worker-typed. Settlement keys the fact's production credit on it; a fact without it keeps the named `creator-stamp-missing` fallback |

### `evidence_class` — the evidence-grade class (claim gate input)

`evidence_class` is the fifth extension field, optional in the frontmatter
but REQUIRED whenever the fact answers an algorithm-recovery claim:

| value | means |
|-------|-------|
| `triage` | string/byte-level scanning without decompilation or execution (unzip + grep, strings, raw byte sweeps) |
| `decompile` | decompiled source or decompiler-grade index/taint (jadx source tree, dexdc index/taint, ghidra/IDA decompile) |
| `dynamic` | runtime observation (frida/dynamic trace, qiling emulation) |

Read it as a GRADE, not a tool name: `source: static-decompile` does NOT
imply `evidence_class: decompile` — an unzip+grep fact carries the
`static-decompile` source enum while its evidence class stays `triage`.

`scripts/register_proven_gate.py` reads this field on `→PROVEN`
transitions: an algorithm-recovery claim (identified by scope keywords in
its register text: key schedule / crypto constant / state machine /
algorithm verify) whose facts are ALL triage-grade fails admission with
`evidence-class` named in the reason. An absent or unrecognized value is
graded `triage` (fail-closed — an undeclared class is not a claim of
strength); `scripts/lint_facts.py` reports an unrecognized value as
`BAD_EVIDENCE_CLASS`.

### `uncertainty` + `next_probe` — the open-hypothesis pair (issue 584)

Two optional string fields that complete the structured analysis object
OVER the fact substrate — additive extension fields, never a new object
type. Both are absent in the common case; write one only when the worker
genuinely carries it:

| Field | Meaning |
|-------|---------|
| `uncertainty` | the explicit counter-hypothesis / not-yet-confirmed note — "key source unconfirmed; call paths could also be compression". The refutation face at fact level, not only at settlement-failure gap-note time; a red-team pass MAY cite it |
| `next_probe` | the next runnable experiment that would move this fact — phrased so the dispatch face can consume it verbatim as a sub-goal |

Relationship to `promotion_gate`: the gate is the CONDITION (the evidence
that reclassifies the fact), `next_probe` is the EXPERIMENT that tests
that condition. A `next_probe` without an open gate condition is filler —
prefer absent.

`lint_facts` shape: each is a non-empty string when present
(`BAD_UNCERTAINTY` / `BAD_NEXT_PROBE` otherwise). These are optional
fields — per the schema pin discipline, adding them is NOT a
`schema_rev` bump.

Plus the verifier gate: `verify_status` ∈ `pending`/`partial`/`passes`/`fails`/`stale`
(schema Layer-4 field). It is a separate field and is never inherited: a
maker fact stays `pending` until the verifier signs off. Two-layer mapping
(fact status ↔ claim-register workflow state ↔ verify_status):
`references/schemas/state-mapping.md`.

## Complete example — verifier-side shape (passes lint_facts.py on first write)

The example below is the VERIFIER-side shape (post-verification):
`status: PROVEN` + `verify_status: passes`; the verifier also records the
`confidence_band: PROVEN-FULL` that C0a grades on the fact the claim links.
A maker writes `status: VERIFIED` (direct, high-confidence evidence) or
`INFERRED` (medium) and leaves `verify_status: pending`.

```yaml
---
id: F999-example-c2-endpoint
type: fact
schema_rev: 2
title: "C2 endpoint extraction from XOR-encoded config"
status: PROVEN  # verifier-side post-verification shape — the maker writes VERIFIED
verify_status: passes
created: 2026-08-13
last_reviewed: 2026-08-14
source: static-decompile
evidence_class: decompile
confidence: high
claim_id: C-999
creator: C-999
boundary_type: observation
promotion_gate: "Runtime capture of HttpSendRequestW to the decoded endpoint from this process"
confidence_zh: 可确认
provenance:
  - {role: sample_raw, path: bins/865e8eb489b2935b745502026a81e1ef9a6ad6b9, content_sha256: "6cecd136d02b71948cdc8a36251c977629a877da5696d5631bf6b63289b3b9c5", credibility: A1}
  - {role: decompiled_c, path: evidence/static-ghidra.json, content_sha256: "271ebfab8606ca68137cb9573c563713e6bf8613736722aabe535ccc06bc8346", credibility: A2}
  - {role: recompute_script, path: runs/verify-f999.py, content_sha256: "271ebfab8606ca68137cb9573c563713e6bf8613736722aabe535ccc06bc8346", credibility: A2}
claim: "C2 endpoint extraction from XOR-encoded config"
reproduce: "python ../runs/verify-f999.py"
expected: "c2_endpoint=cdk.steam.work xor_key=0x4d"
verified: 2026-08-14
---
```

On use: replace `F999`/`C-999`/hashes/dates; `content_sha256` values are the real
sha256 of each artifact (`python scripts/migrate_facts.py` computes them, or
`sha256sum <path>`); delete `confidence_zh` if the 5-verb mapping does not apply.

ICD-203 landing fields per rule: see `references/schemas/state-mapping.md`.
