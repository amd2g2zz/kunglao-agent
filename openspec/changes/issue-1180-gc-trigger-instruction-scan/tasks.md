# issue-1180-gc-trigger-instruction-scan — tasks

## 1. Spec and evidence

- [x] 1.1 Record the current gc leg outputs and the phantom instruction
  references on the base tree.
- [x] 1.2 Author the change spec, design and task list.

## 2. RED

- [x] 2.1 Write `tests/test_instruction_refs_1180.py`: a nonexistent
  script in a SKILL.md, a deprecated module, a retired skill name, a
  tombstoned line, a clean tree, and the real-repo clean check fail or
  pass as specified.
- [x] 2.2 Write `tests/test_gc_ratchet_1180.py`: an injected count
  increase fails, a decrease passes, a missing baseline fails closed,
  check does not rewrite the baseline, the worktree leg is
  environment-bound, and the CI workflow runs the ratchet.
- [x] 2.3 Run both suites against the missing modules (collection
  error = RED).

## 3. GREEN — instruction scan

- [x] 3.1 Add `devkit/instruction_refs.py` with the three rules, the
  tombstone-wording exemption, and the CLI.
- [x] 3.2 Add sub-check (d) to `devkit/governance_binding.py` and the
  Gate 8 description to `devkit/quality_gates.py`.
- [x] 3.3 Repair the surviving phantom references
  (`skills/resume/SKILL.md`, `references/orchestration/tool-inventory.md`).
- [x] 3.4 Run the instruction suites green and confirm the real-repo
  scan is clean.

## 4. GREEN — gc ratchet

- [x] 4.1 Add `devkit/gc/ratchet.py` with the per-leg count extraction,
  baseline schema, shrink-only comparison, and `--write`.
- [x] 4.2 Wire `ratchet.py check` into the release-check integration
  step.
- [x] 4.3 Record `devkit/gc/baseline.json` with `--write`.
- [x] 4.4 Run the ratchet suite green and the check on the current
  tree.

## 5. Verification

- [x] 5.1 Run the affected suites (governance binding, retirement,
  skill routing/pins, gc harness, doc sync, quality gates).
- [x] 5.2 Run `devkit/quality_gates.py 1 3 4 8 9 11 --quiet`.
- [x] 5.3 Run the wiring gate, comment/silent lints, ruff, openspec
  validate, deploy manifest `--write` then `--verify`.
- [x] 5.4 `git diff --cached --check` clean; stage everything; stop
  before commit/mint.
