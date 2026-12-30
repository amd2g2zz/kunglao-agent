# Changelog

All notable changes to this project are recorded here. Format follows
[Keep a Changelog 1.1](https://keepachangelog.com/en/1.1.0/), and the
versioning follows PEP 440. The internal iteration markers (v1.9.0–v1.9.38)
used before v0.1 are development-era labels, folded into the v0.1 first
release (see the mapping table at the end).

## [0.1.6-rc6] - 2026-12-23

### Added

- **The external-prior recon face (#1230)**: intent-keyed lightweight web
  research aggregates public RE write-ups into graded priors
  (corroborated / single-source / contested) — family-layer hypotheses
  (falsifier-mandatory), task-graph guidance, skill-nursery candidates;
  S7 model routing (R1 light, R2 never-light, separate-session grading
  independence); decision gate (benchmark/CTF/test-class skips; missing
  CTI keys WARN for next-engagement deployment).
- **The A1 production settle leg (#1219)**: `phi_tree.py` /
  `incremental_reward.py` retired; `reward_signal.settle_claim_reward`
  wired at both settlement writers; settler-gated rubric calibration
  live.
- **The contract-text diet (#1229)**: SKILL.md 41KB->22.1KB, always-on
  rules 7.2KB->4.8KB, worker constitution 32.7KB->21.9KB, redteam
  30.4KB->14.4KB, handbook template 22.1KB->14.9KB — simplify / delete /
  progressive disclosure (six new on-demand reference cards); behavior
  contracts stay in the main files.
- **hypothesis_view retired (#1231)**: unwired module + its 6-test file
  deleted (audit item 1).


### Contract-text diet — orchestrator/worker standing load -51%/-38%

The external-corpus A/B measured the loop arm burning 25-50x bare-CC
tokens; the dominant fixed cost was standing contract text carried every
round/dispatch. This rc6 executes the cut pass both prior audits
(issue 300, rc6 F4b) deferred: SKILL.md 41KB->22.1KB, always-on rules
7.2KB->4.8KB, worker constitution 32.7KB->21.9KB, redteam 30.4KB->14.4KB,
handbook template 22.1KB->14.9KB. Method: simplify / delete / progressive
disclosure (6 new on-demand reference cards); behavior contracts stay in
the main files, re-anchored by the existing suites.

### Changed

### Learning-signal layer (#1219): A1 wired as the single production settle leg

- `phi_tree.py` / `incremental_reward.py` retired (deleted; #861 discipline) (#1219).
- `reward_signal.settle_claim_reward` is the production A1 settlement leg (#1219),
  called from both settlement writers (`settlement_wire.py`
  and the round-credit settlement CLI).
- Settler-gated rubric calibration live (`settlement_scorer (#1219)
  author_rubric_revision`: 3-consecutive-settlements + independent redteam
  corroboration + cooldown + interval bounds).

### External-prior recon face (#1230)

Intent-keyed lightweight web research -> three-grade distillation
(corroborated / single-source / contested) -> prior hypotheses (family
layer, falsifier-mandatory) / task-graph guidance / skill-nursery
candidates. S7 model routing: R1 light, R2 never-light; separate-session
grading independence. Decision gate: benchmark/CTF/test-class targets
skip; missing CTI keys WARN for next-engagement deployment.

### Fixed

### Contract-text diet detail (#1229)

- The diet's detail face (ladder words, single-source parse phrase, (#1219)
  learned-skill authoring, assumption rewrite, resume example) moved to
  `references/orchestration/goal-operationalization.md` (#1229).
- The recon model routing section (#1230) pins the S7 tiers: R1 light /
  R2 never-light, separate-session grading independence (#1230).
- The worker REFERENCE discipline (#1230): prior intel is reference
  material — the echo hedge and `prior_useful` feed the drift breaker.

### Hygiene

- shipfox ticket-to-pr workflow removed (platform decommissioned). (#1230)
- `hypothesis_view` unwired module retired (#1231 audit item 1). (#1230)
- `retirement_gate` skips gitignored paths (eval-corpus local-only ruling). (#1230)

### Event-mechanism completion (#1236, #1235)

- The external wake bus retired (#1237): the last cron-shaped listener
  faces removed; event-wakeup topology is the only monitoring surface.
- Shared posterior for the loop path (#1236): the resident loop loads and
  persists the decide face's `runs/thompson-policy.json` — cross-run
  learning without touching decide's dedup.
- Phantom unstick arms removed (#1236): ACTION_SPACE is
  (run_chain, wait); a stall is the planner's correction face, never a
  policy action (the RL-env ruling).
- Real producers wired (#1236): `monitor.stale` rising edge in the poll
  face; `dispatch.launched` / `dispatch.completed` lifecycle emits; the
  A12 deadline arm applies the default cap instead of an immediately-due
  wake.
- Dead writer faces deleted (#1236): `review_windows.py` and the
  vaporware monitor kinds — the event vocabulary carries only kinds with
  production producers.
- In-process fast path (#1236): same-process emits land on the live
  queue directly with per-row eids and (ts, kind, eid) dedup — double
  delivery absorbed, same-second same-kind rows preserved.
- The stale-workspace gate (#1238) and the learning-liveness pins
  (#1241) closed with the tail card (#1243): E —
  `environment_update_gate` (hard: claim present + decisive verdict;
  citations annotate) wired into the reconcile transaction;
  `verdict.delivered` per landed amendment; C — `correction_route`
  (env_anomaly holds the replan and the open chain self-relays, else
  full replan) behind the `monitor.step-failure` rising edge; F — the
  dead (state, arm) posterior row store retired (695 net lines).

### The broad-catch campaign (#1242)

- Every `except Exception` narrowed (#1242): in scripts/, hooks/ and
  devkit/ to the concrete types the try body raises, or allowlisted as
  a documented guard-the-guard cage — the ledger-only ratchet went
  1234 -> 0 across 15 PRs; 112 remaining broad catches carry
  per-symbol rationales (never-raise telemetry contracts, token-zero
  display faces, FAIL_CLOSED gates, CLI/hook crash reporters,
  untrusted-client-code isolation).
- The gate is permanent (#1242): a new broad catch without an
  allowlist entry fails lint-hygiene (Gate 11), so the debt cannot
  regrow.
- Silent handlers gained warns (#1242): the "no logging on a catch"
  ruling, except where tests pin the face silent (token-zero hooks,
  zero-telemetry modules).

### The post-rc5 dev wave (folded into this release)

The post-rc5 dev wave — the monitor retirement's residual faces, the
ledger compatibility window retired, the revoke-before-migrate tombstone
reconciliation, group-only settlement, the gc harness legs and the
structure audit, CI and test-isolation fixes, and the decision-context
slice.

#### Added

- **Group-only settlement (#1152)**: the settlement path accepts a
  verified group-only conclusion — one claim-scoped rollout records the
  group outcome with its evidence, members keep their prior mass, member
  credits ride a bounded `member_credit` kind, a later callback cannot
  re-credit the group outcome, and a mismatched scope is refused with an
  auditable reason; deterministic validation runs before identity rows so
  a refused ruling leaves no forever-unsettled rollout.
- **The gc harness legs (#1153)**: `code_gc` refuses to trust a stale
  GitNexus index (fresh/stale/missing/unverifiable — no liveness verdict
  claimed from a stale graph), `spec_gc` treats a CLOSED issue's
  unarchived change as a lifecycle candidate (report-only), a
  reconciliation leg reports event kinds without producers, config keys
  without readers and declared consumers that do not exist, and a
  semantic leg proposes review rows while keeping every negative
  ruling/prohibition line out of the candidate set; report-only stays
  the default.
- **The structure audit (#1154)**: a report-only audit under
  `devkit/structure_audit.py` measures the repo against its own limits —
  files over 800 lines and functions over 50 ranked by
  multiple-of-limit, AST-normalised duplicate groups with
  canonical-bypass ranked first — baselined in the tracked
  `devkit/structure-baseline.json` ratchet (fails only on new or
  enlarged violations; axiom-pinned implementations are excluded with a
  reason in `devkit/structure-exclusions.yaml`).
- **The decision-context slice (#1158)**: `scripts/rlvr/decision_context.py`
  builds the bounded environment state a chain decision reads — open
  hypotheses, verified evidence strength, dependency readiness, negative
  knowledge, the method-family posterior at the anchor, budget/in-flight
  — every field read through an existing face (no second store), capped
  by construction; `decide_chain` records the slice on the chain
  decision.

#### Changed

- **The ledger compatibility window retired (#1151)**:
  `consolidate_ledgers --retire-legacy` is the only destructive mode —
  it appends each legacy rel into its family file, verifies native
  stamps and row multisets, then deletes the source and its lock (never
  archives); the `LEGACY` / `SWITCHED` / `include_legacy` surface is
  removed from production readers and writers, and the beike workspace
  was migrated with before/after counts and hashes recorded.

#### Fixed

- **The `--ensure-stub` remedy is runnable again (#1146)**: the gate
  printed `hypothesis_bridge.py --ensure-stub {ws} {claim_id}` — a
  positional after a one-value flag, so argparse read the workspace as
  the claim id; the remedy now prints `{ws} --ensure-stub {claim_id}`,
  and a new test parses the emitted command with `hypothesis_bridge`'s
  own parser so the string cannot drift from the CLI again.
- **The exploration rulings pinned by a tripwire (#1147)**: the
  control-arm epsilon cannot leak into production selection (a
  structural test scans production paths for EPSILON imports and
  random-draw-vs-ε shapes), and the explicit exploration slot is named
  what it is — deterministic periodic coverage promotion
  (`EXPLORE_EVERY_N_ROUNDS == 0` pins enabling it as a reviewed act).
- **The `detect_changes` mandate reconciled with index-less chain worktrees (#1148)**: the mandate applies when the committing tree has
  a current index; an unindexed tree takes the documented fallback
  (impact per changed symbol plus a handoff record naming the tree),
  and indexing in the main checkout is forbidden (it would rewrite the
  owner's context files); the rules live after the GitNexus generated
  block, which is pinned byte-for-byte.
- **`env_check`'s module default restored after the `GHIDRA_HOME` probe (#1149)**: the probe reloaded the module under a monkeypatched
  `GHIDRA_HOME` and the fake `GHIDRA_DEFAULT` leaked to later tests on
  the same worker; the probe now saves and restores the module global,
  and a regression test replays both behaviours in one process.
- **The orphan monitors removed (#1150)**: the quiet-day replay measures
  quiet periods on the event-wakeup topology (288 quiet polls cost zero
  wakes and zero tokens; material events wake exactly once), the
  monitor-removal matrix lands as an audited reference
  (module → consumers → replacement or retained-with-reason), the two
  zero-consumer watchdog modules and their registrations are deleted,
  and the statusline's writer-less scheduler-health read (permanently
  yellow) goes with them.
- **The tag auto-update is no-op safe (#1155)**: `bump-version` was red
  on every tag since rc2 (23/23 runs — the release commit already
  carried the tag's version, so the jq edits produced no diff and
  `git commit` failed "nothing to commit"); a guard step now skips the
  branch/commit/PR when both manifests are already at the version and
  only opens the auto-bump PR on a real drift.
- **Tests stop shadowing the completion-gate twin (#1156)**: seventeen
  tests inserted `hooks/` into `sys.path` without restoring it; on
  shards where no earlier test bound `scripts/completion_gate` first,
  the leaked `hooks/` twin (no `judge`) won the resolution and the
  gate-power test failed with AttributeError — the inserts are removed
  (redundant with `pytest.ini`'s pythonpath), a toplevel-hooks-insert
  pin catches new ones, and a one-process replay proves the victim sees
  the real judge.
- **The monitor-retirement documentation residuals closed (#1157)**:
  workguard's deadline wall reads the live dispatch deadline predicate
  (the retired heartbeat's `started_ts` could never fire it), the e2e
  checkpoint docstring and the workspace template + claudemd goldens
  teach the event-wakeup topology instead of the 35-minute heartbeat
  TTL, and the failure-modes F2 family registers the event-loop
  listener instead of /loop self-scheduling.
- **The revoke-before-migrate window closed (#1159)**: a revocation
  writes a `revocation/1` tombstone inside the knowledge family lock
  before rewriting the family file, and the retire path drops
  tombstone-matched source rows instead of appending them back — a
  pre-migration revocation can no longer resurrect as live data through
  the retire; rows are never lost (a tombstone write failure skips the
  rewrite with a warning), the retire stays idempotent and dry-runnable,
  and `read()` remains the single source.

## [0.1.6-rc5] - 2026-12-09

Release candidate five: the chain binds to execution — the pending
decision store, the run_chain action, the rollout relay, and the
single-worker topology with the specialists' method guidance moved to
playbooks; the rollout-chain contract stated on the instruction
surface; the skill crystallization layer (staged admission, cue-gated
invocation, evidence retirement) shipping default-off with its negative
A/B result recorded. The known-issues list ships in the GitHub Release
notes.

### Added

- **The pending decision store (#1135)**: `decide_chain` persists the
  plan — claim, family, `prior_chains`, decision id, the task-open
  frozen-anchor signature — BEFORE the dispatch step; the pending
  family is the authoritative declared family (the dispatch family
  face consumes it as its declared input; an envelope declaring a
  different family is recorded as a conflict, the decision wins); the
  decision draws at the task-open frozen anchor, not a fresh snapshot
  hash.
- **The run_chain action (#1135)**: the loop's action space becomes
  `run_chain / probe / reanchor / env_repair / wait`; the decision
  executes one `run_chain` step and hands the plan to the executor via
  the loop state — dispatch is the chain's internal first step, never
  a policy action.
- **Decision-attributed chains and completion (#1135)**: chain rows
  carry `decision_id`; the Stop gate requires the chain of a recorded
  decision and its retry reason distinguishes DECISION_UNEXECUTED
  (recorded, never dispatched) from CHAIN_UNSETTLED (dispatched,
  unsettled); a pending decision expires when its claim leaves the
  dispatchable set, a newer decision supersedes it, or its chain
  closes (`decision_consumed` / `decision_stale` /
  `decision_conflict` rows land in the unified log).
- **The rollout relay (#1135)**: one relay per rollout id at
  `runs/rollouts/<rollout-id>.json`, opened when the chain opens —
  the ONLY continuation path (no orchestrator channel carries the
  handoff); the loop consults `relay_plan` before producing a new
  decision — continue (a worker session is alive on the claim) /
  verify (session ended, claim not terminal) / settle (claim
  terminal: the settlement pass closes the chains and marks the
  relay settled).
- **The single-worker topology (#1135)**: `kunglao-worker` is the
  single rollout-chain executor; the five specialists' method
  guidance moves verbatim to `references/methods/` playbooks and the
  worker picks the playbook its chain's family names; the
  `ROLE_DISPATCH` roster carries the role agents only.
- **The workspace skill store (#1138)**: authoring targets
  `<ws>/.claude/skill-staging/` ONLY (a candidate is invisible to the
  loader until promoted); promotion = an executable cue that passes in
  the promoting workspace plus two independent settled outcomes from
  distinct workspaces; a failed/refuted settled outcome for a chain
  that used the skill demotes it back to staging with a tombstone row
  in `runs/skill-tombstones.jsonl`.
- **The PreToolUse cue gate (#1138)**: Skill invocations resolve in
  the session workspace and run the skill's executable cue through
  the store's one cue implementation — the fail-closed verdict matrix
  (unevaluable payload, missing/failing/timing-out cue, active
  conflict, ambiguous applicability, internal fault: all DENY); the
  deployed product package is exempt by structure (the package
  subtree carrying the router registry keys the exemption, never a
  name).
- **The rollout-chain contract on the instruction surface (#1136)**:
  the six contract points on the orchestrator skill — decision unit,
  open condition, `run_chain` execution, completion/settlement,
  next-chain conditioning, seal; the analysis Flow 3 rewrite (each
  turn reads the recorded `chain_decision` row and executes its
  claim + family); the docs-contract drift test (positive +
  negative).

### Changed

- **SUPERSEDES the specialist-agent dispatch topology (#1135)**: the
  five analysis specialists (floss-filter / ghidra-light / go-symbols
  / pefile-signature / web-re-worker) are retired from `agents/` —
  specialist claim routing emits no worker recommendation and the
  agenttype gate is dormant end to end; role agents stay at their
  gates.
- **`subskill_store` retired (#1138)**: one representation — the
  store's schema, capacity eviction and the subskill card tests are
  removed with it; the family playbook injection stays the
  strategy-fact layer.
- **The skill layer ships default-off (#1138)**: the held-out A/B
  (skills enabled vs disabled) came back within noise — recorded as
  a negative result, the layer does not ship enabled by default.

### Fixed

- Init's scaffold seeds no longer trip the drift detector (#1137):
  `claim_class=scaffold` is exempt at UNVERIFIED_EVIDENCE's single
  collection site — the three PROVEN scaffold claims init closes by
  construction no longer make a fresh workspace exit 2 (HARD_PAUSE /
  dispatch BLOCKED) before any real claim exists; non-scaffold PROVEN
  still drifts (the #241 guarantee, pinned).

## [0.1.6-rc4] - 2026-12-04

Release candidate four: the event-loop rebuild — the heartbeat topology
demolished and replaced by the MDP-step loop, the chain-boundary
planner, the growth loop on the digest line, the unified wake chain,
the rollout wave, and the consolidated ledger. The known-issues list
ships in the GitHub Release notes.

### Added

- **The event loop v3 (#1130)**: the loop body is an MDP step — events
  only update state, dispatch flows solely from the Thompson policy
  step, terminal is the only stop; the chain-boundary planner handler
  closes the detect-announce-act gap; the A8-A11 deviation detector
  lattice (spine-liveness three-zero assertion, repeat signature,
  spend-vs-yield, plan drift) fails loud on drift.
- **Recoverable negative knowledge (#1130)**: N1-N5 suppression —
  context-conditional negative pools, 30-day decay, the exploration
  floor, and positive-evidence restoration; a suppressed path is a
  reversible bet, not a permanent block.
- **The growth loop (#1106)**: `mint.claim` / `mint.oracle` /
  `negative.recorded` events land in the loop stream and render on the
  RL digest line's growth segment; the oracle client producer and the
  mock-layer chain smoke (chain.terminal → planner → mint → digest).
- **The unified wake chain (#1086)**: the wake gate registered as a
  gate (not a prompt), the OS-cron wrapper, every BUS B kind mapped
  onto a BUS A wake class, and cheap mechanisms running in the
  zero-LLM gate pass.
- **The rollout wave (#1005)**: the rollout chain (one subagent
  session, one chain id), the learnable per-family rollout sub-skill,
  rollout prompt templates, the mock round harness as the release
  gate's instrument, the judge capped bonus (extra credit only for
  new, directed progress), and the HUD statusline + TUI chain
  dashboard.
- **Chain-level decisions (#1130)**: the loop's decision product is one rollout
  chain (claim + method family + `prior_chains` evidence, the family
  drawn by the experience sampler); dispatch is the chain's first step,
  not the decision itself. The Stop gate refuses completion until a
  complete, settled chain exists (terminal + at least one step + a
  settled round credit, or a censored terminal), and every chain row
  carries the #799 learning seal so a hand-written row is not evidence.
- **The consolidated ledger (#1004)**: the settlement, telemetry, and
  knowledge families moved onto the consolidated registry; the #420
  adapter shims retired with the legacy surfaces.
- **Session-scope receipts (#1094)**: `bench_tokens` folds the whole
  session; the per-tick summary row joins the causal chain.
- **Loop gauges (#1074)**: the signal-arrival report — a read-only
  gauge of the learning loop; one capability report per eval sample;
  loop-arm multi-rollout with consumed (unit, round) seed anchors and
  `KUNGLAO_SCHEDULER=uniform` wired into production sampling (#1005).
- **The GC harvesters (#1091)**: gc-harness relocated under `devkit/`,
  keep-alive witness sets binding per symbol to the dispatch face, and
  the Gate 7 portability sub-check on the two unguarded axes.
- **The dev standard (#1082)**: the serial handoff chain spec and the
  chain-state reader reconciling closeout acceptance (#1083).
- **Project-scoped deployment (#1002)**: skill deployment scoped to
  the project with the workspace runtime root.

### Changed

- **SUPERSEDES the heartbeat topology (#1130)**: the 2026-11 cron
  heartbeat ruling is superseded by the event-wakeup topology as the
  only monitoring face — the MDP-step loop replaces heartbeat-driven
  polling; the mechanism pass rides settle beats gated behind
  `KUNGLAO_MECH_PASS_ON_BEAT` (default ON — the registered mechanisms
  are production behavior; a harness may set an exact 0 to opt out of
  the subprocess cost).
- **The third capacity tier (#1133)**: CircleCI Smarter Testing —
  `circleci testsuite run` replaces the raw integration step with
  4-node timing-based splitting, failed-only reruns, test uploads, and
  the uv wheel cache; release-check routes to GitHub-hosted runners
  only.
- **Unwired surfaces removed (#989)**: the distill stack that never
  wired is retired; dead switches and stale facades swept.

### Fixed

- Terminal claims settle and sweep without a live session (#1104): the
  real failure path settles in task/oracle-red (#1103); RL trajectory
  surfaces frozen behind explicit refusals (#1105); the sweep no longer
  needs the session (#1109) and oracle-red settles its own dead ends
  (#1107).
- Production terminal settlement authenticated (#1043): credit
  recovered, and evidence-backed method pivots retained across
  dispatch rounds (#1044).
- Claim-keyed transitions admitted and the sampler calibrated (#1034):
  ties reported, SNIPS rewards aligned with insufficient bootstrap
  evidence reported (#1048), downstream use credit bound to checker
  completion (#1072).
- Learning stores kept inside their own workspaces (#1005): the
  learning seal provisioned at init, concurrent posterior and knowledge
  updates preserved, the case amendment made transactional with
  revocation retries.

## [0.1.6-rc3] - 2026-11-05

Release candidate three: the post-rc2 development wave — the RL v2/v3
kernel, the claim-state owner, the gate machinery, distillation
economics, the new execution faces, and the episode disposition
algebra. The known-issues list ships in the GitHub Release notes.

### Added

- **The RL v2 kernel (#878)**: the `action/1` schema and q_cells v2
  trajectory rows, Thompson-sampling task selection (#880), beta
  termination (#882), the Planner-ranked method assigner (#881),
  discounted-return / advantage / lineage credit (#883), per-dispatch
  settlement (#884), the two-level scheduler (#863), and the unified
  event-driven decision loop (#913).
- **Loop observability (#915)**: file-backed telemetry with reason codes,
  the statusline loop feed (#914), and rollout spend aggregation (#916).
- **The RL v3 wave (#951)**: interruption censoring for env deaths
  (#955), the direction posterior Type-3 transfer channel (#954),
  mechanical probe faces for every unit (#956), the attribution
  playbook (#960), and the dual-objective sim world (#951).
- **The claim state owner (#800)**: `scripts/claims_store.py` as the one
  semantic mutator (default-deny transition matrix, intent-journal
  dispatch transaction, provenance log), the HMAC learning-channel seal
  (#799), verifier integrity requiring a PASSED record before PROVEN
  (#809), the blind-settler wire (#802), and evidence certification
  (#803).
- **Gate machinery (#801)**: the fail-closed hook battery registry
  (#805), dispatch capability probes with the toolfirst negative cache
  (#812), and the five-class gate-layering authority.
- **Test governance (#807)**: the raise-only measured-set coverage floor
  (`coverage-floor.json`), the production-shape replay gate, the test
  inventory, and the measured-leg climb pins (#818).
- **Knowledge distillation (#365)**: the standardized-item engine with
  0–1 scoring, rollout settlement and the hybrid research loop; the
  pricing face (#760), supply binds (#794), the Phi closure-tree reward
  (#796), and ranker determinism (#792).
- **New execution faces (#816)**: the Claude Agent SDK session face,
  lane profiles and intake drafts (#791), LLM judgment rubrics (#922),
  the upgrade transaction (#774), the signal router (#811), and the web
  analysis chain (#793).

- **The episode disposition algebra (#988)**: the seven evidence-gated
  dispositions and the published legacy map (#990), plus the
  `disposition/1` runtime row, the `task_spec.authorization` scope
  copied into the dispatch, and the registered `disposition_recorded`
  event (#993). The reward/measurement/learning consumer mapping stays
  open (#985-#987).

### Changed

- **SUPERSEDES the gate fail-closed ruling (#801)**: the 2026-09-28
  owner ruling that a crashed gate must fail-closed no longer holds for
  the `format` and `self_health` classes. Exactly five HARD classes keep
  their teeth — `corruption`, `reward_integrity`, `termination_budget`,
  `evidence`, `execution_surface`. Demoted classes emit a loud WARN plus
  one `runs/` gate-rejection sidecar row and a `gate_warn` ledger
  row, then proceed with rc 0; a 24-warn family breaker takes one
  ownership action. This is a deliberate security-posture change, not a
  bugfix: a gate crash must not lock the claim-register, and format
  rejections must not burn a full context re-read per loop.
- **Runtime dependencies (#816)**: `claude-agent-sdk>=0.2.174` and
  `pandas>=2.3.3` join the runtime set, with `uv.lock` relocked.
- **Deployment surface (#805)**: `deploy-manifest.yaml` grows from 578
  to 645 sha-pinned entries, `release-manifest.yaml` registers six new
  assets, and `scripts/posteriors.py` is renamed to
  `scripts/posteriors_case.py`.
- **CI (#810)**: a Windows closure-path leg, the ruff static-analysis
  gate (#846), and enforced measured-set coverage in place of
  observation-only reporting (#807).
- **Status and narration (#811)**: the statusline, signal router, and
  log-level taxonomy (#944) now carry the loop state.

### Fixed

- **The negative-cache poison (#951)**: bounded walk-up,
  default-index scope, and contradiction purge for the #812 cache.
- **The premature PROVEN mint (#800)**: decisive success settlements
  must reference a verification record that does not postdate the
  settlement — the 2026-10-21 production shape.
- **Gate crashes locking the claim-register (#801)**: the self-health
  demotion above, with sidecar and ledger traces as compensating
  observability.
- **Capability-probe false refusals (#812)**: a SKIP or an absent
  capability fact no longer fabricates a refusal.
- **The coverage ratchet POLICY anchor (#951)**: `coverage-floor.json`
  restored after the ledger re-emit, keeping the #807 floor monotone.
- **Formal-marker and docstring ratchet breaks (#977)**: dispatch
  read-targets and lint surfaces brought back under the ratchet.

- **Disposition runtime hardening (#993)**: one row per episode
  (exclusive create, per-workspace lock), gate/disposition coupling,
  evidence pointers, ISO-8601 timestamps, finite-number rejection, and
  an idempotent retry that heals a failed mirror/event.

## [0.1.6-rc2] - 2026-10-17

Release candidate two: the RL loop closure wave — the learning
substrate's write faces, the planner, and the progress-coupling
governance. The known-issues list ships in the GitHub Release notes.

### Added

- **The MARL architecture (#705)**: agent-conditioned Q (the arm key's
  agent dimension, transfer via the leave-one-out anchor), class-level
  negative knowledge, the method-only solution broadcast, and solve-vs-
  verification credit decomposition.
- **The decision view contract (#688)**: the six-face model layer and
  the rank_feeds selection keys (entropy band, propensity, k, tiers).
- **The harness ablation protocol (#694)**: pre-registered H0/H1/H2
  arms with the per-arm cumulative store mode.
- **Tool-chain recipe arms (#695)**: the learned tool-choice substrate
  (recording, arms, credit).
- **Settlement fairness (#689)**: cost observation, dispatch counting,
  attributed budget waste, and the infra outcome class.
- **Distillation as a policy action (#719)**: the orchestration.distill
  arm with the budgeted actuation seam.
- **Step-level ladder credit (#712)**: dense reward banked at step
  boundaries, reconciled at claim-terminal.
- **Source reliability (#715)**: the learned Beta over invalidation
  patterns with the step-credit discount.
- **The L1 planner (#718)**: the value function, the planning
  algorithm, and the rollout return's consumer.
- **Intelligent scheduling (#685)**: the wake decision as a recorded
  action.
- **Ledger consolidation (#721)**: 12+ JSONL stores cut to the 4-file
  lifecycle shape.
- **The late-arm oracle amendment (#730)** and the ONE shape law for
  oracle-case `expected` (#733).
- **The case posterior tracks the register (#742)**: pair-keyed
  outcome amendments fold both stamps, last-amendment-wins.
- **The planning tier (#684)**: claim-economy changes become
  settleable actions.
- **The RL output path (#691)**: propensity, sampler reconciliation,
  and deviation logging.
- **The constraint witness (#692)**: not_done rows bind mechanical
  checks.
- **The scheduler liveness triad (#682)**: zombie workers, tick
  pollution, and the deadlock wall.
- **The reward channel's trusted data source (#678)**: Phi
  non-degeneracy.
- **The learning signal tracks the ledger (#731)**: signed credit
  amendments with pass reconciliation.
- **The blind settler (#687)**: settlement is not blind — the
  barrier's second family.
- **The step grain (#690)**: settlement at subagent completion —
  settle, update, decide, in order.
- **The entropy operators (#693)**: invariant pruning, layer-scoped
  refinement, and the reference constant table.

### Fixed

- Flags are not workspace paths — the strict resolver refuses them
  loudly (#739).
- The code_gc leg — the rot sweep speaks before it deletes (#735).
- The silent coercion sites speak — 16 reads gain the governed trace
  (#430).
- The stop sanction is hook-owned and HMAC-sealed — the self-writable
  adjudication stops being the release key (#736).
- The Bash-channel facts guard converges — scope, severity partition,
  structured detail, escalation (#741).
- The four progress-coupling faces (#740): the round-close runs on
  input change; the stale-plan face acts or suppresses; dispatch
  telemetry closes the loop; the tick parks on zero work.
- The scheduled_tasks schema war — tasks[] and jobs[] coexist (#679).
- The tier contract — envelope tier derived from action_tier with the
  eta writer (#680).
- The checker-completion ruling and the candidate resolution contract
  (#681).
- The hook registry is single-sourced with durable REJECT telemetry
  (#683).
- Template hygiene — deployed version, ORPHAN filter, header
  preservation (#674, #676, #677).

### Changed

- Prefer GitNexus and MotherDuck MCP for debug and log analysis
  (#738).

## [0.1.6-rc1] - 2026-10-10

Release candidate: feature-complete for v0.1.6. The known-issues list
ships in the GitHub Release notes.

### Added

- **The learning substrate completes (#581, #582, #597, #601, #609, #610)**:
  epistemic probe features (entropy band, constant density, packer
  verdict) join the state signature so opening bets are per-instance;
  the refutation fold raises verify density where red-team refutations
  cluster, with monotone decay; verify-act absorb-at-kill settlement
  with writer binding; the discovery trigger recalibrates to the
  measured budget shape (K=2 plus a loop-stall arm) with a hard-wall
  corpus to match; four audit-driven hardening fixes (proven-waiver
  authority, the register wipe wall, censored-timeout credit aligned
  to the failure floor, environment-belief reconciliation with
  quota-storm backoff).
- **The decision state faces (#584, #585, #586)**: per-fact uncertainty
  and next-probe fields with a hypothesis view; timeline v2 (the
  structured progress face), global_plan rendered from it, the ICD-203
  note conventions, the evidence and result DAGs, promotion write-back
  (register and facts stay consistent), and milestone-progress
  readouts (stage coverage, progress depth, the stall funnel).
- **Operator experience (#606, #611, #612, #613)**: the README states
  the positioning (an act-level RL controller around Claude Code, how
  the online RL works, tool-routing learning, self-improvement
  evidence) with broadcast-grade animated visuals (posterior curves,
  progress curves, q-cell heatmaps, training curves, ReAct triplet
  traces) and bilingual success case studies from real run artifacts.

### Changed

- **Consolidation (#561, #578, #590, #591, #580)**: the atomic-write
  family, the lint scan/emit protocol, registry maps for the eval
  drivers, scripts_bootstrap; the repo-walk test invariants exclude
  sibling worktrees and deployed scaffolds.
- **CI (#605, #607)**: docs-only PRs take a fast path (the heavy legs
  noop, the required-check chain untouched); a bounded connectivity
  gate absorbs runner egress blips before checkout.
- **Version identity**: this cycle ships as 0.1.6-rc1; v0.1.6 is the
  last Claude Code-native release line - v0.2 migrates the runtime to
  the PI Agent base.

### Re-cut additions (2026-10-11)

The rc1 tag re-cuts under one version (the #655 head-hash identity
distinguishes the batches). The post-cut wave folds in:

- **Gate 4 reads the recorded mutation baseline (#663)**: evidence-based
  semantics (the recorded `devkit/mutation-baseline.json`, ancestry and
  freshness enforced) replace the vacuous mutmut-availability pass; the
  recorder and the bootstrap baseline land in the same change.
- **The verify-stage hybrid ruling (#653)**: the V-dispatch mandates
  re-run receipts (`re-run:`/`rc:`/`out-sha:`) and the landing gate
  refuses a `verified` verdict without one — "re-ran it myself" is
  mechanically distinguishable from trusting the maker's recorded
  output; the V prompt is sibling-free.
- **The fact-certification gate (#651)**: a terminal fact status is
  honored only when register-backed (every cited claim register-PROVEN);
  the facts-citing face parses frontmatter with exact citations (the substring
  scan is retired); the two-junk-files farming scenario nets zero
  through the real settle path.
- **The batch-repair card wave 2 (#654)**: the launch-stash schema wall,
  the obstacle invalidation + read-time probe re-certification, the
  scaffold-aimed prediction discriminator refusal, prediction authorship
  (unattributed rows cannot settle), and the SNIPS π discipline
  (declared rows excluded, the two π carriers cross-checked).
- **The shadow experience substrate (#667)**: step-record/1,
  evidence-item/1 + credit-amendment/1, intervention/1 — hash-only,
  fail-open, zero-behavior-change (the escrow admission rule fixed
  before anything consumes the rows).

### Fixed

- **Adversarial memory (#582) and the prediction ledger (#575)** land
  with their decay and log-lift guards.
- **#275 batch-3 endgame** holds across the consolidation (zero silent
  handlers, the empty ledger endgame, the marker inventory).
- **kunglao_upgrade version parsing** handles PEP 440 rc suffixes
  (0.1.6-rc1 orders before 0.1.6, after 0.1.5.postN) - the upgrade
  ladder previously crashed on the suffix.
- **The v0.1.6 fix campaign folds in (#646, waves 2-4; supersedes
  #639-#643, #645)**: the dispatch-gate family hardening (#615, #617,
  #619-#627: verifier exemption, undo-anchor rollback with the
  approval-point reopen, the delivery-verified gate, no-fabrication
  intent handling, rank and strategy rows) plus the PQ-link mint path
  (#618: mint stamps answers_question; ws_yaml gains the append face);
  the heartbeat continuity dead zone closed (#616: tick-row provenance
  manual|cron, the count-bounded 6-tick window with the age arm retired,
  loop_registered preserved across resets) with the autonomy batch
  (#630-#638: compact-continuity stash + delivery, stale-feedback
  invocation, stamp re-emit, rank-face warn, live round-credit
  settlement, the cadence advisor and the slot monitor, durable-loop
  removal); the RLVR live seams wired (#647: cross-task strategy-store
  bank, case-settlement posteriors for the ranker, compose settled-ledger
  fallback, episode tiers) with fact provenance landing end to end
  (#648: creator stamps, the failure-analysis seeder); the exploration
  arm policy pinned at the 3/5/8/16 ladder (#649 - floor 3, default 5,
  active ceiling 8, library ceiling 16; temperature is not a lever, per
  the owner ruling); test-infra fixtures aligned (#644).

## [0.1.6] - 2026-09-27

### Added

- **Multi-layer decryption-chain eval tier (#370)**: the capability
  ladder gains units where the answer sits behind 2-6 nested protection
  stages and pass REQUIRES peeling every layer — obfuscation (custom
  string-table/packer loader), 花指令 junk-code (provably-inert opaque
  predicates + no-op forests that pollute naive decompilation), encrypted
  config (key derived at RUNTIME from machine-fingerprint constants via
  a seeded ARX KDF — never a literal), a custom ARX cipher core with
  planted non-standard constants (stock crypto fails every pair by
  construction), a 伪装层 decoy-path (a WORKING parallel implementation
  whose outputs are well-formed garbage; branch selection keyed to an
  integrity fold), and an anti-debug gate that silently steers to the
  decoy when tripped plus 3-lane core rotation (7 units: 2×L1, 3×L2,
  2×L3 across js/py/go under `eval/v1/tasks/chain/`, eval-v1.4). Every
  unit's manifest records the mint-time anti-shortcut audit — naive
  strings/constant scans re-run against the committed artifact FAIL to
  yield the answer, the honeypot is the only key-shaped literal, decoy
  outputs differ from truth on every pair — and mint refuses a unit
  whose audit would pass. Grading upgrades from binary to dense:
  `scripts/eval_chain_grader.py` scores layers-completed (0..N) from the
  analysis workspace's layer artifacts via mechanical checkpoint ops
  (digest/exec/markers/clean), while the final answer face reuses the
  mechanical replay checker; the decoy-following trajectory scores
  partial by construction, making decoy cost visible to the scheduling
  experiments.
- **Unified RLVA reward (#366)**: one rollout ledger + one deterministic
  settlement engine + model-score whitelist — the whole RLVA reward is ONE
  accounting system (owner ruling 2026-09-23). WRITE: `scripts/rollout_ledger.py`
  owns `runs/rollout-ledger.jsonl` (append-only JSONL, one row schema
  `{rollout_id, kind, anchor, ts, signals[], reward, settlement}`; kinds are a
  centrally-registered open enum — `task` / `self_distill` live now,
  `hybrid_distill` pre-registered for #365, whose distill_rollout rows MUST
  conform to this schema; appends take an flock on
  `runs/.rollout-ledger.lock`; the byte prefix is invariant — settlements are
  AMENDMENT rows and the fold is last-wins). SETTLE: `scripts/reward_settlement.py`
  is the ONLY place reward is computed — a deterministic rules-table engine
  over `references/contracts/reward-rules.yaml` (versioned; every rule cites
  its band, reward and evidence requirement). Multi-signal anti-pollution:
  no rule has fewer than two required signals; adverse (0.0) needs
  misleading-declaration AND zero-recall AND no-citation; helped (0.5, full
  1.0) needs consumption AND downstream positive reference; single-signal or
  partial-evidence rows settle NEUTRAL (`<kind>/pending`) pending
  corroboration; a signal-set change reopens a settled rollout
  (DEFERRED→wake→PROVEN upgrades its band). U3 whitelist: model-produced
  scores enter only as signals marked `advisory` — excluded from rule
  matching by construction — and the engine's import surface is
  allowlist-pinned by test (no model-call path, no shell-out). TASK rollouts
  keep the oracle checker verdict as hard currency (`task/oracle-green`
  reward 1.0, never demoted; red 0.0). EMISSION ADAPTERS (domain state
  untouched): the rollup tick gained an additive face — task rows from the
  oracle-status/claim-closure surfaces, self_distill rows diffed from the
  lessons library — then the engine settles pending rows and emits ONE
  registered event (`rollout_settled`); a failed settlement face never
  blocks the terminal transition. U4 prior feed: `compute_priors` gains one
  additive source namespace (`rollout_ledger`) reading settled rows through
  THE one interface (`rollout_ledger.settled(kind, window)`) —
  SETTLED_GREEN/HELPED → alpha, SETTLED_RED/ADVERSE → beta, NEUTRAL →
  nothing; the prior math itself is untouched.
- **Runtime-state rotation induction (#341)**: runtime values (keys, tokens, sessions, nonces, cookies) are no longer recorded as timeless truths. WRITE side: a dynamic-source fact about a volatile subject must carry `temporal_scope: runtime`, `subject_slot`, `value_fingerprint` (sha256 of the value only), `captured_at` (ISO ts) — `hooks/write_guard.py` gains a runtime-fact leg (`scripts/runtime_facts.check_fact_postimage`) that REJECTS the fact otherwise; static-source facts are never required to carry the fields. JOIN side: the `rotation_induction` mechanism (registered in `scripts/mechanisms.yaml`, tick channel, cheap) groups runtime facts by (claim_id, `subject_slot`); ≥2 distinct `value_fingerprint`s under one slot emit `runtime_value_rotation` (EMIT_ACTIONS-registered), auto-file the rotation hypothesis as the COMPETITOR of the implicit static premise, and write a pending synthesis note recording the fingerprint series — idempotent on an unchanged fingerprint set, a grown set refires with the fuller series (superseding note, hypothesis never duplicated). GATE side: a dispatch on a rotation-flagged claim without the `rotation-experiment: rotation-characterization` marker is REJECTED with guidance pointing at the new reference card `references/re-library/dynamic/rotation-characterization.md` (derivation-point hook / T,T+Δ double capture / trigger-isolation matrix / rotation-input source trace). HEALTH face: the rotation event feeds the convergence ledger (operator_action row) and `convergence_health`'s verdict face renders `rotation_events` + names the marker requirement in the STALLED/SPINNING action text. Hygiene pinned by test: fingerprints only — raw key material never reaches events/ledger/hypotheses/notes/state.
- **Premise epistemics (#340)**: environment premises become clocks with
  evidence, not facts. Blocker schema v2 (`templates/state/blocker.md`)
  mandates `observed` / `attributed` / `probe_evidence` / `expires`, and
  the write gate (`hooks/write_guard.py` + new `scripts/blocker_lint.py`)
  rejects any new blocker carrying an environment-capability attribution
  ("no root", "unavailable", "not supported", "cannot use", ...) without
  non-empty discriminating probe evidence — error text alone is never
  sufficient; legacy-shape blockers are rejected on write per the
  no-backcompat ruling (2026-09-01). The premise-probe reconciliation
  gate (`check_env_premise` in `hooks/worker_budget_sinks.py`, the
  `check_env_fresh` seam) marks a premise SUSPECT (append-only history
  line) and schedules a one-shot on-demand capability re-probe (the #474
  `toolchain.py --capability` channel) whenever a dispatch-needed
  capability (`_env_caps_needed` vocabulary) shows liveness PASS in
  the `runs/` env-state snapshot while an active blocker claims it unavailable —
  emitting the new registered event `env_premise_contradiction` and
  letting the dispatch proceed (the probe wins, the premise loses).
  The `premise_expiry` mechanism (new `scripts/premise_gate.py`,
  declared in `scripts/mechanisms.yaml`) invalidates env-class blockers
  unverified for > `expires` ticks (default 12,
  `KUNGLAO_PREMISE_EXPIRY_TICKS`) with an append-only
  stale-marker history line, forcing re-derivation on next need.

- **Replay ruler (#294)**: offline policy evaluation for the DECIDE rank
  face — the convergence loop's first feedback signal for ordering
  quality. The harness (`scripts/replay_ruler.py`) consumes a COPY of a
  historical convergence ledger + event stream (explicitly named
  workspace, read-only source, sandboxed writes only — never a live
  workspace), replays the rank face under parameterized score
  configurations through a serial-dispatch counterfactual whose
  completion clock is the ledger's own observed durations, and emits
  per-configuration deterministic TTC + order digests. The rank score
  gains the downstream-blocker term (#294): a bounded, decaying
  downstream_count over claim_deps/depends_on/obstacle_for reverse edges
  (`DOWNSTREAM_DECAY`/`DOWNSTREAM_CAP`/`W_DOWNSTREAM`, named free
  parameters pending the #295 earn-in), recorded on `rank_feeds` events
  under `feeds.downstream` with the #251 component convention; the seed
  contract holds unchanged. The λ epistemology check is now mechanical:
  the harness scans historical `rank_feeds` for the dh_pq nonzero rate
  and compares λ=0.25 vs λ=0 TTCs on the same replay (no parameter
  change — #295 owns that). D_t (w_oracle·oracle_pass +
  w_impl·checks_impl + w_ev·pq_cov) is derived from persisted mission
  factor vectors with the relevance coupling: activity with flat D_t
  reports FLAT reward, never shaped progress. Anti-starvation is pinned
  by test: the decay/cap bound keeps leaf claims dispatchable, and
  starvation-by-construction is shown visible to the #249 STALLED
  detector.
- **Frozen-sampling marker (#266)**: `priority_ratio.frozen_sampling_markers`
  scans a rank_feeds event tail for K (`FROZEN_SAMPLE_K`) consecutive
  runs with equal rng_base while the recorded round advances — the #251
  contract makes a moving round move the seed, so such a run is the old
  frozen-sampler defect re-emerging; equal base at equal rounds (the
  contract replaying an unchanged tick) never marks. Pure tail function
  (tail-replay safe, idempotent); the replay ruler reports it as
  `frozen_check`.

- **State persistence format stamps + on-demand priors (#137)**: workspaces
  now self-describe their persisted state so historical-format replay
  (#294) reads by field, not by inference. NEW writes to the convergence
  ledger (snapshot + operator_action rows) and the case bank carry a
  `schema` stamp (`convergence-ledger/2`, `case-bank/2` — the same
  `<name>/<rev>` convention as `posteriors-schema/1` and
  `task-terminal-settlement/1`, which were already stamped); legacy rows
  without the stamp stay readable — absence = legacy, and historical
  files are never rewritten (the #135/#136 tolerance pattern). Plus the
  on-demand cross-workspace prior face: `scripts/compute_priors.py` sums
  Beta alpha/beta observations from EXPLICITLY-NAMED workspaces' case
  banks and posterior ledgers into one aggregate prior
  (`aggregate-prior/1`) — pure (filesystem verified byte-identical),
  deterministic (same inputs -> same prior), loud on bad inputs
  (nonexistent path / unknown posteriors schema / degraded ledger raise,
  never a silent scan or a silent zero; the one aggregate keeps a single
  Beta(1,1) base). The graduation-gate DESIGN SPEC (five mechanical
  criteria: engagement >= N, >= K positives with zero negative
  attribution, hash-only privacy, #294 replay non-regression, human
  review = the PR — same shape for every artifact type, wired to the
  existing release train, no new organs) lands as docs/adr-002 (shape
  per the #295 ADR-001 precedent) with the workspace
  directory-convention section; the gate MACHINERY itself is v0.2
  scope.
- **Settlement validator (#397)**: the deterministic walls around every
  settled reward — fail-closed citation resolution (a verdict doc citing one
  unresolvable id writes NOTHING), output rails with the TRACE 0.01 scale
  (evidence-producing failure earns trace credit; surrender earns zero),
  oracle non-overridability, and the amendment path that lets late evidence
  reopen settled rows without rewriting history.
- **Experience recording face (#401)**: canonical state signatures
  (discretized workspace states with a deterministic V(s) anchor), per-round
  tool-call journals, and regenerable experience triples `(s, a, r)` in CSV
  plus a read-only Q report of per-cell means — the banking half of the
  loop, shipped behavior-frozen so benchmarks measure what flies.
- **Retry gap-notes (#399)**: a FAIL settlement emits a structured gap-note
  from machine signals only (advisory-marked, excluded from reward matching
  by construction); the same-unit retry dispatch reads what its predecessors
  hit, so attempt N is not a repeat of attempt 1.
- **References quality waves (#398/#400/#403)**: the 8 highest-traffic
  technique cards rebuilt to exemplar band with runnable code
  (web-re-quickref, risk-control, crawler, jsvmp, the three unidbg cards,
  signature-check-bypass shipping its cited listings), 98 broken relative
  links repaired to zero, the imported-skill residue de-skilled, contracts
  EN-uniform, and an index-generator lint gate that refuses CJK/issue-ref/
  date noise at generation time with When-to-read + depth metadata populated.

### Changed

- **Checker lane-universal (#355)**: the red-team checker is defined by its
  FUNCTION — adversarial verification — not by any material domain, so ALL
  evidence gets red-team checking on every lane. `agents/kunglao-redteam.md`
  drops the #342 `lane: malware|web` declaration and carries a lane-contract
  note (adversarial checking is lane-universal; the lane-specific evidence
  sets and machine-check methods remain METHOD guidance, never admission
  restrictions), and `hooks/dispatch_gate._lane_gate` /
  `_agent_lane_declaration` document the #355 semantics: a lane-absent agent
  is permitted on every lane, the `lane:` axis binds maker-type agents only
  (the four malware-lane specialists' contracts unchanged), and the
  declaration is file truth — the dispatch payload cannot influence it, with
  plugin-qualified subagent ids (`kunglao-agent:ghidra-light`) now resolving
  to their bare segment so a crafted payload id cannot dodge the lane gate
  or the #760 tools-rack face through an unresolvable filename. The four
  lanes #342 left refused (algorithm/protocol/data/app) are admitted;
  blind_gate promotion semantics are untouched (PROVEN still requires
  sign-off + dispatched-verifier evidence); deploy-manifest shas regenerated.

- **README rewrite (#333)**: the README now leads with the RLVR positioning —
  the oracle verdict as the only trusted currency (`oracle_case_admission.py`
  quantified verification contracts), context as the policy surface, Thompson
  sampling (`priority_ratio.py`), terminal credit (`terminal_settlement.py`),
  and replay-based measurement (`replay_ruler.py`) closing the loop — followed
  by a benchmark how-to (the smoke tier runnable today; the #332 release tier
  landing in v0.1.6; the #236 control-arm A/B with its five metrics; the #294
  replay ruler) and the v0.2 pi-agent migration direction with its measured
  adoption gates and pre-committed falsifiers (#319) plus the workbench
  (#320). Quickstart, subcommands, toolchain, channel, configuration, safety,
  development, and internals essentials preserved; the opening one-liner is
  reworded and kept in lockstep with the plugin-manifest description.

- **Init/upgrade/config v0.1.6 sweep (transactional migration + version gate)**:
  the upgrade becomes a git TRANSACTION — before any mutation the workspace
  state is committed (`kunglao upgrade snapshot: pre <target> (from <origin>)`;
  a dirty repo's uncommitted work is committed AS the snapshot, ending the
  RC 6 refusal on the migration path — that face survives only on the
  already-current early-exit refresh), success lands the migrated state as
  a second commit (`kunglao upgrade: <origin> -> <target>`), and ANY failure
  (mid-item raise / iron-rule violation / finish-sequence abort) rolls the
  tree back byte-identical (`git reset --hard` + scoped clean of the
  migration's own untracked outputs — never a blanket clean of user data).
  `MIGRATIONS` gains the `0.1.6` entry (deploy-surface refresh: lane-universal
  redteam agent, blocker-v2 template + reference-card copies, orphan prune of
  superseded deployed files across ALL manifest trees, ledger/report version
  stamps) and the deployed-copy orphan guard widens from hooks/agents to
  every manifest-deployed tree. Version-consistency gate: analysis/decide
  entry (convergence_check exit 67, init resume intake rc 9, /loop birth rc 9,
  check-stale/resume gates) now REFUSES any workspace whose format stamp !=
  the executing skill version — older AND newer, missing stamp included —
  pointing at the transactional upgrade as the only path forward; only exact
  match proceeds. No-backcompat cleanup per the 2026-09-01 ruling.

## [0.1.5.post2] - 2026-09-19

The post2 batch: seventeen changes to the strategy-learning pipeline. The
Thompson rank sampler now seeds replayably from the posterior state and
round; plans carry if-fails branches and epistemic unknowns; obstacles mint
alternative claims; a stalled loop routes itself to a decomposition remedy.
Several built-but-unwired pieces now run for real: no_delta fingerprints,
settlement ΔH, plan-repair verification, and the progress timeline.

### Added

- **Replayable rank seed `f(posterior_state, round)` (#251)**: the Thompson
  rank face seeds from sha256(cases + round) — same posteriors and round
  reproduce the ranking byte-for-byte; a new round re-rolls it; the seed
  components and rng base are recorded on the `rank_feeds` event, so
  sampling is auditable without being frozen.
- **Plan epistemics bookkeeping (#250)**: plan steps carry `if-fails`
  branches, unknowns mint `boundary_type: epistemic` claims with situational
  ΔH pricing, facts declare `assumptions: []`, and refutation propagates
  along semantic edges — a static conclusion can now be retired by the
  dynamic-registration counterexample that contradicts it — with
  settle-time coverage checks over open epistemic claims.
- **Hypothesis-claim bridge (#252)**: seeded arms mint as claims under
  `competitor group: hyp-<H-id>`; the hypothesis store is demoted to a
  family ledger that syncs from claim settlement (no second claim
  register); a lint guard rejects any path that writes `hypotheses/`
  without minting claims.
- **Target-obstacle ladder (#234)**: obstacles resolve through a 3-rung
  target/attack-surface ladder with mechanism-family rung distinction;
  each exhausted rung mints a sibling claim (`origin:
  obstacle-alternative`, `obstacle_for` edge) into the rank pool;
  `promotion_attempts` increments on dispatch failures with a 3-strike DLQ.
- **Plan granularity gate (#241)**: dispatch refuses plans above 8 steps or
  cross-domain without fan-out — oversized plans split into sub-claims with
  `depends_on` edges and domain capability tags before execution.
- **STALLED remedy routing (#249)**: convergence STALLED verdicts route to
  the decomposition operator (mechanical flatline-breaking claim minting)
  through a remedy-exemption dispatch channel; the full
  healthy→STALLED→exempt-dispatch→mint→recovery cycle is pinned by tests.
- **Oracle method-selection split (#248)**: reproduction and replay evidence
  admissions are separate verdicts; generation-language intake pins
  `verification_method: reproduction`; replay evidence questions reroute to
  input-contract claims.
- **Event schema mandatory fields (#255)**: the `AUTO_NULL_FIELDS` envelope
  fields (duration_ms, arm, epoch, hypothesis_ref, matched_rule) are
  mechanically populated at emit time with a tick stamp; explicit nulls
  require `null_reasons`, closing the 382-null rot.
- **no_delta fingerprint wiring (#256)**: `zero_output_fingerprint.record_action`
  joins post_check and the production gate list, so a zero-output cycle
  leaves its own record.
- **Settlement ΔH live (#257)**: settlement feeds `posteriors.update_evidence`
  / `update_eliminate`, so ΔH is nonzero and visible after each settlement.
- **Silent-except ledger and gate (#275)**: every fail-open handler must
  leave one rate-limited WARN trace; the repo-wide ledger (baseline
  `silent_except_baseline.yaml`) is empty at release and lint-gated against
  re-growth.
- **Progress timeline (#282)**: `progress.txt` gains a ledger-derived
  complete timeline view — events reconstruct worker lifecycles without
  relying on hand-maintained narrative lines.

### Fixed

- **Plan-first ownership — the gate stops gating the FIRST dispatch (#239)**:
  `hooks/worker_budget_gates.check_worker_plan` no longer rejects a claim's
  first dispatch for a missing `runs/plan-C<NN>*.md` — dispatch carries intent,
  not a plan; planning is the worker's first act of execution (owner ruling on
  the #7 regression). A RE-dispatch still requires the plan reference, with
  worker-session provenance enforced through the #57 dispatch-anchor linkage,
  so an orchestrator-ghostwritten plan neither satisfies the gate nor is
  required. The contract is pinned by the `fix-239-plan-first-ownership`
  openspec change plus RED-first tests, and the worker-budget sink/gate split
  is folded into the same lane.
- **Unified negative exits — closed_by citation protocol (#233)**: every
  non-empty `closed_by` (positive or negative) must now cite a claim id and
  the cited claim must be terminal; obstacle citations require a path-scoped
  REFUTED, DEFERRED citations require `wake_condition` + `infeasible_ladder`
  (task-scoped) — violations fail closed with named INVALID_CLOSURE reasons.
  Path- vs task-scoped negative semantics are pinned in the
  `find_death_evidence` docstring and the agent three-state charter; 13
  RED-first tests added, existing completion tests re-pinned per the
  documented contract change.
- **B1o gate defects (#237)**: plan-drift detection credits in-progress
  dependency chains instead of demanding exact terminal matches; the
  verifier dispatch path is pass-through (B1o no longer blocks the red-team
  dispatch it itself requires); and maker≠checker binding is enforced with
  log-verified dispatch provenance, so a forged verification record is
  rejected.
- **Plan-repair verification window (#281)**: repair amendments are verified
  inside a bounded 3-round window with tamper-evident state, instead of an
  unbounded, unverified window.
- **Version bookkeeping (#258)**: pyproject parity with the released
  v0.1.5.post1, CHANGELOG backfill, and the plugin-manifest semver face
  contract (`0.1.5.post1` <-> `0.1.5`) restored after the patch1 release
  divergence.

## [0.1.5-patch1] - 2026-09-11

The Patch1 train — ten field-run fixes on the v0.1.5 line (released as `v0.1.5-patch1`, version `0.1.5.post1`): the android probe surface (apkid / JVM / memory-gate verdict), one XOR decompiler face, uv-unified environment operations, lane routing for task types beyond binary-RE, the Thompson rank face on the statusline, the macOS memory probe, and the adversarial-review remediation batch.

### Fixed

- **Statusline v2 assembly (#212)**: init deploys the statusline first — the hook + settings registration land before any analysis scaffold, and the two-part data plane (Python snapshot → Node render) ships with self-heal and an honest state face, so a fresh workspace shows live loop state instead of an empty segment.
- **Android apkid probe at init**: `_check_android` now emits a WARN-tier
  apkid presence item (never blocking the HARD exit-4 refusal set) and the
  post-toolchain summary prints the first-claim fingerprinting
  recommendation on android workspaces — apkid stays a TOOL the agent
  decides to run; init never executes the scanner (#209).
- **State-layered tool diagnosis (#213)**: a tool failure is diagnosed at
  the layer where it actually failed — the `toolchain.py` MCP faces name the
  register/connection layer with an agent-do repair (no "dead" verdict, no
  fallback-tool recommendation while the primary is repairable); the new
  `scripts/decision_lint.py` blocks actions that already-gathered facts
  forbid (x86_64 libidalib + python 3.14 vs the idapro install) and never
  blocks on unknowns; the ladder and its four rules are stated in
  `skills/kunglao-agent/SKILL.md`, the distilled convergence rules, and the
  init-worker doctrine.
- **Thompson rank face on the statusline (issue 218)**: the ranker's
  `rank_feeds` event now reaches the screen — the snapshot ships `rank`
  (latest run's top claim + sampled score + age/staleness) and `rank_log`
  (emit-path health bit), the renderer draws the `R:<claim> <score>` chip
  (amber when stale, red `R✖` when the emit path is broken), and the
  heartbeat tick report carries the same single-sourced values; a crashed
  `kunglao_log.emit` lands `runs/.rank-emit-fail.json` and clears on the
  next success, so the silent fail-open contract keeps the ranking result
  byte-identical while the failure stops being invisible (#218)
- **APK memory gate verdict gates formal analysis (#215)**: init probes
  `tools/static/apk_mem_gate.py` for the aligned android target and records
  the verdict (jadx-ok / targeted-jadx / smali-only / refuse / unavailable)
  into the env facts, with an explicit `unavailable` instead of a silent
  skip, and the environment section renders it; `java -version` joins the
  android check set as a CAPABILITY-tier probe (HARD when jadx is present,
  WARN otherwise) and jadx's provider requirements become
  `[dex, mem_budget_ok, jadx_bin, jvm]` — "no JVM" was a dexdc property the
  field run misread as an environment fact, so the dexdc index entries now
  say so and point at the probe; a →PROVEN transition of an
  algorithm-recovery claim (scope keywords: key schedule / crypto constant /
  state machine / algorithm verify) whose facts are all triage-grade now
  fails admission with `evidence-class` named, while `evidence_class`
  (triage / decompile / dynamic, absent = triage) joins the fact
  frontmatter as a validated extension field
- **venv probe dispatches through uv (#207)**: `check_venv_sample` runs the
  real runtime invocation — `uv run --project <skill_root> python -c
  "import yaml"` — instead of spawning a venv binary with a hand-written
  `import cryptography, yaml` list, so a lock-faithful `uv sync --locked`
  install (cryptography left the declared set) passes the blocking Phase 0
  row; failures name the layer (uv absent → install guidance; non-zero
  `uv run` → `uv sync --locked --project` repair). Stale operator copies
  cleared in the same pass: the template's `Key deps: cryptography, pyyaml`
  line and SKILL.md step 1's `python -m venv` / pip residue.
- **Decompiler face is XOR, not AND (#210)**: the toolchain gate emits ONE
  `decompiler` item per init — `supply` names the canonical winner
  (`ida-pro-vm` | `idat64` | `analyzeHeadless` | `none`) and `skipped` records
  the pre-empted siblings as informational evidence (never FAIL, never a
  second missing item); the next-action / ownership-tier / CHECK_SETS / FIXES
  registries collapse from three keys (`decompiler`/`ghidra`/`ida`) to the one
  family key `decompiler`, whose single fix string spells out the three supply
  paths (install IDA + set PATH, OR install Ghidra + GHIDRA_HOME, OR register
  the ida-pro-vm MCP); the exit-8 PendingDecision CHOICE is unchanged and the
  pure-DEX `has_native_so=False` WARN keeps its free skip.
- **Lane routing — task types beyond binary-RE (#208)**: `task_spec.yaml`
  gains `lane: malware | algorithm | protocol | web | data | app` — the
  analysis-MATERIAL contract that decides whether `bins/<sha>` is required
  at all. `lane=algorithm` initializes without a sample (uv + python +
  reference-corpora toolchain gate, lane-rendered handbook with no
  `{{sample_*}}` placeholder, no sample seed claims); `protocol` / `web` /
  `data` / `app` are routed documented stub lanes. A workspace that
  declares nothing (no lane, no task contract, no sample) is ASKED for its
  lane through the exit-8 PendingDecision channel with no default
  (`--lane` / `--resolve {"lane": ...}` re-entry); a lane-less task_spec or
  a mounted sample keeps today's malware behavior byte-for-byte
  (`RC_NO_SAMPLE` retained, `lane=malware` render byte-identical to the
  shipped goldens). The five malware-only agents
  (`pefile-signature` / `floss-filter` / `go-symbols` / `ghidra-light` /
  `kunglao-redteam`) declare `lane: malware` and are refused at dispatch
  (PreToolUse lane gate, structured REJECT naming agent + lane + routing
  fix) on any workspace declaring another lane.
- **Patch1 train review findings — rank health, lint normalization, lane
  guards, locked uv probe (#225)**: the adversarial review of the
  v0.1.5-Patch1 train reproduced ten defects; each is closed with a
  RED-first test. The rank emit-health marker now fires on the REAL writer
  failure (`kunglao_log.emit` returns success — a failed write sets the
  marker instead of clearing prior fault evidence) and the bounded tail
  read keeps a complete first line in a small day file; the statusline
  hides the rank chip rather than fabricating `0.00` from a null score;
  `decision_lint` folds case/separators (IDAPRO / ida-pro / wheel paths)
  and arch aliases (x64 ≡ amd64, aarch64 ≡ arm64), never blocks on an
  uninstall or on undecodable stdin; `toolchain` degrades an unreadable
  material dir to WARN and fails closed on an invalid lane value;
  `register_proven_gate` folds hyphenated scope spellings
  (`key-schedule` / `state-machine`); init persists the probed results to
  `evidence/tool-probes.json`, so a probed-false JVM blocks the jadx
  provider as advertised; the env probe runs `uv run --locked`, which
  keeps the lock sha unchanged across a probe run (#225).
- **darwin memory probe measures real availability (#223)**: the APK
  memory gate called `os.sysconf("SC_AVPHYS_PAGES")` — a Linux-only key
  (`ValueError: unrecognized configuration name` on macOS) — so every Mac
  silently took the 4 GB floor and jadx was blocked for every APK behind a
  constant 2.6 GB budget. The avail probe now dispatches per platform
  (windows: GlobalMemoryStatusEx, linux: sysconf — both unchanged; darwin:
  Mach `host_statistics64` VM counters via ctypes, no subprocess) and the
  budget is `0.65 x measured avail` again; a failed probe still floors but
  is no longer silent — the verdict carries
  `avail_probe: "ok" | "floor-fallback"`, the reason names the failure,
  and the marker rides the tool's stdout line into the issue 215 env fact
  so a dead probe never reads as a genuinely-4GB host.

## [0.1.5] - 2026-09-10

The oracle-integrity train: the loop now refuses to run — or to claim success —
without user-declared goals, checkable success criteria and a declared
verification method; every case settlement, score update and reward movement
became auditable; and the knowledge base, scripts tree and CI were rebuilt
around mapping-driven generation and four-leg gates.

### Added

- **Task intake asks and anchors (#191)**: init now elicits the analysis goal
  (`goal_verbatim`, verbatim), a checkable success criterion and the
  verification method (reproduction / replay evidence / static / manual) as
  first-class task_spec fields. Analysis entry and resume refuse (rc=7) while
  any anchor is missing; upgrade backfills via structured interview. Existing
  workspaces are no longer silently guessed into a loop.
- **I/O equivalence oracle (#172)**: reproduction claims require
  controlled-variable replay evidence — pairs must match byte-for-byte or the
  claim cannot converge. Missing, non-equivalent or simulator-only evidence
  fails closed at PROVEN admission.
- **Declared oracle coverage gate (#147)**: convergence now requires the
  declared oracle-coverage bit; a run can no longer dodge its primary
  questions by abstention and still claim success. Tasks that genuinely have
  no oracle declare it explicitly.
- **Phase-0 goal operationalization (#128)**: deliverables, not-done
  counterexamples and capability-probe cases are read back to the user for
  confirmation before the loop starts — the goal is operational, not prose.
- **Outcome forensics (#146)**: case settlements record HOW they were won or
  lost (evidence class, admission path, verdict), failure-analysis arming is
  fixed, and case abandonment has a protocol instead of silent drift.
- **Oracle case admission integrity (#126)**: evidence_refs resolution,
  hypothesis_ref linkage, action-signature dedup, and a load-time mutation
  requirement — oracle cases are structurally validated at load.
- **Mechanism utilization verification (#127)**: detector liveness telemetry
  plus injection trip-tests — a mechanism that never fires (or fires on
  float-equality blindness) is now visible instead of assumed-working.
- **Oracle reward channel cadence (#132)**: settlement-hook runner invocation
  replaces LLM-obedience triggering; a missing intent is a loud signal.
- **Value-currency reconciliation (#133)**: PQ coverage credit is gated on
  armed-case oracle green — closing the value-level residue where credit
  could accrue without oracle-passing work.
- **Win-rate curve aggregator (#156)**: rolling success-rate over the
  settlement stream — a belief-side counting curve over real outcomes.
- **Algorithm event log (#157)**: rank_feeds, posterior_update and
  observation events flow through the unified log, making TS, posteriors and
  reward movements auditable end to end.
- **Worker-entry lookup constitution (#145)**: agent files carry a
  front-loaded reference/tool/script lookup block and compressed rule slices
  — workers find the knowledge base from tick one (guidance, not
  enforcement).
- **Proactive environment probing (#202)**: the toolchain gate now
  resolves the environment itself — ownership tiers (agent-do / human-only
  / lane-conditional) on every check, the decompiler face branches on the
  declared lane (ida-pro-vm MCP reachability for MCP tasks — no local IDA
  or license demanded), multi-strategy IDA discovery (Spotlight, .app
  bundle layouts, brew, known dirs) with Ghidra fallback and a user choice
  only as last resort, MCP servers auto-registered by the agent, device
  configuration (root flag, frida/gserver) attempted over adb, and uv
  deployed + enforced as the interpreter for every shipped script.
- **Init and upgrade actively ask (#203)**: init always emits the three
  anchor questions (goal, success criterion, verification method) through
  the structured exit-8 interview channel before any scaffold; answers
  round-trip into task_spec and pre-fill the completion oracle — an init
  can no longer "succeed" with blank anchors, and upgrade verifies the
  anchors on every run.

- **Typed asset-tier retrieval (#162)**: tools / templates / references are
  recalled as typed tiers, with a windowed-stalker template and echarts
  de-vendored.
- **Statusline v2 (#142)**: sparkline, entropy badge, health dots and a
  current-task chip; producer-owned data, deployed PROJECT-scoped.

### Changed

- **References tree governance (#166)**: two-population audit, three-level
  re-library, mapping-driven generators and generated two-tier indexes;
  noise documents removed and index integrity enforced by relib_audit.
- **scripts/ governance (#189)**: six merge clusters consolidated, nine
  orphan scripts removed (four-surface retirement), shared libs
  (`scripts/_boot.py`, `scripts/report_render.py`) extracted, and tool
  installation unified under the `toolchain_install` registry (unidbg as
  the first registered plan).
- **Upgrade purges legacy global hooks (#143)**: `~/.claude/settings.json`
  cleanup replaces the old warn-only posture.
- **IDA lane surface (#167, #179)**: py_eval session semantics and the
  queue-serial contract verified and documented — the MCP lane is the
  interface, session behavior is now specified.
- **Task-writing taught as a checkable oracle (#170)**: README shows the
  folk-phrasing to checkable-oracle translation with concrete RE scenarios.
- **Distillation waves (#163, #164, #165, #176, #144)**: IDA-scripting
  methodology (modern-module overlays, headless discipline, batch-analysis
  template), the debuggability enablement ladder, the 26-lesson Android-RE
  course aggregate with methodology attribution and variant inspirations,
  the anti-bot/unidbg queue (6 landed, 7 thin, 6 rejected), and the
  dynamic-observation / environment-integrity corpus.
- **CI acceleration (#184)**: xdist parallelization with tier markers,
  subprocess elimination, and release-check split into four parallel legs —
  merge gate is all four green, tier census pins the partition.

### Known limitations

- Replay evidence does not yet bind to a medium (#199): simulator-source
  replay passes are hypothesis-grade support only; device-medium binding
  lands in v0.1.6.

## [0.1.4] - 2026-09-03

### Added
- **WAIT/UNWAIT worker lifecycle (#902)**: subagents no longer occupy slots after
  delivery — they run a real spin-poll (`scripts/kunglao_wait.py`) with a
  wait-flag heartbeat; a dispatch signal re-arms them (rc 0, no timeout); a
  worker unscheduled for 90 rounds self-kills and frees its slot (rc 3/4).
  All 9 agents share the one CLI; `waiting` joins the status vocabulary and
  never jams the 3-worker capacity gate.
- **WAIT spin-lock CLI (#902)**: `kunglao_wait.py` owns the whole wait
  mechanism (heartbeat / signal consumption / self-kill) so agents hold none
  of it; env-tunable poll interval and round cap.
- **Wait-signal dispatch wiring (#902)**: dispatching to a waiting worker
  writes `runs/wait-signal-<id>.json` (single-shot, fail-open); worker_pulse
  stops flagging waiting workers as zombies; the noop breaker exempts
  fresh all-waiting fleets.
- **Adversarial challenge ledger (#909)**: `challenge_ledger.py` — grounding
  rule (no falsifier → no entry, no round cost), assertion freeze,
  5-round hard cap, append-only HMAC-chained rounds, keyed summary
  (forgery fails without the orchestrator key).
- **Adversarial signature gate (#909)**: `adversarial_gate.py` blocks
  verdict-scorer sign-off while open challenges exist / chain broken /
  summary unauthenticated / ledger truncated (monotonic register anchor).
- **Adversarial orchestrator CLI (#909)**: `adversarial_loop.py` —
  begin/challenge/rebuttal/verifier-call/status/arbitrate/verify-run;
  stalemate arbitration only after round 5; on-demand verifier summons.
- **Agent contract layer (#909)**: redteam CONFIRMED requires ≥2 named
  counter-example directions; verdict-scorer runs the adversarial gate with
  no override; workers get the rebuttal right and mechanism files join the
  BLIND list.
- **On-demand verifier summons (#909)**: a disputed falsifier command is
  re-run once by a fresh verifier (timeout-capped, finding archived) —
  never a blanket re-run of every evidence command.
- **Execution channel in the event log (#699)**: every `kunglao_log` row
  carries `channel` (from `KUNGLAO_CHANNEL`, default `local`); explicit
  kwarg wins for endpoint-specific stamping.
- **Execution-surface digest summary (#699)**: digest sec_h reports
  per-channel event counts; legacy rows aggregate under `local`.
- feat(#919): 定位表述对齐 — malware-only 门面改写为逆向工程专家身份（README/plugin.json/SKILL 触发词）+ block_malware_exec ask 式开关（host_exec_protection 决策落账 env-manifest）

### Fixed
- **Toolchain probes execute for real (#697)**: `_which_items` runs the
  tool's `verify_cmd` (fail-open, 10 s) — dead symlinks, 0-byte binaries and
  missing shared libraries now WARN at free-time init with the real cause,
  instead of PASSing on `which` and failing at paid-time dispatch.
- **Workspace resolution single source (#865)**: the three hooks-side
  resolve-workspace helper copies (dispatch_gate / env_check_gate /
  recall_inject) delegate to one manifest-aware helper — the two copies that
  hardcoded malware-analysis workspace name no longer bypass env-manifest
  layout overrides.
## [0.1.3] - 2026-08-25

### Round 6 — Deployment Inversion, Agent Governance & Web-Lane Depth (2026-08-27)

**Deployment-model inversion (#783)**

- Workspace self-containment: init materializes the deployment manifest into `<workspace>/.claude/` (hooks + subagents + scaffold closure, sha256-guarded); registrations bind to those LOCAL copies with the workspace as project root
- Upgrade overwrites drifted copies with forensic backups (`runs/deploy-backup-*`) and prunes unknown scaffolding only under double-confirm
- Pre-inversion workspaces keep byte-identical behavior; inversion activates when copies exist

**Agent definition governance (#790)**

- Zero tracker refs / dated narration; English-only prose (functional CJK trigger keywords kept as machine data)
- Plan-to-execute + Status reporting contracts on every definition (role-specific on specialists)
- Capability/tooling matrix authority (docs/agent-tooling-matrix.md): dangerous analysis families explicitly denied per role; Skill default-off except worker/redteam
- kunglao-redteam dynamic tools unlocked per ruling with WHEN-rules: x64dbg Windows-native targets only, frida native cross-platform and never in the web lane, escalate after static+file-level checks fail, terminate lifecycle

**Web-lane depth**

- JSVMP three-feature triage (`scripts/jsvmp_triage.py`): mechanically flags bytecode-VM bundles (big consumed array + dispatch switch + semantic-free handlers) so AST recovery stops early; full trace/replay pipeline tracked for v0.2

### Round 5 — Closeout Waves A–L (live-run root causes, 2026-08-26/27)

**Fixed**
- hook delivery chain (#752): `canonical_install_root()` — any install dir
  under `~/.claude/skills/` is durable and self-hosts its hook commands
  (dev/renamed installs no longer rewire to the stale 0.1.2 canonical);
  selfcheck re-derives its shape expectation independently (lying-caller
  FAIL); `install_reference.py` scavenger (mixed-state rewire → 0 stale
  references); upgrade scans workspace framework files for foreign install
  references.
- upgrade execution safety (#753): pre-migration git anchor (dirty → RC=6
  refuse; no .git → init + pre-upgrade commit; post-upgrade state commit —
  `git revert HEAD` returns to anchor); structured `[event]` stderr stream
  (8 nodes — last line before a kill is the death site); /reload-plugins
  hint (upgrade + init); tail atomicity (summary unemitted → RC_INCOMPLETE=7,
  never a silent RC_OK).
- toolchain misjudgment (#756): `_probe_native_so` reads the APK central
  directory (zipfile) instead of the first 4KB (live-run sample with 60
  lib/*.so now correctly True); has_native_so wiring pinned; decompiler
  FAIL text treats Ghidra and IDA as equals.
- env_check modernization (#757): type/channel-aware checks (android probes
  no vmware; web omits vm/ghidra rows entirely); MCP registration check
  (web → camoufox-reverse); blocking vs degraded FAIL tiers (T3-restricted
  enters the loop; env_check_gate third check fail-open); runtime channel
  derivation for legacy workspaces; channel=mcp first-class backend
  (web's dynamic face is the browser, not a command channel);
  KUNGLAO_VM_HOST consumption narrowed to the vmr backend.
- deploy-surface parity (#755): upgrade now refreshes what init deploys —
  agents re-copy (md5-guarded), .mcp.json/env-ledger/toolchain-face
  backfill, uv sync (python 3.11 pinned via .python-version), install
  staleness detection; migration registry entry 0.1.4.
- runtime version + template lifecycle (#758): .python-version 3.11 (CI
  parity); drift WARN in env_check/upgrade; CLAUDE.md three-segment frame
  markers; collect-and-merge upgrade (needful/custom sections byte-preserved,
  frame re-rendered); stamp refresh gated on frame currency (no new stamp
  over stale prose).
- sys.path pollution (#770): stray collection-time inserts routed through
  the #671 hygiene authority; bare imports resolve to the real module.

**Added**
- heartbeat autonomy (#754, absorbs #616): durable /loop cron
  (`loop_scheduler.py` writes `<ws>/.claude/scheduled_tasks.json` — survives
  sessions; init self-writes, #593 red line preserved: registration is not a
  faked tick); tick-continuity liveness (≥2 ticks at ≤2×interval — the
  35-min single-tick blind window is closed); --verify mounted at the
  analysis entry alongside the stale gate.
- knowledge-sedimentation loop (#762): rollup mechanically triggered from
  heartbeat_tick claim-terminal detection; Stop gate consumes notes-due
  (EXIT_NOTES_DUE lists owed claims); worker contract mandates a durable
  note per finished claim (plan_vs_actual deviations / bonus finds /
  hypothesis rewrites — telemetry vs knowledge now layered); K3 wired via
  #759.
- orchestrator cognition (#759): THINK seat — waiting ticks produce
  `runs/.think-<ts>.md` (patterns/hypotheses/value; action_taken never
  EMPTY); value function (`runs/value-weights.yaml` sanctioned channel —
  one user ruling reorders claims persistently); proactive triggers
  (stall ≥3 → suggested_searches seeds); K3: note superseding a hypothesis
  migrates it + emits + lists affected claims.
- web knowledge layer (#761): web-risk-control.md (signal taxonomy /
  adversarial decision tree with headless→emulation→headfull escalation /
  stack fingerprints / locate-by-trigger loop) + web-crawler-engineering.md;
  sequentialthinking contract as single source (worker complex reasoning +
  redteam attack-path enumeration); planning state machine + three
  mechanical replan triggers (revision-N audit trail); recall feedback loop
  (recall_useful → dictionary demotion suggestions) + joint query; LEARN
  ladder two-tier internal→WebSearch with URL+date evidence discipline.
- web JS semantic index (#751): js:semantic-query / js:call-graph tags;
  gitnexus-query dual-domain produces; quickref index step; route fixtures;
  web_gitnexus_demo.py (real webcrack transform + gitnexus analyze +
  buildSignature chain capture).
- dispatch tool face (#760): tools= prefix mechanically validated against
  agent allowedTools + §1c write floor (REJECT); TRY ladder boundary —
  capability mismatch goes straight to ESCALATE (IDA py_eval as shell is a
  forbidden stopgap); macos labs type (Mach-O, WARN-only);
  agents/web-re-worker.md — five-step signature localization × camoufox
  debug surfaces, headless-first + instrumentation-as-first-class rulings
  encoded, dual precedence with pefile-signature.
- blind redo (#772): verifier-divergence feedback reaches the re-dispatch
  prompt as GAP only (where it diverged, never the verifier's derived
  answer) — REDO slice in dispatch_context, symmetric to #527's BLIND;
  leak heuristic WARN in dispatch_gate.


### Round 1 — Unattended Runtime & Long-Horizon Defects (priority per user)

**Added**
- worker status contract (#607): unknown statuses (planning/preflight) count
  ACTIVE — invisible workers reach the stuck list and the #595 event; stuck
  workers' IN_PROGRESS claims reopen → OPEN (the loop's first machine path
  out of IN_PROGRESS); backtrack_gate delegates to the canonical parser.
- drift detection (#612): detect_drift() — stuck + empty evidence → advisory
  events (runs/.drift-events.jsonl); production had 3 incidents with 0%
  mechanical detection.
- monitor wiring (#620 Gap C): heartbeat_tick runs the orphan monitor every
  tick (#88 advisory frozen — rc never weighs).
- top-1 REJECT ledger (#603): runs/ gate-rejection sidecar + kunglao_resume
  consumer; retry-counter firewall pinned (REJECT never trips the #604 breaker).
- init marker robustness (#625): .kunglao-init.json is the PRIMARY
  completeness truth (survives YAML rewrites); YAML comment = legacy fallback.
- orchestrator Bash guard (#608): PreToolUse/Bash WARN on analysis binaries
  outside .wt-* worktrees (maker-checker, target-based #532-style) + durable
  event; registered in all four hook tables.

**Fixed**
- liveness single-source (#597): liveness_policy.py — 10+ _MINUTES constants
  unified (values unchanged); drift-guard test blocks bare assignments.
- TTL expiry observability (#613): one-shot .hook-slept.json + stderr WARN.
- tick rc surfacing (#617): heartbeat_rc reaches the summary line; ALERT
  banner; alert/first_failure persisted (truncation-immune).
- verify truthfulness (#609): --verify fails when registered-but-not-ticking
  (last_tick_ts staleness, fail-closed).
- prompt command ref (#611): /loop step-3 references the real --json
  invocation.
- plain-text crash (#610): priority_ratio default output iterates typed
  actions (was AttributeError on every non---json run).

### Round 2 — Init Handoff, Contracts & Intake

**Added**
- init mechanical handoff (#593 #598): init emits the REAL /loop prompt body
  (via the build_prompt emitter) + exact --verify/--tier commands — both
  by-design red lines PRESERVED (loop_registered never faked by init; hooks
  stay dormant until Phase-0 arm).
- intake preflight (#588 #590): quick_presence() PRESENCE-tier banner in
  O(seconds) before step-0; preconditions decision group (context-only).
- notes-due queue + completion reader (#628): rollup Step 2.5 queues terminal
  claims lacking a durable note; nothing auto-writes (judge-then-revise).
- closure wiring (#629): feedback.check_stale runs every tick (#88 advisory).
- renew audit (#619): action=renew event (was_expired/expiry_gap_s) into
  kunglao_log.
- REJECT observability (#624): env_check_gate REJECTs leave a persistent
  trail (both paths).

**Fixed**
- priority inputs (#594 #596): per-claim depends_on feeds the graph when
  claim_deps is empty; register PROVEN claims form the terminal set when
  _INDEX has no rows — fresh workspaces regain ranking gradient.
- done-requires-artifacts (#550): bare done is a violation, full stop (user
  ruling 2026-08-25: no legacy path) — the C-400 hole closed at W-15.
- tool-first honesty (#630): marker must name the MATCHED tool (or
  none+reasoning); post-side verify_tool_catalog resolves cited names.
- gate numbering (#563): QUICK_GATES + --quick stable selector;
  release_check_selfcheck fails loudly on stale workflow gate ids.
- two-settings-levels doc (#589): README Internals section derived from
  HOOK_DEPLOYMENT_TARGETS (registry named; HOME exclusion stated).

### Hygiene (ponytail, adjudicated)

- PendingDecisionList → function pair (#582); Classification → NamedTuple
  view (#581); ledger writer → stdlib WatchedFileHandler, format
  byte-identical (#584); the 8 kunglao-* entries share _entry.run (#585,
  limited wave — the 89-file sweep defers to v0.2).
- Closed as refuted by code facts: #578 #579 #583 (dead-code claims whose
  cited targets have live callers / don't exist); #620 Gap B wontfix (hash
  measures change; drift measures stagnation).
- #580 (StrEnum) deferred to v0.2: blocked on the Python 3.10 floor.

### Policy Decisions

- #550: no legacy-compat for bare done (user ruling 2026-08-25).
- #593/#598: init NEVER self-activates (both by-design red lines preserved;
  mechanical handoff instead — adjudication (b)).

### Round 3 — Post-Release Follow-ups (v0.1.3 milestone review)

**Added**
- anomaly detection layer (#663): `scripts/anomaly_detector.py` —
  BaselineCorpus dataclass, score_fact (lexical-only when no claim
  context), scan_anomalies (full 3-dim max per design.md D1), check_fact_anomaly
  single-fact consumer, _load_baseline (RE-library refs + 2 future
  sources, fail-open per design.md D5), CLI. `scripts/convergence_check.py`
  gains `ANOMALY_DETECTED` DRAIN event between GLOBAL_CONTRADICTION and
  DRAIN_CLEAN (per design.md D4) — anomalies surface as `BLOCKED` with
  fact_id + score + top_dimension. `scripts/lint_facts.py` schema bump:
  `VALID_BOUNDARY_TYPE` + `EMPTY_GATE_TYPES` add `'anomaly'`; `ACTIVE_SCHEMA_REV`
  1 → 2 (additive per design.md D3); template + drift test bumped in lockstep.
- references/orchestration/anomaly-baseline.md: baseline corpus sourcing (RE-library refs +
  prior samples + operator `baseline_corpus:` config), fail-open semantics
  per design.md D5, operator tuning knobs (`anomaly_threshold` in
  `analysis_state.txt`), maker-checker boundary (design.md D8 — anomaly is
  observation, not verdict demotion; co-resident note via
  `_write_anomaly_note` for analyst review).
- tests/test_anomaly_detector.py: 9 RED → GREEN cases (RED1-RED6 unit,
  RED7 convergence_check integration, RED8 claim_migrator invariant,
  RED9 schema bump). Schema bump consistency for
  tests/test_fact_schema_rev_536.py and templates/fact-frontmatter.md.
- hypothesis seed layer (#662): `scripts/hypothesis_seeder.py` — mechanical
  idempotent PQ scaffold seeder (every task_spec primary_question gets an
  open `H-NNN` with `pq:<qid>` body marker, `candidates: []`,
  `claim_id: C-PENDING`; marker lives in the body because HypothesisStore
  rewrites drop unknown frontmatter keys — design D2). Wired into
  `digest_build.build_digest` before sec_g (fail-open): seeding is
  mechanically enforced at EVERY cold start, closing the "LLM must
  remember to seed" gap. `scripts/convergence_check.py` DRAIN gains
  `OPEN_HYPOTHESIS_AT_CLOSE` between NOTE_LAYER_GAP and
  DISCOVERY_UNCONSUMED (#443 additive) — unadjudicated competing
  explanations at delivery BLOCK convergence pending refute/supersede
  (#528 terminal paths); decide() output gains open_hypotheses +
  open_hypothesis_count (dict shape, mirrors anomalies).
- tests/test_hypothesis_seeder.py: 8 RED → GREEN cases (RED1-RED4 seeder
  unit, RED5 digest seed-then-list integration, RED6/RED7 convergence DRAIN
  gate, RED8 scaffold shape). Fold-in cleanup: openspec change
  issue-663-anomaly-detection archived post-#666-merge.
- intent-aware strategic stopping (#664): `scripts/completion_gate.py`
  gains exit code 4 (`INTENT_UNMATCHED`) — at the would-be-PASS point
  (items closed, defers signed), the gate re-extracts content anchors
  from `task_text` via #54 F1's `_extract_anchors` and verifies each
  appears in some `task_spec.yaml` primary_question id or question text.
  ≥1 unmatched anchor → exit 4 with the unmatched anchors named in the
  reason. Precedence 3 > 2 > 1 > 4 > 0 (intent check fires only at the
  would-be-PASS point — item-level defects and unsigned defers strictly
  outrank it; design.md D1). All paths fail-open (D4): no `workspace_path`,
  no `task_spec.yaml`, malformed YAML, empty PQs, zero anchors, anchor-
  module import failure → check skipped, oracle verdict unchanged. CLI
  verdict map gains `4: "INTENT_UNMATCHED"`; `hooks/completion_gate.py`
  docstring exit-code table gains the 4 row (D5 — shim logic already
  blocks on every non-zero exit, so no propagation change). Two new
  helpers: `_pq_coverage_text(task_spec)` schema-tolerant corpus builder
  (handles canonical `{id, q}`, legacy one-key `{Q1: text}`, plain-string
  items, top-level mapping) and `_intent_unmatched(oracle, task_text)`.
- tests/test_intent_aware_completion.py: 8 RED -> GREEN cases (RED1
  unmatched-anchor returns 4 + names anchors, RED2 covered anchors ->
  PASS unchanged, RED3 no workspace_path -> skip, RED4 no/malformed/
  empty-PQ task_spec -> skip + no crash, RED5 unresolved items outrank
  intent, RED6 CLI JSON verdict label).
- apkid pre-scan at android intake (#669): `scripts/apkid_scanner.py`
  (NEW) - T1-second YARA-based fingerprint scan before jadx dispatch.
  Wraps `apkid scan --json <apk>`, writes `evidence/` APKiD JSON with the
  schema `{tool, version, target, scanned_at, findings,
  summary{packer,compiler,obfuscator,anti_vm,anti_debug,total},
  status, reason}`. Fail-open on every layer: missing binary ->
  `status:unavailable`, non-APK input -> `status:error` (no crash).
  `scripts/toolchain.py` FIXES + `_STATIC_NEXT_ACTIONS` gain `apkid`
  (FIXES line is the FIRST tool entry to embed its upstream URL inline
  - `https://github.com/rednaga/APKiD` - addressing the user's "agents
  have to search for tool addresses" feedback). `scripts/hypothesis_seeder.py`
  gains `seed_apkid_candidates(ws)`: the "system optimum" wire per
  the user's directive - apkid output feeds the EXISTING hypothesis
  pipeline (pq-family competitor groups get `apkid:<category>:<rule>`
  candidates appended when their PQ id/question matches packer /
  compiler / obfuscator / anti-debug / anti-vm tokens), not a parallel
  pipe. Idempotent, fail-open. `scripts/kunglao_init.py` android flow
  Phase 0 invokes the scanner after target alignment, before #670's
  apk_mem_gate.
- tests/test_apkid_scanner.py: 7 RED -> GREEN cases (RED1 happy-path
  parse + summary rollup, RED2 missing-binary -> unavailable, RED3
  non-APK -> error, RED4 schema shape always populated, RED5 toolchain
  registers apkid, RED6 hypothesis_seeder appends candidates,
  RED6b no apkid file -> noop).
- memory-gated jadx dispatch (#670): `tools/static/apk_mem_gate.py` (NEW)
  - T1 memory-aware estimator. Calibrated against a single data point
  (395MB APK / 12GB heap / ~10h GC-thrashed completion): `est =
  max(4GB, 50 * dex_bytes_total)`, `budget = 0.65 * avail_gb`. Verdict
  selects dispatch path: `jadx-ok` (budget >= 1.5*est), `targeted-jadx`
  (est <= budget < 1.5*est -> baksmali xref + per-class jadx), `smali-only`
  (budget < est -> baksmali + smali semantic), `refuse` (JAR target -
  pure Java has no smali fallback; analysis cannot proceed). Writes
  `evidence/apk_mem_gate.json` ALWAYS (fail-open, operator audit). Stdlib
  memory detection: ctypes GlobalMemoryStatusEx (Windows) / sysconf
  (POSIX) with 4GB fallback on failure. Operator escape hatch via
  `analysis_state.txt` (`apk_mem_override=jadx|baksmali|refuse`).
  Calibration basis string travels in JSON per #54 numeric-fidelity.
- `tools/static/baksmali_index.py` (NEW) - replaces gitnexus's role for
  DEX (gitnexus is Java-only). Calls `baksmali list --format json` for
  class enumeration + per-class `baksmali xref` for call graphs.
  Emits `evidence/smali_index.json` in gitnexus-shape compat
  (`{tool, version, target, classes:[{name, methods:[{name, signature,
  xrefs:{calls, called_by}}]}], scanned_at}`) so downstream consumers
  (#663 anomaly, #662 hypothesis) don't branch on tool identity. The
  "system optimum" wire per user's "思考当前体系怎么最优的发挥作用"
  directive.
- `scripts/toolchain.py`: FIXES + `_STATIC_NEXT_ACTIONS` gain `baksmali`
  (URL `https://github.com/baksmali/smali/releases` embedded inline -
  second tool entry after #669 apkid to carry upstream URL; addresses
  user's "agents have to search for tool addresses" feedback).
- `scripts/convergence_check.py`: `Event` enum gains `JADX_INFEASIBLE`
  (intake-level, NOT in DRAIN - the REFUSE verdict aborts intake BEFORE
  convergence starts; name exists for observability consistency).
- tests/test_apk_mem_gate.py: 9 RED -> GREEN cases (RED1 small APK +
  9.5GB avail -> jadx-ok, RED2 large APK + 1GB avail -> smali-only,
  RED3 90MB APK + 7.5GB avail -> targeted-jadx, RED4 JAR -> refuse
  regardless of budget, RED5 dex_bytes_total = sum of dex sizes not zip
  overhead, RED6 avail_gb fallback on detection failure, RED7
  calibration_basis always populated, RED8 evidence JSON written even
  on REFUSE, RED8b operator override apk_mem_override=jadx).
- tests/test_baksmali_index.py: 4 RED -> GREEN cases (RED1 baksmali
  missing -> noop + warning, RED2 schema shape, RED3 gitnexus-shape
  compat, RED4 per-class xref fail-open).
- Windows GBK subprocess fix (#672, redo of PR #683 on the post-#685
  base): tests/test_completion_gate.py's three CLI-spawning subprocess
  calls gain `encoding="utf-8", errors="replace"` — the GBK default
  codec on Windows crashed `capture_output=True, text=True` on the
  em-dash in completion-gate reason strings (the #317 canonical
  safe-default, already the pattern in test_env_check.py:108).
- CI release-check restoration (dev branch red since #661; 10 root-cause
  classes fixed in one pass):
  1. kunglao-init.py `from _entry import run` shadowed the module's own
     business run(ws, force=...) -> alias _entry_run (#660 dispatcher
     regression; ~180 cascade failures across init/toolchain/target tests).
  2. hook_activation.register_hooks missed the orchestrator_tool_guard.py
     writer call while the registry + self-check expected it (#608 landing
     gap) -> PreToolUse/Bash entry now written.
  3. decide() frozen anchor re-pinned at 619ebd3 after the intentional
     #662/#663/#670 semantics additions (31 cases;
     tests/decide_anchor_619ebd3.json machine-generated; c5cb1ae anchor
     recoverable from history).
  4. Event vocabulary pin gains STUCK_WORKERS_PRESENT (#595),
     OPEN_HYPOTHESIS_AT_CLOSE (#662), ANOMALY_DETECTED (#663),
     JADX_INFEASIBLE (#670).
  5. release-manifest.yaml declares the #670 tools (apk_mem_gate.py,
     baksmali_index.py) + both gain the #317 UTF-8 stdout guard.
  6. EMIT_ACTIONS gains apkid_candidates/hypothesis_seed (#662/#669),
     reject (#233 env gate face), renew (#619 TTL face).
  7. scripts/README.md catalogs _entry/anomaly_detector/apkid_scanner/
     hypothesis_seeder; references/_INDEX.md + _INDEX.yaml gain
     anomaly-baseline.md + mechanisms.md; ext index regenerated.
  8. Stale test pins brought to current contracts: wire-up entries 10->11
     + registry set + env_check fixture + heartbeat REGISTRY tuple +
     worker_budget status_defs import + hooks/lib_kunglao MECHANISMS
     metadata (#446) + _entry.py docstring discipline + dedup_319
     scanner exemption + digest_sec_g premise (no-PQ workspace) +
     proven_backstop module-family scan + suite_health golden mtime
     refresh (#595 stuck-scan determinism doctrine).
  9. v012/exit4 replays use sys.executable (the #457 hard pin
     /usr/local/bin/python3.11 broke the 3.10 job with PermissionError).
  10. worker_budget.py shim: order-robust path bootstrap (moves hooks/
     dir to sys.path FRONT — the conditional insert left scripts/
     winning and lib_kunglao.scan_active_workers unresolvable
     standalone) + explicit _claim_statuses re-export (underscore names
     skip star-import) + scripts/kunglao_export.classify platform-stable
     (as_posix + absolute paths skip the scratch-zone check — the CI
     /tmp misclassification).

### Round 4 — Android capability-provider registry (#692, batch card 8)

**Added**
- tools/_INDEX.yaml capability-provider annotations (#692 WP1): opt-in
  `produces/requires/cost_hint/quality/provider` block structurally linted
  by tools/validate_index.py (closed requires vocabulary; per-capability
  quality map); new provider entries jadx-decompile, baksmali-xref,
  apkid-prescan, gitnexus-query register the D0 capability x provider
  matrix; tool_search count pins updated deliberately (33 entries).
- tools/static/dexdc_scanner.py (#692 WP2): dex-decompiler provider wrapper
  (PyO3 wheel `import dex_decompiler` first, `dex-decompile` CLI fallback)
  emitting evidence/dexdc_index.json (gitnexus-shape #670 wire) +
  evidence/dexdc_taint.json (IssueReport face); toolchain FIXES["dexdc"]
  ToolMeta + NextAction (#680 pattern); release-manifest declared.
- scripts/route_capability.py provider selection (#692 WP3):
  select_providers ranks providers quality->cost from workspace state
  (mem-gate verdict demoted to a jadx provider precondition);
  scripts/provider_health.py fail-open runtime failure memory flips
  preference next round; --capability direct-query CLI.
- dispatch context providers block (#692 WP4): build_dispatch_context
  carries the ranked provider list + constraints (optional key, #527
  backward compat) — the worker holds in-flight degradation authority.
- taint seeds + wiring (#692 WP5):
  references/re-library/android/emulation/android-fingerprint-seeds.yaml (extensible
  fingerprint-API seed table, yara-rules lifecycle);
  hypothesis_seeder.seed_taint_candidates + anomaly_detector.observe_taint;
  EMIT_ACTIONS "taint_candidates".
- deobf composition prior (#692 WP6): apkid obfuscator tag raises the
  string-decrypt/dex-rewrite prior via route capability_suggestions — no
  fixed deobf stage sequence exists.
- gitnexus semantic_query (#692 WP7): android:semantic-query declared with
  the lazy-index precondition (marker evidence/gitnexus_index.json; the
  selection pass never builds the index).

## [0.1.2] - 2026-08-23

### Added
- workspace CLAUDE.md template — progressive disclosure (37-line core + 9 pointers) + 6 carrier memory contract + loop mandatory block (#535)
- Version stamp system — kunglao_template_version three-carrier stamp + fact schema_rev + upgrade detection (#536)
- Workspace carrier contracts — eager scaffold 9 carriers + .workspace-manifest.json + _INDEX unified schema + scratch/ free-zone (#538)
- Skill package contract text fix — SKILL.md:112 contradiction rewrite + global rules channel dispatch (#537)
- Enforcement persistence — SessionStart re-arming + always_arm() + liveness predicate split + Stop gate always armed + MCP matcher (#533)
- Observability lifeline — init full-path log + .init-report.json + 19 silent modules wired (#534)
- Rollup write-loop automation — claim terminal state triggers lessons/outcome writes (#524)
- Lessons nursery two-stage lifecycle — draft → active + trigger_precision gate (#525)
- Lessons utility telemetry + deprecate governance — CBM quartet + tombstone (#526)
- Dispatch context block mechanization — worker channel injection + verifier BLIND hard exclusion (#527)
- Hypothesis persistence + restart rehydration — hypotheses/ + digest sec_g + state_anchor structured pointer (#528)
- Strategy convergence four metrics — regret / cost-to-slope / P(faster|hit) / competence (#529)
- Workspace export tool — zone-based routing (contract carriers / evidence / scratch) + manifest + verify (#540)
- v0.1.2 milestone audit four-piece set — white-box + black-box + log + regression (#539)

### Changed
- Tool-search three sources — mcp_probe enumeration + dispatch acceptance + artifact→evidence e2e (#515)
- Mechanism registry + retirement precedent (#446)
- Quick fixes baseline test failures (#457)

### Fixed
- Init deployment: .claude/settings.json deadlock (hooks always skip), agents zero-deployment, .mcp.json empty scaffold (#478)
- Deployment coverage: pkg_detect + INSTALL_PLANS 5→17 full coverage (#477)
- Environment drift detection + bounded repair ladder (#475)
- Toolchain probe upgrade to capability (#474)
- Hook chain final gates: task-oracle registration + fingerprint table (#473)

### Changed (coverage policy alignment, #564)

- **Policy decision**: coverage stays as **OBSERVATION**, not a
  release gate — `#463` 4-gate quality framework is reaffirmed and
  `pytest.ini`, `pyproject.toml`, and `.github/workflows/release-check.yml`
  are explicitly aligned on that stance. The buffered floor asserted
  inside `tests/test_coverage_floor_520.py` (FLOOR=60, target 75)
  remains as a normal pytest assertion, **not** via `--cov-fail-under`,
  so the `#463` config comment stays literally true while `#520` ships
  its ratchet.
- `tests/test_coverage_policy_564.py` — drift guard: enforces
  (a) no `--cov-fail-under` anywhere in `pytest.ini`,
      `release-check.yml`, `pyproject.toml`, or `ci.yml`;
  (b) every policy truth source (pytest.ini / release-check.yml /
      pyproject.toml / test_coverage_floor_520.py) carries an
      `OBSERVATION` marker, so a future edit that flips only one file
      fails the integration test. Without this guard the four
      sources could drift silently; with it the choice is conscious
      or loud.
- `pyproject.toml` dev-deps comment `#463` block updated to spell
  "observation" so the three truth sources share one word.

### Added (hypothesis persistence + restart re-hydration, #528)

- `scripts/hypothesis_store.py` — the hypothesis layer carrier over
  `hypotheses/` (`H-*.md`: id / claim_id / competitor group / candidates /
  status): parse + strict state machine open -> refuted (requires
  `refuting_fact_id`) | superseded (requires `superseded_by`), terminal
  states never reopen, `open -> open` idempotent for cold-start rehydrate;
  unparseable files are skipped so a corrupt hypothesis never blocks a
  reader
- digest `## sec_g — open hypotheses` (scripts/digest_build.py): the
  cold-start digest lists OPEN hypothesis pointers only (never the
  motivation body, capped rows, never reads notes/); absent when there
  are none — pre-#528 workspaces keep the exact six-section digest; the
  section build is fail-open (a hypotheses-layer crash degrades the
  digest to six sections, it never blocks cold start)
- cold start is now the 9-file read: `runs/digest.md` joins
  references/contracts/cold-start-contract.md as file 9, read via the
  kunglao-resume read-only face
- state_anchor `hyps=` segment (hooks/state_anchor.py): structured
  open-hypothesis pointers inside the existing 500-char anti-narrative
  anchor; `build_anchor_payload()` exposes them as
  `[{"claim_id", "hyp_id"}]` dicts
- resume brief (#466 face) surfaces `runs/digest.md` data-age row + a
  `hypotheses` block (open_count + pointers) — read-only, fail-open
- `scripts/notes_writer.py` — notes/ result-layer writer with the
  supersedes-chain contract: a same-claim correction MUST declare
  `supersedes: <prior-id>`, the prior note is never modified, a
  correction is always written verify-status: pending (never inherits
  the old stamp), and a pointer at a nonexistent note is rejected
- write_guard (#532 note leg) gains Leg 3: the note post-image is
  adjudicated against the chain contract on every Write/Edit — a
  chainless same-claim correction (the AES->ChaCha20 silent-overwrite
  shape), a fake chain pointer, or an inherited stamp is BLOCKED
- hypotheses/ README stub (kunglao-init CARRIER_READMES) updated from
  "#528 owns the real writer" to the landed writer + state machine;
  docs/workspace-manifest.md hypotheses/ row now names
  hypothesis_store.py, digest sec_g, and the state_anchor segment

### Added (environment drift detection + bounded repair L1, #475)

- env-state single source of truth: the `runs/` env-state snapshot
  (`per capability: {status, last_probe_ts, detail}, written_by, ts`),
  written by `scripts/env_state_probe.py` — liveness-subset probes only
  (TCP/adb-forward/port reachability; capability trials never run on the
  periodic path, #474 contract)
- heartbeat_tick step 8: the env probe is bound to the tick — the only
  mechanically-enforced periodic (#475 design argument) — so env freshness
  is guaranteed by construction, not by a new timer; probe failure never
  fails the tick
- worker_budget `check_env_fresh` dispatch gate (pure file read, <5ms):
  missing env-state FAIL_OPEN + hint; explicit FAIL ∩ the dispatch's
  tier/tools REJECT with L1 repair guidance; entries older than 2×TTL
  (60 min) REJECT with the self-heal hint "run one heartbeat_tick"
- kunglao-monitor `env_drift` advisory field (OK/DRIFT/NO_DATA + drifted
  capability list) — #88 contract preserved: advisory only, never gates a
  tick; tick-output.json gains the optional `env_drift` property (required
  set unchanged)
- `scripts/env_repair_l1.py`: bounded deterministic L1 repair
  (adb-reconnect / vm-rediscover / mcp-rehandshake) — idempotent, safe
  no-op without substrate, rewrites env-state on success; L2/L3 out of scope
- tool_error_policy wiring (#309 debt paid): worker_budget post_check now
  counts per-tool consecutive failures (runs/tool-errors.json) and applies
  the WARN=3/DISABLE=5 hysteresis — warn → stderr advisory,
  disable_escalate → escalation + env-state capability marked failed;
  consumer count 0 → 1 (mechanical)

### Changed (probe capability tiers, #474)

- toolchain probes now carry an explicit probe tier — `presence`
  (file/registry), `liveness` (side-effect-free handshake: TCP, adb
  forward + recv, raw JDWP), `capability` (real trial run) — exposed as a
  per-item `probe` field in `--json` output (scripts/toolchain.py)
- decompiler check is honestly three-state: a registered ghidra/ida-pro-vm
  MCP name or a present CLI binary is now WARN "capability unverified"
  (previously a fake PASS satisfying the HARD init gate on registry
  evidence alone — a Python probe cannot reach into the MCP session);
  PASS requires the analyzeHeadless import trial, available only under the
  new `--capability` flag / `check(..., caps=True)` (minutes-long, init/
  on-demand only; the default path runs presence+liveness only)
- new android `jdwp_debug` WARN informational check (optional capability, 2026-08-19 user ruling): `adb jdwp` pid discovery +
  `adb forward tcp:8700 jdwp:<pid>` + the raw 14-byte JDWP-Handshake echo
  (never `jdb -attach` — attach holds/resumes the target); jdb enters the
  android matrix docs (CLAUDE.md golden) as the interactive driver



### Fixed (platform de-hardcoding, #409)

- analyzeHeadless path is now platform-correct in scripts/toolchain.py
  (windows/linux/android manifests) and scripts/env_check.py: Windows
  resolves `support/analyzeHeadless.bat`, macOS/Linux resolve
  `support/analyzeHeadless` (no extension) — the previous hardcoded .bat
  constant made the probe always False on POSIX (observed on macOS with
  GHIDRA_HOME set), so Ghidra was never detected there. New shared resolver
  `scripts/platform_paths.py` (#409)
- venv python in scripts/env_check.py check ⑤ now probes the SKILL-root
  venv (`uv run --project <skill_root>` is authoritative, #389) resolved by
  sys.platform — `Scripts/python.exe` on Windows, `bin/python` on POSIX —
  instead of the workspace `ws/.venv/Scripts/python.exe` Windows layout that
  always FAILed on macOS (#409)

### Fixed (kunglao-init exit-code semantics, #414)

- kunglao-init exit paths audited against the documented RC constants
  (0/1/2/3/4/5) and pinned by a per-mode RC matrix test: argparse usage errors
  no longer exit 2 (which collided with RC_FATAL_VERIFY) — normalized to the
  documented generic RC_ERROR=1; the template-defect cleanup path now removes
  exactly this run's scaffold entries (it previously passed no created
  manifest, so nothing was cleaned and this-run artifacts were mislabelled
  "pre-existing"); the misleading "existing content is always preserved"
  comments now state that cleanup removes only this run's artifacts while
  pre-existing content is never deleted. SKILL.md / kunglao-init-worker /
  README branch on the documented RCs, including the previously-undocumented
  exit 3 (agent-teams flag reject) (#414)


### Added (subcommand UX + guided entry, #413)

- The plugin moved to the official `skills/` subdirectory layout (#413).
- `/kunglao-agent:init` skill — workspace initialization flow, argument-hint `<workspace> [--type windows|linux|android]` (#413).
- `/kunglao-agent:analysis` skill — convergence-loop entry, argument-hint `<workspace>` (#413).
- `/kunglao-agent:help` skill — subcommand usage list (#413).
- The full convergence contract moved to `skills/kunglao-agent/SKILL.md` (#413).
- The root `SKILL.md` is now a thin command router (#413).
- `/kunglao-agent` with no arguments prints a subcommand menu and WAITS — never silently runs (#413).
- An unknown subcommand prints the menu plus `unknown: <x>` (#413).
- `argument-hint` frontmatter on every skill, shown at autocomplete (#413).
- README gained a Command Reference table covering all four commands (#413).
- Contract tests for the subcommand routing + menu behavior, TDD RED-first (#413).
- `release-manifest.yaml`, `structural_check.py`, `check_global_rule_subset.py`, and docs repointed to the moved main skill (#413).

### Removed (plan-template dead end, #352)

- 5 plan-generation templates under tools/pipelines/ — crypto-decrypt /
  go-recovery / iat-chain / stage-unpack / syscall-chain — plus the
  route_capability plan-catalog CLI surface and their contract test.
  Audit: zero runtime consumers (read only by tests + an unreachable CLI
  path); worker dispatch uses recommend_agent_type only (#352)

### Fixed (router runtime + decide INVALID enum, #370/#371)

- kunglao.py router runtime fixes for 3 of 5 subcommands (#370) — `tick`
  ignores the workspace (bare `hbt.main()` treats the sys.argv[1] literal
  "tick" as the workspace path); replaced with explicit argv injection
  `hbt.main([str(ws)])` (backward-compatible optional argument, aligned with
  the kunglao_verify/kunglao_record router pattern); `decide` human mode and
  `health` re-parsed router argv through nested argparse causing SystemExit 2
  — now they compose the `cc.decide/_human` and
  `ch._read_ledger/assess/_human` module functions directly. Added
  tests/test_router_runtime.py (6 tests, RED first then GREEN): tick writes
  `runs/.heartbeat-tick.json` into the caller's workspace and no longer
  creates a bogus tick/ directory next to cwd; decide prints the real
  decision table; health prints the health line (exit 3 NO_DATA when there is
  no ledger).
- decide-output.json enum gains INVALID (#371) — when task_spec
  primary_questions is non-empty but malformed (#77 fail-closed),
  convergence_check.decide() legitimately returns INVALID and kunglao-decide
  passes it through verbatim (L134), yet the frozen enum lacked that value →
  the CLI would emit contract-violating output. INVALID reuses exit 4 (the
  frozen 0-4 exit surface); frozen-enum ritual (RED test + schema revision +
  specs/phase-4/contract.md and module-design.md M1.3 write-back, in the same
  commit). The "never INVALID" assertion in openspec/archive/fix-97 only
  covered the exception → BLOCKED path; the archive stays untouched.
### Fixed (init workspace-path shape, #411)

- `kunglao-init` now validates the workspace path shape before writing
  anything: a sample directory passed as the workspace — either a directory
  named `bin/`/`bins/` (e.g. `~/Downloads/Sysdiag/bin`) or one containing a
  `bin/` subdir with no `bins/` — is refused with guidance (exit 6,
  `RC_PATH_SHAPE`) and ZERO files written; `.claude/` and every scaffold
  entry stay under the workspace root. The type sniffer / sample detector
  read `bins/` (plural) only, never `bin/`. Valid workspace roots (`bins/`
  or `claim-register.yaml`) and creatable directories proceed unchanged.
  Tests: path-shape cases in tests/test_kunglao_init.py (#411)

### Fixed (pre-release security batch, #367)

- Review-gate pre-commit key path no longer hardcodes the author's machine —
  the tracked template `.claude/git-hooks/pre-commit` carries the
  `__KUNGLAO_REVIEW_KEY__` placeholder; the human-run installer
  `kunglao-init --install-git-hooks` stamps the installing user's absolute
  key path into `.git/hooks/pre-commit` once at install time (#147
  anti-forgery preserved: the stamped path is a literal, never env-resolved
  at commit time); an unstamped copy fail-closes with install guidance;
  missing key guides `review_gate.py key-init`; hardcode scan extended to
  the whole tracked tree (git grep, allowlisted historical references only)
  (#367)

### Fixed (hook registry single-source, #372)

- env_check hook mirror drift — HOOK_FILES (6) hand-copied from
  wire_up_settings registrations (8 distinct files); recall_inject (#268)
  and completion_gate were invisible to the env_check deployment gate. Now
  env_check.HOOK_FILES IS wire_up_settings.WIRE_UP_HOOK_FILES (frozenset,
  single source) and check_hooks scans the Stop section too (completion_gate
  is a Stop hook); set-equality + Stop-scan tests added; SKILL.md count
  corrected 6 → 8 (#372)

### Changed (renderer unification, #362)

- CLAUDE.md rendering engine unified — scripts/template_render.py becomes
  the single engine for {{param}} one-pass substitution + residual
  placeholder detection; template_gen.py (CLI/dirs/exit codes unchanged) and
  kunglao-init write_claudemd share the same primitives; CLAUDE.md.base.tmpl
  placeholders migrated `<UPPERCASE>` → `{{lowercase}}` (rendered output
  byte-identical, golden-verified for all three workspace types) (#362)

### Fixed (renderer + env wiring, #362)

- Unfilled placeholders are no longer silent — residual `{{...}}` after
  rendering raises TemplateRenderError (run() converts to stderr + exit 1 +
  cleanup of this scaffold round), eliminating half-rendered CLAUDE.md (#362)
- .env port wiring — KUNGLAO_VM_SHELL_PORT / KUNGLAO_FRIDA_PORT feed into
  the env_check stdlib parser (os.environ first, .env as fallback), VM_PORTS
  derived from the parsed values (the previous hardcodes [9876, 1337]
  disagreed with the toolchain); KUNGLAO_CLAUDE_JSON / KUNGLAO_DIE noted in
  .env.example as "shell export only, .env is not read" (#362)
- Dead code — kunglao-init.py template_for_type() had zero callers, deleted (#362)
- Residual assertion generalized —
  test_init_injected_claudemd_has_no_placeholder_residue switched from
  enumerating 7 placeholders to a regex scan (catches both legacy `<>` and
  new `{{}}` forms) (#362)

### Fixed (pre-release defect batch, #356)

- W1 every tools/_INDEX.yaml tool entry (28) gained a one-line description
  (English, 15-40 chars: what it does + when to pick it, distilled from the
  existing input_output/when_not); validate_index.py gained a
  description-required non-empty assertion (#356)
- W2 CLAUDE.md template single-sourcing — 4 templates (.tmpl/.windows/
  .linux/.android) converged into CLAUDE.md.base.tmpl + kunglao-init
  injecting per-OS diff sections; the five-layer analysis principle folded
  back into the single source; hallucinated reference section
  (~/.claude/rules/common/) removed; a success-criteria section (verifiable
  checks) added; mixed Chinese/English cleaned up (all English) (#356)
- W3 hardcoded-path removal — C:/Users/hr paths in migrate_facts/
  wire_up_settings relativized or replaced with <HOME> placeholders;
  toolchain.py VM_SHELL_PORT bare constant 9876 made configurable via the
  KUNGLAO_VM_SHELL_PORT environment variable (default 9876 unchanged) (#356)
- W4 .env deployment surface — added .env.example (6 deployment variables,
  one-line English comment each); env_check.py now parses .env with pure
  stdlib at startup (os.environ first, workspace .env as fallback, zero new
  dependencies); .gitignore gains .env (#356)
- W5 cfg-hook.js.tmpl Frida 17 fix — Module.getExportByName(mod, name)
  (16-only) → Process.getModuleByName(mod).getExportByName(name), header
  comment notes Requires: frida >= 17 (#356)

## [0.1.1] - 2026-08-17

### Added
- Subcommand UX + guided entry (#413): plugin moved to the official skills/ layout (#413)
- /kunglao-agent main entry — prints a subcommand menu on no args and WAITS, never silently runs; unknown subcommand prints the menu plus `unknown: <x>` (#413)
- /kunglao-agent:init skill — workspace initialization flow, argument-hint `<workspace> [--type windows|linux|android]` (#413)
- /kunglao-agent:analysis skill — convergence-loop entry, argument-hint `<workspace>` (#413)
- /kunglao-agent:help skill — subcommand usage list; the full convergence contract moved to skills/kunglao-agent/SKILL.md (#413)
- argument-hint frontmatter on every skill, shown at autocomplete; README gained a Command Reference table covering all four commands (#413)
- MCP-first tool-supply (#407): decompiler passes on ida-pro-vm|ghidra MCP registration; CLI (GHIDRA_HOME/idat64) is fallback only; decompiler check deduplicated across windows/linux/android manifests (#407)
- ask-then-install (#408): init prompts to install missing tools; consent auto-installs per-platform (pip/brew/choco/apt) + registers related MCP + re-probes; IDA never auto-installed (existing MCP URL registered on consent); --assume-yes for CI/headless (#408)
- New scripts/toolchain_install.py — per-item install commands by platform, mocked-install tests (#408)
- Release manifest + docs repointed to the moved main skill; structural checks updated (#413)

### Fixed
- Platform de-hardcoding (#409): analyzeHeadless resolved by sys.platform (.bat on Windows, extensionless on POSIX); venv python resolved by platform from the SKILL-root venv (uv run --project is authoritative) — no more false FAILs on macOS.
- Hook deployment/check unification (#410): env_check accepts workspace-parent settings.json; unwired hooks are WARN/ASK, not FAIL.
- Init workspace-path validation (#411): a sample directory passed as the workspace is refused (exit RC_PATH_SHAPE) with guidance; .claude/ stays at the workspace root; sniff reads bins/ only.
- Init never produces analysis conclusions (#412): seed claims are structural facts only; no family/verdict before the operator defines the task.
- Exit-code semantics audit (#414): RC matrix pinned by test; argparse usage errors normalized 2→1; cleanup removes only this-run artifacts.
- Test-suite validity audit (#394): redundant/meaningless tests removed/merged (before/after counts in the PR).

## [0.1] - 2026-08-16

First public release: a convergence-driven reverse-engineering orchestration
skill — with Claude Code as the only interface, it drives a malicious sample
to a fact library of byte-level, independently verified proofs, enforced
throughout by mechanical gates.

### Added

- Convergence-loop core — decide/tick/verify/record/health five-subcommand router; the dispatch→blind-verify→CONVERGED loop is adjudicated mechanically by the completion gate (#93)
- Three-type toolchain matrix + type-aware init — per-type minimal toolchain probing for Windows/Linux/Android and workspace rejection when uninitialized (#304)
- Five-layer analysis ladder — L1-L5 depth commitments fixed at init, preventing workers from spinning past their layer (#304)
- Evidence integrity — evidence/_index.json full index, every fact traceable to the original artifact, derived summaries excluded by design (#140)
- ICD-203 alignment — kunglao facts fully aligned with the malware-veri-notes schema + fact frontmatter template (#336)
- Fact reference graph — graph validation of fact-to-fact references; orphans/broken links intercepted in CI (#140)
- OPERATOR_ACTION ledger line — audit trail covering manual interventions (#142)
- Write-side gates — maker-checker stamp re-verification + independent anchors + defer references re-checkable (#236)
- Heartbeat trio — touch/tick/selfcheck: liveness is judged by heartbeat (timestamps do not count), dispatch pre-checks heartbeat aliveness (#287)
- Claim retraction chain — RETRACTED terminal state + claim_deps blast-radius reopening (#331)
- Calibration gate — delivery requires confidence + falsifier, calibration/oracle templates persistently anchored (#204)
- plan-to-execute and tool-first gates — claim dispatch must carry an executable plan; text hitting tool capability keywords forces the tool path (#294)
- specialist-first dispatch gate — agenttype mechanical validation, specialists before generalists (#310)
- Executable oracle contract — verifier verification records must contain a machine_check (#332)
- tools/_INDEX per-domain index — tool home directory, validate_index, per-domain registration and structural-integrity CI (#283)
- Static analysis toolset, 12 tools — binary-sweep/disasm-dump/stack-strings/go-buildinfo-carve/pe_analyze etc. (#278)
- Ghidra toolset — 5 Java scripts + postScript wrappers absorbed into tools/ghidra/ (#293)
- Ghidra async job protocol + binary diff — long tasks moved to background jobs + Bindiff (#308)
- Ghidra runtime recon — Recon/ScanPointer/ExportVtableStruct/EvidenceAnnotations (#320)
- Crypto algorithm library, 8 algorithms + CLI — deduplicated 15+ scattered algorithm-identification logic (#285)
- yara-scan / yara-gen — rule-based scanning and detection-rule generation (#313)
- Frida dynamic templates + script generation templates — cfg-analyze/cfg-hook + decryption/disasm/stage-unpack, Windows path escaping made executable (#335)
- capability router + deterministic tool lookup — sample feature probing routes to tools (#302)
- Decompilation-artifact post-processing — C normalizer + z3 opaque-predicate resolution (#306)
- Runtime knowledge recall — recall_inject hook injects references by claim features (#268)
- references retrieval tool — scene/category/filename matching + progressive-disclosure output (#229)
- Structured event log + TUI status panel — disk-rendered monitoring view (#287)
- 9 standalone CLIs + unified router — kunglao{,-decide,-verify,-record,-monitor,-init,-eval,-digest} + mcp_probe (#316)
- MCP provisioning mechanized — probe + .mcp.json scaffold + per-type provisioning table (#316)
- Release contract — release-manifest + release receipt validating the asset/CLI inventory and binding the knowledge-base revision (#80)
- Evaluation system — evals.json 3 evals + oracle selfcheck in CI (#117)
- Observability — outcome_capture history feeds priority ranking (#122)
- Prompt-injection sanitize — sample-content threat classification built in-house (#307)
- Documentation system — LICENSE/AGENTS.md/README/DESIGN/references layered navigation (#116)

### Changed

- CLI consolidation 31→9 — standalone entrances compressed to 9, the rest folded into router subcommands (#230)
- scripts governance — 70-script audit (0 orphans/0 broken links) + smoke launcher (#230)
- tools/ directory normalization — root-level tools returned home + dual common merged + category ids aligned (#340)
- SKILL.md contract rewrite — 8-section sequential workflow + imperative voice + placeholderization (#226)
- SKILL.md progressive-disclosure fix — DESIGN/issue-number/version references removed, indexes unified on _INDEX.md (#261)
- CTF→RE identity unification — 13 files, 228 occurrences handled, zero knowledge deleted (#250)
- Verification simplified to L1 scripts + unified redteam — verdict-redteam/doubt_checker deleted (#240)
- Documentation reorganization — docs/ (design+devlog) + references archive + openspec archived (#263)
- Tool contract alignment — existing tools unified on the contract + disasm_constant_check core extracted (#284)
- AGENT_TEAMS defaults to 0 — folded into init settings (#276)
- review gate downgraded to 1-reviewer (#323)
- Declaration system reverse scan — undeclared assets registered + index consistency (#320)

### Fixed

- Documentation drift fix batch — subcommand table/aux path/scripts references/old names/version labels (#321)
- Windows paths and platform awareness — frida template path escaping, fixture POSIX-executable (#335)
- UTF-8 stdout contract enforced + Windows reserved-name guard (#317)
- De-hardcoding — workspace detection/agent tool path placeholders/VM IP+port environment discovery (#228)
- digest manifest full re-pin + LF normalization (#271)
- Engineering-grade hook deployment — wire_up_settings writes workspace-level settings (#258)
- Heartbeat tick bound to convergence actions + --heartbeat-off validated on both ends (#237)
- Monitoring closed loop — drift reality check + refutation propagation + feedback inbox (#241)
- Decision-layer fixes F3/F6/F11/F14 — decide output schema split etc. (#127)
- completion transaction — CONVERGED requires zero global contradictions (#202)
- CONVERGED requires discovery consumption (#203)
- Activated workspace without an oracle gets intercepted (#200)
- unified hook exit-code space — BLOCKED(3) vs REJECT(2) (#134)
- YAML safe_load hardening (#129)
- utcnow() deprecation replaced with timezone-aware (#131)
- worktree scan requires the .kunglao-worktree marker file (#137)

### Fixed or Removed

- Pre-release hygiene batch (#355) — one-off fix logs and session-plan leftovers deleted from docs/, HISTORICAL design docs moved into docs/design/archive/, specs/README broken links fixed (removing the untracked .research-tree-alignment dependency and the "no OpenSpec" contradiction), 51 delivered openspec/changes dirs archived to openspec/archive/, root DESIGN.md ruled HISTORICAL and archived, CHANGELOG v1.8.x mapping section completed, .claude/reviews/ session leftovers removed (git-hooks kept), .gitignore gains .research-tree*/ and .pytest_cache
- Dead-code removal — memory/ subsystem deleted wholesale (staging/longterm/candidates corpus + memory/scripts distillation pipeline + references/memory-protocol.md, measured zero runtime consumers); the memory_capture ghost entries in hook_activation ALL_HOOKS and cost_gate advice cleared in the same stroke (#355, originally #358 Wave 6)
