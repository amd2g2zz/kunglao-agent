<!--
GENERATED FILE — do not edit.
Source: scripts/runtime_switches.py (the runtime-switch registry, the single source of
truth). Regenerate with:
  uv run python devkit/env_doc.py --write
A registry change without a doc regen is a red test
(tests/test_env_governance_1274.py, the doc <-> registry CI pin).
-->
# Environment variable reference

Every declared runtime switch with its semantics, default, owning face
and safety direction. Effective values may be steered per run; the
`kunglao-status` panel and the loop startup line print the switches a
run actually steers (the active-overrides face). Raw reads outside the
registry are allowlisted below; anything else fails closed.

Declared switches: 87 (6 host environment facts, 10 raw-read allowlist names).

## supply — knowledge/context supply faces

silence defaults ON: a missing supply face silently starves every rollout

| Name | Type | Default | Declared | Owner | Semantics |
|---|---|---|---|---|---|
| `KUNGLAO_RECALL` | bool | `True` | arm | `hooks/recall_inject.py` | recall-history dispatch injection; ON by default, exact 0 ablates |

## protection — guards and bounds

silence defaults ON: a missing guard is the failure it exists to prevent

| Name | Type | Default | Declared | Owner | Semantics |
|---|---|---|---|---|---|
| `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` | str | `` | operator | `hooks/env_check_gate.py` | agent-teams flag; any truthy value rejects the dispatch |
| `KUNGLAO_VERIFY_STALE_MINUTES` | float | `60.0` | operator | `scripts/convergence_check.py` | stale-verification threshold, minutes (the tick unit re-expressed in wall-clock units — rc7 s0c) |
| `KUNGLAO_COST_BREAKER` | bool | `True` | operator | `hooks/worker_budget_sinks.py` | control-plane cost breaker: refuse a dispatch while machine input exceeds the analysis spend x k. Protection default ON; exact 0 is the recorded escape (an operator decision, not a code change) |
| `KUNGLAO_COST_BREAKER_K` | float | `2.0` | operator | `hooks/cost_input_capture.py` | the breaker constant k (machine <= analysis x k); the recorded default 2.0 leaves ~2x headroom over the corrected live sample (ratio 0.95) and is never silently overridden by a code path |
| `KUNGLAO_T1_MIN_WRITES` | int | `6` | operator | `scripts/verification_ladder.py` | minimum verified writes before a tier-1 round credit |
| `KUNGLAO_T1_MIN_INTERVAL_MIN` | float | `30.0` | operator | `scripts/verification_ladder.py` | debounce floor between tier-1 probe batches, minutes |
| `KUNGLAO_T2_STALL_MIN` | float | `60.0` | operator | `scripts/verification_ladder.py` | tier-2 stall threshold, minutes |
| `KUNGLAO_PREMISE_EXPIRY_MIN` | float | `60.0` | operator | `scripts/premise_gate.py` | premise expiry sweep horizon, minutes (the tick unit re-expressed in wall-clock units — rc7 s0d) |
| `KUNGLAO_NOOP_BREAKER_N` | int | `6` | operator | `scripts/mechanism_scheduler.py` | consecutive noop ticks before the heartbeat breaker trips |
| `KUNGLAO_CRASHED_STOP_N` | int | `3` | operator | `scripts/e2e/checkpoints.py` | consecutive crashed acts before the loop stops |
| `KUNGLAO_LIVENESS_WS` | str | `` | operator | `devkit/quality_gates.py` | liveness workspace; unset -> the documented loud local SKIP, set-but-invalid -> the gate failure path |
| `KUNGLAO_RELATIVE_ADVANTAGE` | bool | `True` | operator | `scripts/rlvr/dispatch_selection.py` | claim_cell_mass prices the claim's rows as deviations from the claim's own mean (>= 3 rows) - credit as a relative advantage (#1241) |
| `KUNGLAO_CREDIT_AUTHORITY_K` | int | `25` | operator | `scripts/rlvr/q_cells.py` | settled rounds below which the LLM prior dominates the family draw (#1241) |
| `KUNGLAO_CREDIT_AUTHORITY_M` | int | `10` | operator | `scripts/rlvr/q_cells.py` | rounds span over which credit authority ramps from the prior to the theta (#1241) |

## learning — learning-state and ablation faces

silence defaults OFF: an arm that forgets to declare a learning switch would silently learn (or silently ablate) and contaminate every comparison read

| Name | Type | Default | Declared | Owner | Semantics |
|---|---|---|---|---|---|
| `KUNGLAO_PREDICT_BEFORE_TRY` | bool | `False` | arm | `scripts/intake_promise.py` | feature-conditioned prior activation; OFF unless an arm declares it |
| `KUNGLAO_META_RETRIEVE_MAX` | int | `3` | operator | `scripts/rlvr/meta_policy.py` | retrieved case budget |
| `KUNGLAO_META_MIN_UTILITY` | float | `0.0` | operator | `scripts/rlvr/meta_policy.py` | minimum utility for a retrieved case |
| `KUNGLAO_PLAYBOOK` | bool | `False` | operator | `scripts/eval_loop_runner.py` | eval-only; reader: eval_loop_runner's family-playbook session block (the warm-vs-cold A/B read and write legs); exact 1 enables |
| `KUNGLAO_SCHEDULER` | str | `` | operator | `scripts/rlvr/strategy_store.py` | flat-scheduler switch; exact uniform flattens the learned prior at the production sampling entry (rlvr strategy_store method_sample/reconcile_declaration) and at the e2e envelope sampler (checkpoints.py scheduler face) |

## ops — timeouts, paths, host configuration

no polarity rule; the default is documented per switch

| Name | Type | Default | Declared | Owner | Semantics |
|---|---|---|---|---|---|
| `KUNGLAO_WG_DEBUG` | bool | `False` | operator | `hooks/write_guard.py` | write-guard debug lines; exact 1 enables |
| `KUNGLAO_DEV_GATE2` | bool | `False` | operator | `devkit/githooks/pre-commit` | opt-in full-pytest Gate 2 at commit time; exact 1 enables (the default skips the slow full battery, gates 1,3-11 always run) |
| `KUNGLAO_DASHBOARD` | bool | `False` | operator | `scripts/rlvr/dashboard.py` | opt-in extended dashboard; the tick face re-renders runs/dashboard.html per tick while exact 1 (default off: the CLI refuses to collect and nothing is written) |
| `KUNGLAO_WARN_BREAKER_ACTION` | str | `` | operator | `hooks/gate_policy.py` | ownership action when a warn family trips the bound |
| `KUNGLAO_VM_HOST` | str | `` | operator | `scripts/env_check.py` | VM/dynamic-channel host |
| `KUNGLAO_VM_SHELL_PORT` | str | `9876` | operator | `scripts/toolchain.py` | VM shell port (validated by the call-site defensive parser) |
| `KUNGLAO_FRIDA_PORT` | str | `1337` | operator | `scripts/toolchain.py` | frida server port (validated by the call-site defensive parser) |
| `KUNGLAO_MECH_BUDGET_S` | float | `90.0` | operator | `scripts/mechanism_scheduler.py` | mechanism scheduler budget seconds |
| `KUNGLAO_DISPATCH_SLOTS` | int | `1` | operator | `scripts/event_loop.py` | explicit dispatch-slot parameter (1..5) gating the dispatch arm |
| `KUNGLAO_MECH_PASS_ON_BEAT` | bool | `True` | operator | `scripts/event_loop.py` | A16: run the registry mechanism pass (run_due) on worker/settle beats — default ON (the registered mechanisms are production behavior); set an exact 0 only where the subprocess wall-clock cost is prohibitive (CI/eval harnesses may opt out explicitly) |
| `KUNGLAO_WORKER_REAP_TOLERANCE_MIN` | int | `150` | operator | `scripts/event_loop.py` | A14 worker-status silence tolerance (minutes) before the reap-window probe flags a worker |
| `KUNGLAO_SDK_PLUGIN_DIR` | str | `` | operator | `scripts/eval_sdk_session.py` | SDK session plugin root |
| `KUNGLAO_SDK_BUDGET_USD` | str | `` | operator | `scripts/eval_sdk_session.py` | SDK session budget |
| `KUNGLAO_SDK_MAX_TURNS` | str | `` | operator | `scripts/eval_sdk_session.py` | SDK session max turns |
| `KUNGLAO_SOLO_CAP_S` | float | `0.0` | operator | `scripts/eval_sdk_session.py` | solo-act wall cap |
| `KUNGLAO_POSTERIOR_STORE` | str | `` | operator | `scripts/rlvr/strategy_store.py` | posterior-store root override (honored only inside the workspace) |
| `KUNGLAO_EVAL_SEED_STORE` | str | `` | operator | `scripts/eval_loop_runner.py` | eval arm seed: dir copied INTO the workspace store at init |
| `KUNGLAO_EVAL_ROUND_SEED` | int | `0` | operator | `scripts/rlvr/q_cells.py` | eval matrix round seed anchor; the frozen (unit, round) pairing anchor mixed into the q-cells seed hash when positive (absent = byte-identical) |
| `KUNGLAO_EVAL_STORE_EXPORT` | str | `` | operator | `scripts/eval_loop_runner.py` | eval arm export: dir the workspace store is copied to at run end |
| `KUNGLAO_EVAL_ROOT` | str | `` | operator | `scripts/eval_dataset.py` | operator-local eval corpus root |
| `KUNGLAO_PLAYBOOK_ROOT` | str | `` | operator | `scripts/rlvr/family_playbook.py` | family playbook root override |
| `KUNGLAO_MODEL` | str | `` | operator | `scripts/rlvr/meta_arms.py` | model identity for the env fingerprint |
| `ANTHROPIC_MODEL` | str | `` | operator | `scripts/rlvr/meta_arms.py` | model identity fallback for the env fingerprint |
| `KUNGLAO_E2E_ACT_TIMEOUT_S` | int | `1800` | operator | `scripts/e2e/llm_faces.py` | one act-timeout default shared by the face and the fingerprint |
| `KUNGLAO_CHANNEL` | str | `local` | operator | `scripts/kunglao_log.py` | execution channel identity |
| `KUNGLAO_TOOL_DIRS` | str | `` | operator | `scripts/toolchain_negotiation.py` | os.pathsep-separated tool enumeration roots |
| `GHIDRA_HOME` | str | `` | operator | `scripts/pkg_detect.py` | Ghidra installation root |
| `IDA_HOME` | str | `` | operator | `scripts/env_check.py` | local IDA root (bundle-aware: a .app root, its Contents/MacOS dir, or a bin dir) |
| `TF_TOOLBOX` | str | `` | operator | `scripts/eval_toolflex.py` | toolflex toolbox directory override |
| `KUNGLAO_INIT_REPORT_KEEP` | int | `5` | operator | `scripts/kunglao-init.py` | init-report retention count |
| `KUNGLAO_UPGRADE_NO_UV_SYNC` | bool | `False` | operator | `scripts/kunglao_upgrade.py` | upgrade venv-sync opt-out; exact 1 skips |
| `KUNGLAO_BENCH_VM_SNAPSHOT` | str | `` | operator | `scripts/bench_intake.py` | bench safety-check VM snapshot |
| `KUNGLAO_FRIDA_ALIAS` | str | `` | operator | `scripts/deploy_shim.py` | on-device frida binary alias |
| `KUNGLAO_RHO_BACKEND` | str | `` | operator | `scripts/rho_verifier.py` | verifier backend selection |
| `KUNGLAO_RHO_ENDPOINT` | str | `` | operator | `scripts/rho_verifier.py` | LLM verifier endpoint |
| `KUNGLAO_LOOP_SESSION_CMD` | str | `` | operator | `scripts/eval_loop_runner.py` | session command override |
| `KUNGLAO_SANDBOX_PROFILE` | str | `` | operator | `scripts/eval_loop_runner.py` | sandbox seatbelt profile path |
| `KUNGLAO_HARNESS_ROOT` | str | `` | operator | `scripts/eval_loop_runner.py` | harness-drift fingerprint root |
| `KUNGLAO_GRADING_ROOT` | str | `` | operator | `scripts/eval_loop_runner.py` | grading oracle root (never shown) |
| `KUNGLAO_WAIT_POLL_S` | float | `20.0` | operator | `scripts/kunglao_wait.py` | wait-loop poll interval seconds |
| `KUNGLAO_WAIT_MAX_ROUNDS` | int | `90` | operator | `scripts/kunglao_wait.py` | wait-loop round cap |
| `KUNGLAO_PROBE_TIMEOUT_FLOOR` | int | `0` | operator | `scripts/toolchain.py` | local test-harness probe timeout floor |
| `KUNGLAO_VMRUN_PATH` | str | `` | operator | `scripts/toolchain.py` | vmrun binary override |
| `KUNGLAO_VBOXMANAGE_PATH` | str | `` | operator | `scripts/toolchain.py` | VBoxManage binary override |
| `VT_API_KEY` | str | `` | operator | `scripts/init_recon_gate.py` | VirusTotal API key for the external-prior recon deep face |
| `KUNGLAO_VT_KEY` | str | `` | operator | `scripts/init_recon_gate.py` | alias: VirusTotal API key |
| `VIRUSTOTAL_API_KEY` | str | `` | operator | `scripts/init_recon_gate.py` | alias: VirusTotal API key |
| `ANYSEARCH_API_KEY` | str | `` | operator | `scripts/init_recon_gate.py` | AnySearch API key for the external-prior recon deep face |
| `KUNGLAO_CTI_KEYS` | str | `` | operator | `scripts/init_recon_gate.py` | comma-joined CTI key bundle |
| `MISP_API_KEY` | str | `` | operator | `scripts/init_recon_gate.py` | MISP API key for the external-prior recon deep face |
| `OTX_API_KEY` | str | `` | operator | `scripts/init_recon_gate.py` | OTX API key for the external-prior recon deep face |
| `KUNGLAO_AGENT_DO` | bool | `False` | operator | `scripts/toolchain.py` | agent-owned repair tier authorization; exact 1 enables |
| `KUNGLAO_CLAUDE_JSON` | str | `` | operator | `scripts/toolchain.py` | claude.json override path |
| `KUNGLAO_IDA_APP_DIRS` | str | `` | operator | `scripts/toolchain.py` | IDA application roots |
| `KUNGLAO_DOCKER_CONTAINER` | str | `` | operator | `scripts/toolchain.py` | docker-over-ssh container name |
| `KUNGLAO_E2E_MAX_PARALLEL` | int | `3` | operator | `scripts/e2e/checkpoints.py` | e2e wave bound, floor 1 |
| `KUNGLAO_LUBY_BASE_S` | int | `1800` | operator | `scripts/e2e/checkpoints.py` | Luby restart ladder base seconds |
| `KUNGLAO_EXPANSION` | bool | `True` | operator | `scripts/e2e/checkpoints.py` | eval-only; reader: e2e checkpoints' loop-expansion move; exact 0 disables (pr-operational default) |
| `KUNGLAO_OUT` | str | `/out` | operator | `scripts/acceptance_check.py` | acceptance-check output root |
| `KUNGLAO_TIMEOUT` | int | `1800` | operator | `scripts/acceptance_check.py` | acceptance-check timeout seconds |
| `KUNGLAO_MUTATION_BUDGET` | int | `50` | operator | `scripts/acceptance_check.py` | acceptance-check mutation budget |

## Host environment facts

Declared so the raw-read scanner can prove the name is declared; the code MIRRORS the host environment through them — they are not operator steering dials and the overrides observer never lists them.

| Name | Type | Owner | Semantics |
|---|---|---|---|
| `TEMP` | str | `scripts/loop_state.py` | host temp root for task-output scans |
| `PATH` | str | `scripts/eval_tf_shadow.py` | host PATH for sandbox-environment construction |
| `VIRTUAL_ENV` | str | `scripts/mcp_repair.py` | active virtualenv root (pollution probe) |
| `APPDATA` | str | `scripts/toolchain.py` | VMware inventory root on Windows |
| `GITHUB_SHA` | str | `scripts/release_receipt.py` | CI tarball-runner revision fallback |
| `CLAUDE_SESSION_ID` | str | `scripts/verifier_identity.py` | authoring-session identity |

## Raw-read allowlist

Environment snapshots deliberately not routed through the registry; each call site owns its fallback semantics.

| Name | Call sites | Reason |
|---|---|---|
| `ANYSEARCH_API_KEY` | `scripts/init_recon_gate.py` | AnySearch API key for the external-prior recon deep face |
| `GITHUB_SHA` | `scripts/release_receipt.py` | CI tarball-runner revision fallback |
| `KUNGLAO_CTI_KEYS` | `scripts/init_recon_gate.py` | comma-joined CTI key bundle |
| `KUNGLAO_E2E_MAX_PARALLEL` | `scripts/e2e/checkpoints.py` | e2e wave bound, floor 1 |
| `KUNGLAO_PROBE_TIMEOUT_FLOOR` | `scripts/toolchain.py` | local test-harness probe timeout floor |
| `KUNGLAO_VT_KEY` | `scripts/init_recon_gate.py` | alias: VirusTotal API key |
| `MISP_API_KEY` | `scripts/init_recon_gate.py` | MISP API key for the external-prior recon deep face |
| `OTX_API_KEY` | `scripts/init_recon_gate.py` | OTX API key for the external-prior recon deep face |
| `VIRUSTOTAL_API_KEY` | `scripts/init_recon_gate.py` | alias: VirusTotal API key |
| `VT_API_KEY` | `scripts/init_recon_gate.py` | VirusTotal API key for the external-prior recon deep face |

