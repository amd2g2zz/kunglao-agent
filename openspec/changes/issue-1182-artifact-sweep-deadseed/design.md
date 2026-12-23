# issue-1182-artifact-sweep-deadseed — design

## Rule applied

One rule, applied per candidate sampled by name and first paragraph:

> Process artifacts belong to git history, not the tree.
> Living reference states current behavior only.

A file is deleted when its content is a record of decisions/actions
already taken and nothing live consumes it. A file is kept when its
content is current behavior or a sanctioned, live-consumed artifact; a
mixed file is either reworded (history out) or kept with a recorded
rationale. A capability-bearing file (a CLI) is deleted only when no
dispatch surface teaches it and its subject is migration-era.

## Inventory and disposition

Scanned: `docs/` (root, architecture, design), `references/`
(contracts, governance, orchestration, re-library reports), `tools/`,
`devkit/`.

### Deleted

| Artifact | Content class | Evidence |
|---|---|---|
| `docs/agent-tooling-matrix.md` | migration matrix; its migration landed, frontmatter + hygiene pins are the executable authority | no parser reads it; only two test comments named it |
| `docs/v0.1.3-milestone-issues.md` | generated issue drafts for a closed milestone | zero inbound references |
| `docs/distill-wave2-tool-gap.md` | wave log of a completed distillation pass | zero inbound references |
| `docs/architecture/rl-closing-program-plan.md` | completed closing-program plan | zero inbound references |
| `docs/architecture/rl-value-experiment-plan.md` | completed value-experiment plan | referenced only by the closing plan (deleted with it) |
| `docs/architecture/wiring-census.md` | one-date wiring audit record | referenced only by the value plan |
| `docs/design/1104-terminal-trigger-breaks.md` | postmortem of a fixed break | zero inbound references |
| `docs/design/expert-v2-crosswalk.md` | one-date proposal cross-check | zero inbound references |
| `docs/design/kunglao-closeout-plan.md` | completed closeout plan | referenced only by the superseded phase-B plan |
| `docs/design/external-smdp-phase-b.md` | implemented phase-B design plan, superseded as program head | zero inbound references outside the deleted pair |
| `references/contracts/rubrics/llm-verdict-scorer-rubric.md` | retired judgment spec (superseded by the deterministic executor) | no test or skill applies it; index row asked readers not to apply it |
| `tools/auxiliary/audit_legacy_proven.py` | migration-era workspace auditor; the promotion gate enforces sign-off at write time | only registry/teaching rows; the verdict-scorer agent's tool list names it, which this change removes |
| `tests/test_audit_legacy_proven.py`, `tests/test_audit_traceability.py` | tests whose subject is the deleted auditor | deleted with their subject |

### Kept, with rationale

| Artifact | Why it is living reference |
|---|---|
| `docs/design/archive/*` | explicitly sanctioned design archaeology; `specs/` phase contracts and dedup tests cite it by line anchor, so deletion would rewrite frozen phase contracts |
| `docs/architecture/acceptance-*.md`, `subagent-hook-probe.md` | acceptance records state current behavior together with the executable test anchors; the probe verdict is the runtime-semantics evidence the agent-attribution code and its tests cite |
| `docs/architecture/acceptance-spec-amendments.md` | the current amendment record that closes the as-built spec mismatches |
| ADR pair | the decision log and a live v0.2 design spec |
| `docs/design/cross-workspace-memory.md`, `kunglao-vs-claude-code-experiment.md` | live design research for unimplemented/future surfaces |
| `docs/design/ws5-five-arms.yaml` | live experiment registry read by `scripts/eval_matrix_runner.py` and three tests |
| `references/re-library/**/_GAP-REPORT*.md` | committed desensitized deliverables of the living distillation pipeline contract, recall-tested and the dedup record for future waves |
| `references/contracts/external-distilled/*` | external-derived knowledge cards, not records of this repo's process |
| `references/governance/mechanisms.md` | current mechanism-lifecycle source of truth, enforced by tests |
| `references/orchestration/anomaly-baseline.md` | living specification of the anomaly detector |
| `devkit/docs/*`, `devkit/experiments/*` | developer policy/KPI docs and a test-pinned experiment module |

## Registry and manifest mechanics

- `references/_INDEX.md` is generated: the contracts hand region loses
  the retired rubric row; `scripts/reference_index_build.py` regenerates
  the file; `scripts/re_pin_references.py` re-pins
  `references/_INDEX.yaml` (the deleted file's pin disappears).
- `tools/_INDEX.yaml` loses the `audit-legacy-proven` entry; the human
  indexes (`tools/_INDEX.md`, `tools/_index-auxiliary.md`,
  `tools/auxiliary/README.md`, `tools/README.md`) and the toolshelf
  card's frontmatter description lose their mentions; the reference
  index is regenerated from the edited card.
- `release-manifest.yaml` loses the tool source; `deploy-manifest.yaml`
  is regenerated last.
- The deterministic lints treat a ledger entry for a vanished file as
  stale: `scripts/hygiene_baseline.yaml` and
  `scripts/formal_code_baseline.yaml` entries for the deleted tests and
  tool are removed.
- `tests/_tiers.py` drops the two deleted modules (the census requires
  every registered module to exist); `tests/test_tools_structure_340.py`
  drops the deleted tool from the migration and legacy-name tables.

## Dead-seed decision

`hooks/heartbeat_touch.py` is retained. The event loop replaced
time-based liveness with process liveness, but it has no timers and no
tool-use event stream: there is no event-loop form that refreshes the
statusline data plane on tool use. The statusline renderer's contract
names this hook as the sole per-tool-use writer of
`runs/.kunglao-statusline.json`; two stored-history consumers
(entropy trend, verification-debt prior) read that snapshot. Deleting
the hook now would be a capability deletion without a successor, which
the demolition doctrine forbids. The retention is recorded in the gc
config's seed comment and in the batch handoff. The four seed entries
whose files were deleted are removed; the config-truthfulness invariant
(every seed exists) is pinned by a test.

## Guard tests

- A removal guard lists every deleted path, asserts absence, asserts no
  live-surface reference and no registry/manifest/index pin names them,
  and asserts the retained hook stays registered while absent from the
  seed table.
- A gc config-truthfulness test asserts every shipped `dead_seeds` entry
  resolves to a file.
