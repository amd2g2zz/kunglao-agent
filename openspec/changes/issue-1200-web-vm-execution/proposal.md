# issue-1200-web-vm-execution — captured-VM execution route + detonation semantics

## Why

A bench comparison on a risk-control web target produced a decoded
second-stage VM (about 297 KB) in both runs. The comparison agent hooked
the page's code-evaluation boundary, wrote a Node runner, computed the
dynamic cookie from the session inputs, and verified the status flip. The
kunglao chain captured the SAME artifact and never wrote a runner: its
plans deferred reproduction because the playbook had no captured-VM
execution route, and the bench task_spec carried
`constraints.vm_detonation: forbidden` — executing the captured client-side
stage was the exact action the working route needed. The remediation text
told the agent to flip the constraint itself, which under unattended
operation is self-authorization, not a user decision.

## What Changes

- Add a first-class captured-VM execution route to
  `references/methods/web-re-worker.md`: capture (eval/Function proxy or
  `Debugger.scriptParsed` -> `Debugger.getScriptSource`), persist the
  decoded stage under `evidence/runtime-scripts/`, execute it in a pinned
  local Node harness (`templates/web/vm_runner.js.tmpl`) with the session
  inputs, emit the dynamic cookie, replay the carrying request, and grade
  against a behavioral oracle (status flip). Includes anti-hook /
  self-check gotchas (disable instrumentation after capture).
- State the acceptance currency where the machine-check contract lives:
  a runnable generator plus a behavioral replay result is the accepted
  reproduction deliverable; static reconstruction is optional depth; q2
  questions are phrased against a paired input->value sample or the
  behavioral oracle, never "byte-exact vs rotating online values".
- Replace the flip-the-yaml remediation on the `vm_detonation` collision
  with a user-choice route: `scripts/vm_detonation_choice.py` emits a
  `kind="choice"` PendingDecisionList (allow-for-task / keep-forbidden /
  static-reconstruction); the agent collects the answer through the native
  question capability and re-enters with `--resolve`; the resolved choice
  is persisted and audited, and only `allow-for-task` rewrites
  `task_spec.constraints.vm_detonation` (via the sanctioned ws_yaml
  setter). No silent self-edit.
- Ship a web-lane mock fixture (capture -> run -> replay) with an
  independent behavioral oracle and a test that pins the runner template;
  the end-to-end execution skips only when node is genuinely absent.
- Register the new script/template on the standard surfaces
  (scripts/README, ext index, references pin, deploy manifest) and add the
  skill-disclosure routing row pointing at the web playbook.

## Impact

- Affected surfaces: `references/methods/web-re-worker.md`,
  `references/contracts/machine-check-contract.md`,
  `hooks/worker_budget_sinks.py`, `hooks/worker_budget_gates.py`,
  `scripts/decision_pending.py`, `scripts/vm_detonation_choice.py` (new),
  `templates/web/vm_runner.js.tmpl` (new), `skills/kunglao-agent/SKILL.md`,
  `scripts/README.md`, the generated ext index and deploy manifest, and
  the new tests/fixtures.
- No new action-space arms, no top-k change, no cross-task learning, no
  compatibility shims. The skill entry file stays within the 40,960-byte
  cap.
