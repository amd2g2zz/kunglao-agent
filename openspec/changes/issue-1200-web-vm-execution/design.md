# issue-1200-web-vm-execution — design

## Route shape

The captured-VM route is a five-step loop, each step producing a durable
artifact:

1. **Capture** — pre-navigation instrumentation at the code-evaluation
   boundary (`inject_hook_preset` / `evaluateOnNewDocument`) or CDP
   `Debugger.scriptParsed` -> `Debugger.getScriptSource` for script
   resources. The capture records the channel, the trigger action, and the
   exact session inputs (timestamp, seed cookie, fingerprint fields).
2. **Persist** — `evidence/runtime-scripts/<session>-stage.js` plus a
   sidecar input JSON, both sha256-anchored and declared in the DONE-line
   `artifacts:` block (the unpack_out rule).
3. **Execute** — `templates/web/vm_runner.js.tmpl` in a pinned local Node
   harness. The stage runs in a `node:vm` context with explicit stubs; no
   network, host filesystem, or child process. The runner emits one JSON
   line on stdout.
4. **Replay** — the carrying request is replayed with the generated value
   and graded by a behavioral oracle (status flip or paired fresh-input
   accept). When the question is `reproduction: true`, the controlled
   pair artifact remains `evidence/replay-*.json` under the
   `replay_equivalence` schema.
5. **Self-check** — instrumentation is removed after capture
   (`remove_hooks` / `reset_browser_state`), and a stub mismatch against a
   live-session value on identical inputs is treated as a hypothesis, not
   a failed route.

The template is `consume: adapt` (the stub set and the export name vary per
target). The test copies it to a `.js` file and runs the real Node binary;
node is the only environment dependency, and its absence is a recorded
skip, not a silent pass.

## Acceptance currency

The rule lives in `references/contracts/machine-check-contract.md`
(Reproduction currency), next to the executable-oracle contract that the
verifier and write-gate faces already consume. It states:

- accepted deliverable = runnable generator + behavioral replay result;
- static reconstruction = optional depth, never the required route;
- question phrasing = paired input->value sample or behavioral oracle,
  never "byte-exact vs rotating online values";
- the `reproduction: true` controlled-comparison record is still
  `scripts/replay_equivalence.py`; the behavioral replay is the grade.

The web playbook points at that section rather than restating a second
copy.

## vm_detonation collision -> user choice

`scripts/vm_detonation_choice.py` owns the choice:

- **Pending** — on a workspace whose `constraints.vm_detonation` is
  `forbidden`, the script emits the shared `decision_pending`
  PendingDecisionList (`kind="choice"`, options allow-for-task /
  keep-forbidden / static-reconstruction), writes
  `runs/vm-detonation-choice.json` (status `pending`), appends an audit
  row to `runs/vm-detonation-choice-ledger.jsonl`, and exits 8. The
  task_spec is not touched.
- **Resolve** — `--resolve <answers.json>` validates the answer, persists
  the `resolved` state and an audit row, and only for `allow-for-task`
  rewrites `constraints.vm_detonation` to `allowed` through the
  `ws_yaml.py` single-writer setter. keep-forbidden and
  static-reconstruction leave the task_spec byte-identical.
- **Refusals** — invalid answer / unknown decision id / no forbidden
  constraint to resolve exit 2 with zero writes; a missing task_spec exits
  3.
- **Routing** — the tool gate's refusal message and the
  `REJECT_FIXES['tools']` guidance both name this script and `--resolve`,
  and explicitly forbid self-editing the task_spec. The old
  "set the yaml first" remediation is gone.

Persistence is local to the workspace and append-only for the audit trail;
the pending document is the machine channel, the native question
capability is the user channel (the shared decision_pending contract: no
script stdin).

## Verification posture

- Unit tests pin the pending emission, both resolve outcomes (allow vs
  keep/static), invalid-answer refusal, the no-self-edit invariant, and
  the routing text.
- The web fixture pins capture -> run -> replay end-to-end against a
  loopback-only mock server whose expected cookie is an independent Python
  implementation (not a re-run of the node runner).
