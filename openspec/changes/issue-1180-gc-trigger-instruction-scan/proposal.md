# issue-1180-gc-trigger-instruction-scan — gc fires from CI, retirements bind instructions

## Why

The garbage-collection legs live in `devkit/gc/` but nothing invokes them:
`code_gc.py` states "report-only: scan writes nothing" and no CI job,
gate, or schedule calls any leg; `devkit/quality_gates.py` reads only
`devkit/gc/config.yaml` budget numbers. A sweep runs only when a human
types the command, so candidate counts never become a gate.

The retirement face has the sibling hole. `scripts/retirement_gate.py`
checks retired-regex copies and DEPRECATED-module importers under
`hooks/`, `scripts/` and `experiments/`. It never reads the instruction
surfaces (`skills/`, `agents/`, `references/`), so when a script is
deleted the docs that teach it survive. The current tree still teaches
`scripts/external_kicker.py` (retired into the event loop) and
`scripts/priority.py` (removed), and no machine check can see it.

## What Changes

- Add `devkit/gc/ratchet.py`: run every gc leg, record each leg's
  candidate count in `devkit/gc/baseline.json`, and fail when a count
  rises. `--write` is the only re-baseline path; the legs stay
  report-only. Wire `ratchet.py check` into the release-check
  integration gate so the sweep fires on every PR/release and the
  counts are visible in the log.
- Add `devkit/instruction_refs.py`: scan `skills/`, `agents/` and
  `references/` for (a) backticked `scripts/`/`hooks/` `.py` paths that
  do not resolve, (b) references to modules whose source declares
  `DEPRECATED = True`, and (c) names in a skill-tombstone registry when
  one exists. A line carrying explicit tombstone wording ("never
  shipped", "removed in", "retired") states the absence on purpose and
  is not a defect.
- Wire the scan into the existing Governance Binding gate as sub-check
  (d), so the release-check quality-gate step runs it with no new
  workflow.
- Repair the surviving phantom instruction references in the same
  change.

## Capabilities

### New Capabilities

- `gc-trigger-ratchet`: the gc legs run from an existing CI gate and
  each leg's candidate count is shrink-only against a committed
  baseline.
- `instruction-retirement-scan`: instruction surfaces may not teach
  nonexistent scripts, deprecated modules, or retired skill names.

### Modified Capabilities

- None. `retirement_gate.py` keeps its baseline semantics; the new scan
  is a sibling wired into the same gate battery.

## Impact

- Files: `devkit/gc/ratchet.py` (new), `devkit/gc/baseline.json` (new),
  `devkit/instruction_refs.py` (new), `devkit/governance_binding.py`,
  `devkit/quality_gates.py` (Gate 8 docstring),
  `.github/workflows/release-check.yml`, `skills/resume/SKILL.md`,
  `references/orchestration/tool-inventory.md`, `devkit/README.md`,
  `devkit/docs/quality_gates.md`, `tests/test_gc_ratchet_1180.py`
  (new), `tests/test_instruction_refs_1180.py` (new).
- Behaviour-change class: a new CI failure face (gc count increase or a
  dangling instruction pointer). The gc legs themselves stay
  report-only; no deletion path is added.
