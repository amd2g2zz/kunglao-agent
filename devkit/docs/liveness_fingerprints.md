# Liveness Fingerprints (issue #772)

The development mechanism's missing feedback edge, as data. For every
system face that claims to decide, learn, or gate, this spec names the
LEDGER EVIDENCE that proves the face fired in a real run. The machine
list is `devkit/liveness_fingerprints.json` (schema
`liveness-fingerprints/1`); this document is its human-readable
single source. The product-side round-closure auditor derives its
zero-activity blocker from the same list (derivation, not import —
devkit is never imported by the product).

## Reading a fingerprint

| field | meaning |
|---|---|
| `id` | stable identifier, cited by invariants and PRs |
| `face` | what the face claims to do, with the issue that owns the wiring |
| `ledger` | workspace-relative evidence location; `runs/logs/latest` = the newest `runs/logs/kunglao-*.jsonl` |
| `check` | machine check: `jsonl_count` (row field equality via `all_of`, substring via `contains`, non-empty field via `field_nonempty`, minimum `min`) or `file_glob_min` (glob + `min` + any-of substrings) |

## The rule

A PR that touches a face must keep its fingerprint green (`--ledger`
mode on a live workspace). A release train runs `--smoke` (headless
run on the smoke workspace, then the same fingerprints). A fingerprint
that cannot pass anywhere means the face is decorative — the exact
failure class of the 2026-10-18 rc2 wave (six escaped defects, all
repo-green, all live-dead).

## Key granularity (raised 2026-10-23)

rl-posterior-moved counts only posterior-store rows carrying a NON-EMPTY
arm key (`arm_key` or `arm`): case-level movement — key-less rows,
dispatch-pending structural mass, or credits with no arm attribution —
does NOT satisfy the sentinel. The two 2026-10 production runs broadcast
same-value mass to case cells with arm=NULL while the family dimension
never moved; the sentinel now reads that shape RED. Since issue-1004 R2c
the rows live in the knowledge family file (`knowledge-store.jsonl`
under the guarded cross-task root — the `@knowledge/` ledger prefix in
liveness_gate resolves through strategy_store.store_root, the single
root source); the ws-local `runs/posterior-store.jsonl` rel stopped
growing at the move. GLOBAL-BY-DESIGN (review fix, stated honestly):
post-move the sentinel is a FAMILY-level face — any single live
workspace's bank row satisfies min 1 on every workspace sharing the
root, so a frozen workspace can read LIVE on foreign mass; the
static check grammar cannot template a per-workspace `contains` face.
The per-workspace movement signal rides that workspace's own breaker
series (`rlvr.signal_guard.recent_credits`, workspace-scoped by
workspace_id + credit_kind). Synthetic fixtures for this face live in
devkit/production_shapes/ and are replayed by
devkit/production_replay_gate.py (the inv003 staging face materializes
an isolated knowledge root per replay — a replay never touches the real
guarded root).

## blind-settlement-wired (#802, 2026-10-24)

Production settlements carry SETTLER-IDENTITY rows from the blind path:
a `settlement-wire/1` row (runs/settlement.jsonl, non-empty `identity`)
proves a ruling was consumed through the blind face
(rlvr.settlement_wire.settle_parked — parked blind-settlement-input/1
doc, sha re-check, scalar.validate_verdict_doc stack, claims_store
mint). The stop face is blind-only — the unblinded settle_step
judgment has no production reader; a settlement event that did NOT
settle still lands its row with `settled: false` — refusals are loud,
never silent.
Content-hash dedupe: the same event on an unchanged workspace appends
once.

## Seeds (2026-10-18)

rl-sampler-exit, rl-admission-consumed, rl-posterior-moved,
oracle-armed, settle-credit. The first three are expected RED on the
archived pre-wiring ctf-1 snapshot (that red is the regression pin
for #773's executor wiring); oracle-armed and settle-credit define
the reward-source and settlement faces.

## The #1104 trigger-bus faces (2026-11-28)

Three fingerprints cover the terminal-settlement trigger bus fix (issue
#1104, RC4 slice WP-R1) — the measured failure class was "wired but never
reached": 80 terminal claims across 24 workspaces, one workspace ever
emitted a task row.

- **store-settlement-event** — the claims_store transition layer emits the
  settlement EVENT on every TERMINAL edge (claims_store.apply ->
  register_proven_gate.emit_settlements, actor `claims_store:<event>`).
  The write_guard Edit/Write face stays the second producer. Evidence: a
  `claim_settled` row carrying a `claims_store:` actor — the row class
  that NEVER existed before the fix (the starved-producer shape).
- **terminal-sweep-pending** — notes_rollup's trigger gate is the sweep's
  OWN pending set (terminal claims lacking their rollup row;
  mechanisms.yaml gate `terminal_pending`), empty event batch included. A
  broken event bus can no longer silence the sweep; a fully-swept register
  costs one register read (the H1 wall tax stays dead). Evidence: an
  `action=rollup_sweep` row (the sweep FIRED for a pending claim).
- **orphan-sweep-loud** — the SubagentStop self-check scans the
  launch-stash namespace every stop (hooks/round_closure._kernel_faces ->
  incremental_reward.sweep_orphan_launches; was CONVERGED-only). LOUD face:
  fires exactly when an orphan stash exists — one `action=warn` row naming
  `sweep_orphan_launches`. Silence on a clean namespace is the designed
  state, not a dead face; the fingerprint passes on any workspace whose
  stop path met a refused/leftover stash (the #799 seal-refusal replay is
  the reference shape).

Replay fixture: devkit/production_shapes/terminal-settlement-1104.json
(synthetic) — empty event bus + pending REFUTED claim + oracle fail; the
registered assertion (tests/test_terminal_trigger_1104.py) proves the gate
opens on the empty batch, the sweep fires the pending claim only, and the
task row settles WITH polarity (task/oracle-red -> SETTLED_RED).

- **qcell-settlement-banked** (2026-11-28, the RC4 supplement) — the scalar
  settlement pass banks the #433 ladder credit into the matching Q cell at
  the DETERMINISTIC stop face (hooks/round_closure ->
  settle_round_credit.run -> scalar._bank_q_cell_credit ->
  q_cells.observe_settlement, `source=settlement`). The tick-host
  `credit_settle` mechanism row stays (idempotent behind the
  settlement-presence guard). Evidence: a `q-cell-obs` row with
  `source: settlement` in runs/experience.jsonl — the row class measured
  at ZERO across the production fleet (issue #1104's same-family gap: the
  only host was the LLM-discretionary tick).

## The growth loop (WP-R4)

- **client-produced-armed** — init produced + validated the oracle client
  BEFORE arming (scripts/oracle_client_producer.produce_and_arm via
  kunglao-init; the arming gate: a refused instrument arms nothing, so the
  cadence's prerequisite — a registered, loadable implementation-under-test
  — always exists behind an armed case set). Evidence: an
  `action=oracle_client_produced` row.
- **mint-claim-fired** — the growth loop minted a situational unknown as an
  epistemic claim (plan_epistemics.mint, the mint-claim action's machine
  face; pq_id idempotent, entropy fields at mint time). The row proves the
  claim register GREW mid-run — the CLI-only predecessor never fired inside
  the loop. Evidence: an `action=epistemic_claims_minted` row.
- **mint-oracle-armed** — a model-authored oracle case was admitted and
  armed by the machine (mint_oracle_case.mint: the admission standard's
  legality lint plus the runner's structural law validate; the machine
  never authors). The row proves the case bank GREW mid-run. Evidence: an
  `action=oracle_case_minted` row.

## The mock-round gate instrument (rc4, 2026-12-01)

- **mock-round-checklist** — the mock-round harness's S1-S5 checklist
  emitter (scripts/mock_round_harness.py, the rc4 release-gate
  instrument): after each driven round ONE `round-verdict/1` doc lands
  in `runs/round-verdict/` (five criteria rows, seed + round stamped,
  machine-independent evidence only). The F1-F4 fault rounds and the
  ablation pair record the same rows, so the gate's PASS/FAIL evidence
  is durable and the instrument is provably not decorative. Evidence:
  a `runs/round-verdict/round-*.json` doc carrying `round-verdict/1`
  and the `S1` criterion row.

## The judge capped bonus (WP-R7)

- **judge-bonus-banked** — the judge capped-bonus face banks a passing
  bonus (rlvr.judge_bonus.grade_bonus -> q_cells.observe_judge_bonus,
  `credit_kind=judge_bonus`, keyed on the dispatch's arm_key; script
  credit untouched, the bonus is the capped extra channel). Evidence: a
  `q-cell-obs` row with `credit_kind: judge_bonus` in
  runs/experience.jsonl — proves the extra-bonus channel pays in a real
  run instead of only existing.

## The dark-modules faces (observability card, 2026-12-01)

The four analysis-critical rlvr modules that imported no logging got
decision-point emit faces (additive only — a logging failure never
changes a score, a timer state, a slot decision, or the triples CSV):

- **blind-settlement-ruled** — one row per blind settlement ruling
  (`settlement_ruled`, scripts/rlvr/settlement_scorer.settle_blind):
  the verdict tier (the rail class), the deterministic check states
  (citation wall / oracle lock / anti-surrender floor / rail clamp),
  the settler identity, and — on a refusal — WHICH rail stopped it
  (`matched_rule`: blind_gate / cost_binding / citation_wall /
  verdict_doc / ledger_write). Evidence: an `action=settlement_ruled`
  row.
- **rollout-budget-armed / -expired / -canceled** — the rollout timer's
  three budget faces (scripts/rlvr/rollout_timer arm / fire / cancel);
  every row carries the claim and the remaining budget, so the
  historical burn-to-budget death is one-grep diagnosable. Evidence:
  an `action=rollout_budget_*` row.
- **pool-slot-decision** — the pool scheduler's `select_batch` leaves
  one `slot_decision` row per call with a workspace: granted /
  occupied / queued counts plus each refusal's reason (deps_unmet /
  tool_in_flight / serial_tier_blocked). Without a workspace the face
  stays the pure selection. Evidence: an `action=slot_decision` row.
- **triples-regen-observed** — the triples read view leaves one
  `triples_regenerated` row per extract(): extracted row count and
  drop counts per reason (the a_arm-empty join-miss class is counted,
  not swallowed). Evidence: an `action=triples_regenerated` row.

## The per-tick audit join family (2026-12-01)

Four fingerprints cover the tick-summary observability slice — the
2026-10-04 three-way audit's declared highest-leverage single point ("six
symptoms become one grep diagnosable"): ONE row per loop tick joining the
causal chain, plus the three gap events the row references at the moment
they happen. The summary row is a derived JOIN of durable rows and never
becomes the primary record; the ledgers win on any disagreement.

- **tick-summary-row** — the join row landed at the end of the tick from
  whichever host ran it (convergence_check.decide / round_closure's
  closure kernel / heartbeat_tick). Evidence: an `action=tick_summary`
  row in the unified stream, host=<decide|round_closure|heartbeat_tick>.
- **dispatch-skipped-face** — a gate refusal became a loud skip EVENT at
  the moment it happened: worker_budget's reject chokepoint (every gate
  REJECT lands one row, gate name in matched_rule) plus dispatch_gate's
  hard-reject tail (admission-class faces demote to WARN and reach no
  tail — the word stays on the hard face). Evidence: an
  `action=dispatch_skipped` row.
- **promotion-refused-face** — a ->PROVEN transition attempt the register
  evidence gate refused (one row per refused claim; the structural
  post-image refusals — unparseable/wipe-wall — are different faces and
  land no row). Evidence: an `action=promotion_refused` row.
- **register-mutated-face** — a claims-register write passed every gate
  and landed (write_guard's register-carrier ALLOW face, beside the
  settlement leg; a BLOCKED write lands no row — the word fires only on
  writes that WILL land). Evidence: an `action=register_mutated` row.
