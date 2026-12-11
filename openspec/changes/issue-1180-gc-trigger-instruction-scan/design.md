# issue-1180-gc-trigger-instruction-scan — design

## Context

Two dead-end faces share one root cause: a machine record exists but no
consumer binds it.

1. `devkit/gc/` owns seven sweep legs. Each leg's `scan` is report-only
   and writes nothing — by design. But no CI job, gate, or schedule
   invokes a leg, so the reports are produced only when an operator
   remembers to type the command. Candidate counts therefore never
   constrain a change.
2. `scripts/retirement_gate.py` binds retired code to its live callers
   under `hooks/`, `scripts/` and `experiments/`. The instruction
   surfaces are outside its scope, so deleting a script leaves the
   skills, agents and references that teach it untouched. The same
   staleness class the gate exists to catch is invisible one layer up.

## Goals / Non-Goals

- Goals: run the gc sweep from an existing CI gate; make each leg's
  candidate count shrink-only; make instruction references that no
  longer resolve fail the Governance Binding gate; repair the current
  phantom references.
- Non-Goals: adding a new workflow; giving any gc leg an autonomous
  delete path; ratcheting environment-bound worktree/issue-state
  counts; making instruction prose reviewable by a model.

## Decisions

### D1 — the ratchet lives beside the legs, not inside one

`devkit/gc/ratchet.py` owns the per-leg count extraction, the baseline
file, and the comparison. Each leg keeps its `scan` semantics and
report-only posture. This is the structure-ratchet shape: the audit
stays observational; only the recorded number is gate-bearing.

### D2 — the count surface is canonical, not the operator's machine

- `code`, `doc`, `spec` and `test` are repository-content legs: their
  counts depend on the committed tree and its history.
- `spec_gc` is invoked with an empty issue-state map, so the ratchet
  counts its local rules only. The standalone leg still performs the
  `gh`-backed lifecycle check; a network-dependent count would drift
  between local and CI and could not be ratcheted.
- `worktree_gc` measures the live worktree farm, not the commit. Its
  count is recorded and displayed, but it is gate-bearing only in a
  single-worktree checkout (the CI shape); in a multi-worktree
  developer checkout it is reported as environment-bound.

### D3 — CI wiring rides the existing release-check integration gate

The release-check `integration` job already checks out full history
(needed by Gate 4 and by `doc_gc`'s deleted-file history), syncs the
locked environment, and runs `devkit/quality_gates.py 1 3 4 8 9`. One
step runs `devkit/gc/ratchet.py check` there. No new workflow and no
new job: the existing release gate gains one visible count table.

### D4 — the instruction scan is a sibling, wired as Gate 8 sub-check (d)

`devkit/instruction_refs.py` is a standalone scanner; `governance_binding`
gains sub-check (d) that loads it and turns findings into violations.
Gate 8 is already in the release-check quality-gate step and in the
resident pre-commit set, so both surfaces run the scan without a new
gate number. The scanner takes the repository root, which keeps the
fixture tests cheap.

### D5 — a line may state an absence on purpose

A dangling path is not always rot: a contract may say a script "never
shipped", and a removal note may say a module was "removed in" a
change. The scanner exempts a line that carries explicit tombstone
wording. The exemption is line-local and cannot hide a live teaching
sentence elsewhere in the file.

### D6 — skill tombstones are an optional committed registry

The skill store's tombstone rows live in a workspace
(`runs/skill-tombstones.jsonl`), not in the shipped repository. The
scanner reads `devkit/skill-tombstones.jsonl` when that file exists and
accepts an explicit list in tests and the CLI. Absence is not a pass
claim: the scan still runs rules (a) and (b).

## Risks / Trade-offs

- `doc_gc` counts over full history; a shallow checkout would record a
  different number. The check therefore runs in the integration job,
  whose checkout is already `fetch-depth: 0`.
- The instruction scan is markdown-only and mechanical: it catches
  unresolvable pointers, not a stale sentence that still points at a
  live but wrong script. Pointer resolution is the contract that can be
  machine-bound.
- A large first baseline (the current candidate backlog) is expected;
  the ratchet freezes it and only shrink is accepted.
