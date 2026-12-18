# External-prior recon — prior-intelligence playbook (family: external-prior-recon)

> Purpose: BEFORE the analysis chains start, aggregate public reverse-engineering
> knowledge about the target (articles, write-ups, reports), distill it into
> graded priors, and land them where they steer the task graph, the worker
> rollouts, and the skill nursery. The intel is REFERENCE material with
> explicit noise controls — it never replaces independent derivation.
>
> Boundary (B4-1 compatible): aggregate PUBLIC TECHNIQUE WRITE-UPS only.
> NO IOC / indicator / sandbox-verdict intelligence queries (VirusTotal
> file reports, ANY.RUN, Hybrid-Analysis submissions are out — those are the
> banned CTI-agent territory), and the local file NEVER leaves the machine.
> Hash-only external metadata lookups belong to a future CTI-key face, not
> this playbook.

## Stage R1 — intent-keyed lightweight research

Generate query sets from the user's reverse-engineering intent (the intake
`goal_verbatim` + `primary_questions`), NOT from generic sample names:

- technique-targeted: `"<target> <so|dll|dylib> signature algorithm reverse engineering"`
- ecosystem-targeted: `"<target> protocol analysis write-up"`, `"<target> request signing"`
- family-targeted (when a sample family is suspected): `"<suspected family> analysis"`

Aggregate with WebSearch/WebFetch into a RAW INTEL CARD per source — each
entry carries `url` + `retrieval_date` + `excerpt` (the load-bearing 2-5
sentences, quoted verbatim) + `claimed_findings` (what that source says was
achieved). Land the raw cards at `evidence/intel/raw-<slug>.md`.

## Model routing (S7 complexity-routed-model-tiers contract)

The recon face is model-routed per work stage, per the S7 rule
"purely-mechanical → light; any implicit-reasoning content → never light";
the checker is invariant across tiers (a wrong tier surfaces as a gate
failure, never silent quality loss):

| Stage | Signal set | Tier |
| --- | --- | --- |
| R1 research + excerpt | purely-mechanical (search, fetch, verbatim quote + URL/date) | **light** — the default worker model |
| R2 distillation + grading | implicit-reasoning-dense (cross-source comparison, credibility/noise judgment, falsifier extraction, source-independence) | **never light — the session's main model tier** (S7: never above the session's main model) |
| prior verification | kill-clause experiment + redteam blind check | unchanged across tiers (the gate owns safety) |

Routing mechanism (P1): the R2 distillation dispatch runs as a SEPARATE
session with the high tier selected via the session's model env
(`ANTHROPIC_DEFAULT_*_MODEL` override) — the dispatch envelope stays
unchanged; per-dispatch `model_hint` in envelope v2 is the P2
generalization. R2 must never inherit the R1 session (grading the same
context that produced the raw cards breaks the independence the grading
exists to provide).

## Stage R2 — distillation with cross-validation (noise controls)

Run the gathered cards through distillation (cleaning → clustering →
quality → conflict/duplicate → store). Every distilled prior gets ONE of
three grades, mechanically derived:

| Grade | Derivation | Consequence |
| --- | --- | --- |
| `corroborated` | ≥2 independent sources state the same technique/conclusion | may mint a family-layer hypothesis + enter the oracle reference card |
| `single-source` | exactly one source | reference-card only, marked low-confidence in the dispatch |
| `contested` | sources disagree (e.g. "is AES-CBC" vs "is XXTEA") | becomes a PARALLEL-VERIFICATION claim pair — each variant gets its own kill clause; never silently pick one |

Hard rule: every distilled prior MUST carry a **falsifier** — a runnable
experiment that would disprove it (the challenge grounding rule). A prior
without a falsifier is demoted to an ungraded note and never reaches the
hypothesis channel. Conflicting grades are never averaged: contested pairs
stay contested until a worker's derivation resolves them.

## Three landing points

1. **Prior hypotheses** — register via `scripts/rlvr/hypotheses.py`
   `mint_hypothesis(layer="family", family=<family>, statement=<distilled
   claim + grade + sources>)`; the kill-experiment clause comes from the
   falsifier. The orchestrator binds them into the claim's hypothesis
   fields at claim birth (#794 shape) and may lift corroborated priors in
   `claim_deps`/priority decisions.
2. **Task-graph guidance** — corroborated priors raise the priority of the
   claims they de-risk; contested pairs spawn parallel verification claims
   (dep fan-out via `claim_deps.yaml`). This is ADVICE to the orchestrator's
   ranking face, recorded with `reasoning:` — never a queue jump.
3. **Skill nursery candidates** — a distilled procedure that generalizes
   (would help any future sample of this class) lands as a T2 draft in
   `references/lessons/` (two-stage nursery; promotion stays evidence-gated).
   Sample-specific findings stay in T1 facts — never distilled upward.

## Oracle reference card — dispatch REFERENCE discipline

Corroborated priors land in the worker dispatch as a `REFERENCE` block:

- the prior, its grade, its sources, and its falsifier experiment;
- the worker MAY consult it, but the blind discipline is unchanged: the
  worker's conclusion must come from its own derivation path. **Echo hedge** (the #797 anti-echo discipline): a conclusion that equals the prior's value without a
  second independent derivation path is NOT a pass — self-consistency
  applies exactly as for checker-derived values;
- a graded `low`/`contested` prior is labeled as possibly misleading in
  the dispatch;
- the worker's final status line reports `| prior_useful: yes|no|misleading`
  (same shape as `recall_useful`) — this feeds the intel-drift accounting.

## Circuit breaker — noise dominates

`prior_useful: misleading` outcomes accumulate per workspace. When the
misleading ratio crosses 50% of graded prior uses (≥3 uses), the recon
face declares `intel-noise-dominant` and the next chains run WITHOUT
reference cards (priors stay registered for the ledger; the dispatch
simply stops carrying them). The A/B harness can measure guided-vs-blind
directly from this accounting.

## Deciding whether recon runs at all

Run `python scripts/init_recon_gate.py <workspace>` after intake
confirmation. The gate prints a JSON decision:

- `skip`: benchmark / CTF / test-class task_spec, or no web research
  supply — recon would be pure overhead; do not ask the user;
- `warn`: web research supply exists but no CTI keys are deployed
  (VT/AnySearch-class API keys) — a WARN line suggests deploying them
  before the NEXT engagement; this run proceeds with public-write-up
  aggregation only;
- `ask`: real target + supply — the init-worker asks the user
  (deep research / local-probe only / skip) and records the choice.

The gate NEVER runs external queries itself and NEVER blocks init.
