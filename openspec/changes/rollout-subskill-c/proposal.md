# Proposal: rollout-subskill-c — the learnable rollout sub-skill (rollout chain Card C)

## Why

The rollout chain charter (Card C) needs each rollout terminal to adjust a
learnable sub-skill file from settlement history — training-free: the skill
is a file, the frozen model only drafts. The #960 family-playbook machinery
already proves the shape (one frozen-model call per terminal, mechanical
gate, whole-file init injection); what is missing is the per-family
SUB-SKILL store with an admission funnel, so that distilled content lands
only past the #1105 minimal evidence rule instead of after a single
terminal.

## What Changes

- NEW `scripts/rlvr/subskill_store.py` — the per-FAMILY sub-skill store,
  schema `rollout-subskill/1`: byte-stable parse/serialize (reusing the
  family_playbook immutable types and reader by import), the same hard
  line budget (60) and the 宁缺毋滥 eviction, the labeled whole-file
  `session_block` injection face, the `version` read face for display
  consumers, and the OBSERVATION LEDGER (`observations.jsonl`, one
  append-only row per (family, workspace) — independent settled terminal
  observations, deduped so one mission is one observation).
- ADMISSION FUNNEL (`apply_admitted`): a sub-skill file is CREATED only
  past `MIN_INDEPENDENT_OBSERVATIONS = 2` (the #1105 minimal rule; the
  same fixed constant as `compose.CARD_MIN_BACKING_ROWS`); below the floor
  every gate-clean op is HELD (`below-admission-floor`), nothing
  accumulates; an EXISTING file takes modify/retire/add adjustments
  without a new floor (the family grain IS the dedup — one file per
  family).
- `playbook_distill.distill` gains `subskill=True` — the SAME one
  frozen-model call per rollout terminal extends its output contract with
  an optional per-op `target` field ("playbook" default, or "subskill");
  the shares split BEFORE the gate and each gates against its OWN store's
  sections; the playbook face keeps its exact pre-Card-C semantics and
  result keys; the result doc gains ONE additive key `subskill`.
  THE DISTILLATION FREQUENCY RESTRAINT IS HARD: no second frozen-model
  call is added — the per-terminal budget stays exactly ONE (pinned by
  tests counting executor-stub invocations with both shares armed).
- Runner wiring: `playbook_injection_block` appends the family sub-skill
  as an additive trailing section under the SAME `KUNGLAO_PLAYBOOK`
  switch (byte-identical when no sub-skill file exists);
  `playbook_distill_face` arms `subskill=True`; an admitted write emits
  ONE telemetry audit row (`rollout-subskill-distill/1`, registered in
  `consolidated_ledger.NATIVE_SCHEMAS` pre-seeded so a dead face reads 0)
  and joins the liveness registry (`subskill-bank-admitted` fingerprint).
- Runtime switch `KUNGLAO_SUBSKILL_ROOT` declared (ops face, mirrors
  `KUNGLAO_PLAYBOOK_ROOT`).

## Impact

- Affected faces: scripts/rlvr/subskill_store.py (new),
  scripts/rlvr/playbook_distill.py (additive contract extension),
  scripts/eval_loop_runner.py (additive injection section + subskill
  arming + audit row), scripts/runtime_switches.py (one declared switch),
  scripts/rlvr/consolidated_ledger.py (one pre-seeded stamp),
  devkit/liveness_fingerprints.json (one entry),
  tests/test_rl_subskill_card_c.py (new, 43 tests RED-first),
  tests/test_devkit_feedback_loop_772.py (the live-workspace contract
  grew the fingerprint's fired evidence row).
- No behavior change when `KUNGLAO_PLAYBOOK` is unset: zero model calls,
  zero store writes, prompts byte-identical.
- Training-free: the skill is a file; the frozen model only drafts — the
  admitted file injects whole at init next round (session_block).
