# issue-1200-web-vm-execution — tasks

## 1. RED

- [x] 1.1 `tests/test_vm_detonation_choice_1200.py`: pending emission for a
  forbidden constraint (kind=choice, three options, exit 8, zero task_spec
  writes), both resolve outcomes, invalid-answer refusal, and the
  no-self-edit invariant.
- [x] 1.2 `tests/test_web_vm_runner_1200.py`: playbook route markers,
  reproduction-currency authority markers, runner-template static pins, and
  mock capture -> run -> replay with the node-absent skip reason.
- [x] 1.3 RED run captured: collection error for the missing
  `vm_detonation_choice` module plus five failing web-route tests.

## 2. GREEN

- [x] 2.1 Add the captured-VM execution route and acceptance pointer to
  `references/methods/web-re-worker.md`.
- [x] 2.2 Add the Reproduction currency rule to
  `references/contracts/machine-check-contract.md`.
- [x] 2.3 Add `scripts/vm_detonation_choice.py` (pending emit, resolve,
  persisted state + append-only audit ledger, `allow-for-task` as the only
  task_spec mutation path via `ws_yaml`).
- [x] 2.4 Route the tool-gate refusal and `REJECT_FIXES['tools']` guidance
  to the choice; remove the flip-the-yaml instruction.
- [x] 2.5 Add `templates/web/vm_runner.js.tmpl` and the web-lane mock
  fixture (`tests/fixtures/web-vm-1200/`).
- [x] 2.6 Add the skill-disclosure routing row within the 40,960-byte cap.

## 3. Registration

- [x] 3.1 Register the script in `scripts/README.md`.
- [x] 3.2 Regenerate the ext index (`tools/ext-scan.py`).
- [x] 3.3 Re-pin `references/_INDEX.yaml` (`scripts/re_pin_references.py`).
- [x] 3.4 Regenerate the deploy manifest LAST (`scripts/deploy_manifest.py
  --write`) and verify it.

## 4. Verification

- [x] 4.1 Targeted tests green (`test_vm_detonation_choice_1200`,
  `test_web_vm_runner_1200`).
- [x] 4.2 Adjacent suites green (worker-budget, doc-sync, skill contracts,
  re-pin/replay gate, ext index).
- [x] 4.3 `openspec validate issue-1200-web-vm-execution --strict` green.
- [x] 4.4 Quality gates `1 3 4 8 9 11 --quiet` ALL-PASS; manifest
  `--verify`; `git diff --cached --check` clean.
