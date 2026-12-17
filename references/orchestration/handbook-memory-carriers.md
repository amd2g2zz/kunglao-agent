# Memory carriers — detail face (moved verbatim from templates/CLAUDE.md.base.tmpl)

Read on demand when writing notes/blocked-carrier decisions; the rendered
workspace CLAUDE.md carries the tier table and the routing discipline.

## Six-carrier contract table

| Carrier | Write what | Who writes, when | When to recall | Correction semantics |
|---------|------------|------------------|----------------|----------------------|
| `claim-register.yaml` | New OPEN claims or status transitions | Worker, when evidence emerges | Every round, before `convergence_check.py` | Status moves forward only with verifier sign-off; history is never edited |
| `facts/_INDEX.md` + `facts/F001-first-finding.md` | Byte-anchored reproducible facts | Worker, on first observation | Every round, on claim cite | A superseding fact lands as a new `F`-series entry; the prior row stays |
| `blockers/` | Blocker files for unresolvable environment/tooling gaps | Worker, after the self-repair ladder fails | Every round, before dispatch | A blocker closes only when its root cause is resolved and recorded |
| `global_plan.txt` | High-level strategy shifts only | Orchestrator, on milestone change | Every round, after the convergence verdict | Amendments append; the prior plan text is preserved under `runs/`; a drift-REJECT amendment is verified — the same drift persisting 3 detection rounds escalates as `plan_repair_overdue` |
| `analysis_state.txt` | Venv path, sample hash, toolchain, worker roster | Init and env repair | Every cold start and post-compact re-entry | The file is authoritative; in-memory guesses are discarded |
| `task-oracle.yaml` | Verbatim task text, open items, deferrals, verdicts | Orchestrator (init writes the skeleton) | Every round, after `convergence_check.py` | Oracle verdicts are terminal until a blocker is filed |

## Write criteria — write to a carrier only when ALL five hold

1. The information is new: a re-read of the existing carrier cannot reconstruct it.
2. It has exactly one owning carrier — no two carriers may both claim it.
3. Its recall trigger is reachable from `convergence_check.py` (per-round and mechanical, never user-prompted).
4. Replacement test (HARD default): a freshly spawned worker with zero conversation history, given workspace read access alone, can locate this information through the recall trigger.
5. It outlives the current round — per-round scratch belongs in `runs/` or the `scratch/` free-zone, never in a carrier.

**When to skip a write** (specific cases, not a general write ban):

- The information already lives in the pointed-to source file; carriers are the source, not a cache.
- It is per-turn scratch state — use `runs/` or `scratch/`.
- Two carriers both want it: pick the canonical one and cross-reference; duplicate nothing.
- It cannot survive a `convergence_check.py` review — transient by definition.

## Tool-search query grammar (from the handbook's tool-search face)

Quoted phrases are atomic (`"unicorn engine"`), `AND`/`OR`/`NOT` + parentheses
(`--find "(ghidra OR jadx) AND dex NOT windows"`); bare words default to the
forgiving OR group (`--match all` → AND); `--capability`/`--tier`/`--cost-max`
combine in the same query. Each hit states `type`/`consume` and a keyword match
score (lexical, not semantic): invoke a tool, fill or adapt a template, or read
a reference — the score ranks for judgment, never gates surfacing.

## Fact naming rule (the lint contract)

The fact id follows the `F<NNN>-<slug>` pattern — `F` immediately followed by 3
or more digits, then a hyphen and a lowercase-hyphenated slug (e.g. id
`F001-first-finding`, file `facts/F001-first-finding.md`; the bare `F-001`
shape is REFUSED by the lint — no hyphen between `F` and the digits, and the
slug is mandatory). The authoritative frontmatter contract is
`.claude/templates/fact-frontmatter.md` — read it before your first fact
write and do not improvise the frontmatter shape.
