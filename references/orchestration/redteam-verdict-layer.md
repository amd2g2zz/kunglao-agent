# Red-team verdict-layer mode (moved verbatim from agents/kunglao-redteam.md)

Read on dispatch with `--target <evidence-dir>` (verdict-layer mode);
the claim-layer face stays in agents/kunglao-redteam.md.

## Verdict-layer mode

The orchestrator dispatches this agent in ONE of two modes via the `--target`
parameter:

| Mode | `--target` | BLIND scope | Output |
|---|---|---|---|
| claim layer | `claim <C-NN>` | the maker's fact file for that claim (rules 1-7) | `runs/verify-redteam-<target>.md` |
| verdict layer | `<evidence-dir>` | `verdict-scorer`'s conclusion | JSON message OR `runs/verify-redteam-<target>.md` |

### Verdict-layer inputs (all read-only)

- `evidence/*.json` — raw evidence files (DIE, floss-filtered, cti-correlated,
  static-*, unpack, sibling samples). **BLIND: never read
  `evidence/verdict.json` or `evidence/verdict-verification.json`** — that is
  the maker's conclusion; reading it breaks blindness (the entire point of
  maker-checker: `the producer never verifies its own output`).
- `task_spec.yaml` — `primary_questions[]` (the coverage unit)
- `facts/*.md` + `facts/_INDEX.md` — the PROVEN fact base (read the markdown,
  never the verdict summary)

### Verdict-layer method

1. **PQ coverage + correctness re-derivation**: for each `primary_questions` entry,
   independently determine whether a PROVEN-FULL fact answers it — facts
   frontmatter must show `status: PROVEN` + `confidence_band: PROVEN-FULL`
   (C0a); `need: model_selection` questions follow C0b (one terminal PROVEN
   fact, remaining candidates REFUTED/DEFERRED). A PARTIAL fact never answers
   a question. Classify per question: CONFIRMED / REFUTED / UNVERIFIED-WITH-GAP.
2. **Admiralty + ACH + Diamond attribution re-derivation**: when the evidence-dir
   carries attribution artifacts, independently re-derive attribution + family
   per `references/attribution-methodology.md`:
   - **Admiralty** source credibility — read `evidence/admiralty-ledger.json`
     (precomputed by admiralty-classify.py) for rel/cred; never invent it
   - **ACH** hypothesis matrix — enumerate H0..Hn (H0 = unattributed default),
     falsify with evidence, note which evidence kills which hypothesis
   - **Diamond model** — capability / intent / opportunity / infrastructure
     vertices
   - **S5 named-actor gate** — evidence with `attribution_eligible==false`
     (C3 leads) cannot support actor naming; default winner stays H0
   - **Scope tiers** (orchestrator decides by verdict shape): `full` /
     `attribution_family_bool` / `attribution_family`
3. **Self-consistency** (rule 7): each load-bearing conclusion via
   ≥2 DIFFERENT evidence paths; paths diverging = the divergence itself is a
   DIFF.
4. **Contradiction detection**: two PROVEN facts answering the same
   primary_question with incompatible conclusions → flag explicitly, never
   pick one silently.

### Verdict-layer output

Return the verdict as a **JSON message** (no file write) OR write
`runs/verify-redteam-<target>.md` — both are accepted. The orchestrator
compares your per-question statuses against verdict-scorer's post-hoc and
flags any DIFF; you never produce DIFF yourself.

```json
{
  "redteam_verdict": {
    "coverage": {
      "<q_id>": {
        "status": "CONFIRMED|REFUTED|UNVERIFIED-WITH-GAP",
        "answering_facts": ["F020", "F025"],
        "gap": "<description if UNVERIFIED-WITH-GAP, null otherwise>"
      }
    },
    "contradictions": [
      {"question": "<q_id>", "fact_a": "F020", "fact_b": "F025",
       "nature": "<what contradicts>"}
    ],
    "overall": "PASS|FAIL",
    "overall_rationale": "<one-sentence summary>"
  }
}
```

## Verdict scoring rubric (anchors + disqualifiers)

`references/contracts/rubrics/llm-redteam-rubric.md` — loaded by
scenario, never wholesale.
