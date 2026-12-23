# closure-bench — design

## The instrument

One temp workspace, driven top-to-bottom through the production faces:

```
kunglao-init (real CLI, --skip-toolchain --no-hooks --no-mcp)
   -> pq_claims.seed_from_task_spec        (intake/feeder)
   -> fixture oracle client + minted case  (captured task material)
   -> decide_face.decide_once              (DTS: claim + family + plan)
   -> worker_budget.pre_check + dispatch_gate.main   (v2 envelope battery)
   -> scripted executor                    (the ONE substituted seam)
   -> round_closure.main_with_payload      (SubagentStop: step settle)
   -> claims_store.apply + settle_round_credit.run  (terminal settle/bank)
   -> event_loop.iter_pending + ThompsonPolicy      (policy observation)
   -> dispatch_selection.select_claims     (selection + credit replay)
   -> oracle_case_admission / oracle_cadence / oracle_runner
   -> terminal delivery seams + completion_gate + reward ledger
```

### The single substituted seam (enumerated)

`ClosureBench._scripted_executor` stands in for the subagent spawn. It
performs the sanctioned writes a real worker performs:

- the dispatch transaction (`claims_store.begin_dispatch` /
  `commit_dispatch`) happens inside the REAL `worker_budget` PreToolUse
  approval point the harness invokes with a v2 envelope;
- the PostToolUse face (`worker_budget_sinks.post_check`) and the
  SubagentStop face (`round_closure`) run exactly as the host fires them;
- the worker-side writes: `runs/worker-status-<worker>.md`, the runnable
  `evidence/generator.py`, the fact files with two-layer frontmatter
  (PROVEN/high or NEGATIVE/high for the deterministic checker),
  `runs/verification-<claim>.md` and the red-team record;
- the verifier subagent stand-in is the deterministic fixture checker:
  its dispatch goes through the REAL verifier-remediation dispatch path
  so the skill's maker-checker reality check (D3) is satisfied; no LLM
  judgment enters the bench.

Nothing else is faked. The oracle client is fixture task material (the
"captured artifact"), loaded and executed by the real oracle_runner.

### The fixture task (`keygen-challenge`)

`tests/fixtures/closure_bench/` ships:

- `task_spec.yaml` — two primary questions, the three anchors, lane
  algorithm, reproduction verification;
- `checker.py` — a deterministic mutated 32-bit key transform (XOR /
  rotate / multiply / fold); `check(str, str) -> bool`;
- `generator_good.py` / `generator_bad.py` — the runnable artifact the
  scripted worker writes on success / failure rounds;
- `oracle_client.py` — the implementation-under-test: it executes the
  workspace generator against the checker over the challenge vectors and
  returns `all_valid` plus the declared-anchor `verdict` (strict
  `LIVENESS_CONTRACT = 2`).

The round schedule forces success/failure and the DTS draws force method
families across rounds, so credit variance builds across arms.

### Determinism

Fixed `BENCH_SEED`; no wall-clock-dependent branch in the assertions; the
q_cells seed source is f(world state, round) with no wall clock. The A13
replay copies the post-bootstrap snapshot twice and re-runs the
deterministic decision core (DTS claim + family + selection receipt),
then compares a canonical digest with decision ids/timestamps normalized
out. The dispatch/settlement faces are exercised by the main run and are
deterministic by construction (no wall-clock branch in their assertion
inputs).

### The report

`closure-bench/1` JSON:

```
{"schema": "closure-bench/1", "seed": ..., "rounds": [...],
 "assertions": [{"id": "A1", "owner": "P0 #1198", "status": "PASS|FAIL",
                 "reason": "...", "evidence": {...}}, ...],
 "summary": {"pass": N, "fail": M, "total": 14}}
```

plus a human summary (stdout and a `.txt` sibling). The whole document is
normalized (workspace paths, 12-hex ids, decision ids, ISO timestamps)
and wall-clock artifacts (the timer wake contract with its cron minute,
timings) are kept out of it, so both the JSON and the `.txt` are
byte-identical across replays of the same seed. The report is written
in a `finally` block, so a fatal setup error still yields a report with
the honest reason per assertion. Assertion outcomes are computed from
production artifacts, never from the expectation in issue #1202.

### Assertion notes

- **A9** places the credit on a STILL-DISPATCHABLE claim: the scripted
  dispatch leaves the claim IN_PROGRESS and the production
  match-and-bank face (`q_cells.observe_settlement` against its pending
  dispatch row) banks a success observation into the claim's own cell.
  The control is a second, untried dispatchable claim. The same-seed
  replay searches a bounded seed range for a genuine flip and re-runs
  the stripped control to prove the control itself is stable. This makes
  the assertion capable of turning green once the learning key/credit
  wiring is correct instead of reading two empty cells forever.
- **A11** requires the completion judge to run green on the delivered
  workspace with the fixture task text aligned to the goal anchors
  (intent check passes), and records judge visibility as sub-evidence;
  direct consumption of `evidence/verdict.json` by the judge is the
  delivery card's seam. The blocking sub-checks remain the production
  `score_workspace` caller, the v11 verdict file, and the
  `oracle_verdict=pass` rollout signal.

### CI mechanics

- `tests/_tiers.py` gains `BENCH_MODULES`; the root conftest marks the
  module `bench` and adds a skip unless `KUNGLAO_CLOSURE_BENCH=1`. The
  module stays tier-classified (integration default) so the tier census
  still sees it; the default fast/integration/docs legs are unchanged and
  green.
- `.github/workflows/release-check.yml` gains a `closure-bench` job with
  `continue-on-error: true`. It runs the module with the opt-in env,
  writes the report to `$GITHUB_WORKSPACE/closure-bench-report.json`
  (`KUNGLAO_CLOSURE_BENCH_REPORT`) and uploads the JSON, the human
  summary and the junit as an artifact on every outcome.
- Flip-to-required checklist (also in `tasks.md`): once the report shows
  A1-A14 PASS, remove `continue-on-error: true`, make the job's steps
  blocking, and add the job to branch protection's required checks.

### Expected current state (the truth is the report)

The bench is red by design until the owning cards land. Issue #1202
expects A1/A3/A4/A5/A6/A8/A9/A10/A11/A12 RED and A2/A7/A13 GREEN; A14
drives the reward algebra with a fixture oracle-status because the
end-to-end oracle arrival is A10/A11. The report is the truth: the
delivered run reports the actual RED/GREEN set and the handoff records
every divergence from the expected split (the valid v2 envelope used by
the fixture is not locked out by the current battery).
