# Tasks

## 1. Probe and anchors (RED evidence for the design itself)

- [ ] 1.1 Probe the `Skill` tool's `PreToolUse` payload: register a temporary hook, invoke a test skill, and record the exact JSON shape (fields that identify the skill name and arguments). Record it verbatim in the handoff. If the skill cannot be identified reliably, record that and switch the design to the single-entry-point wrapper fallback.
- [ ] 1.2 Verify the upgrade-prune claim: add a RED test that a sibling `<ws>/.claude/skills/<user-skill>/` survives the deployed refresh/prune path (`scripts/deployed_refresh.py`, `_scan_orphans` roots = parents of manifest destinations). Show it failing if the guarantee does not hold.
- [ ] 1.3 Inventory every `subskill_store` producer/injector/caller on this tree (`git grep -n "subskill_store|subskill=True|session_block"`) and record the exact removal list in the handoff.

## 2. Retire subskill_store

- [ ] 2.1 RED: a test proves the eval runner no longer injects a sub-skill block and `playbook_distill` no longer writes one; remove the injection/producer and their tests, update `rlvr/README.md` and the consolidated-ledger native schema list.
- [ ] 2.2 Decide and record: `family_playbook` stays as the strategy-fact layer, or folds into skills. No two stores may both inject. Remove any second representation.
- [ ] 2.3 Targeted suites green (`tests/test_rollout_subskill*.py` rewritten or retired with the reason recorded; `tests/test_playbook_distill*`).

## 3. Workspace skill store: staging, admission, promotion, demotion

- [ ] 3.1 RED: a candidate in `.claude/skill-staging/<name>/` is not listed as active and cannot be invoked; promotion without an executable cue fails; promotion with fewer than two independent verified outcomes fails; two outcomes from one workspace count once; demotion returns the skill to staging and writes a tombstone; no top-k/capacity path exists.
- [ ] 3.2 Implement the store module with atomic writes: candidate create/list, cue evaluation, promotion, demotion, active listing, evidence recording.
- [ ] 3.3 Targeted module tests green; the admission evidence source is the settled `round_credit` ledger (or the new skill evidence log) — record which.

## 4. Cue-gated invocation hook

- [ ] 4.1 RED: a simulated `Skill` PreToolUse event for a skill whose cue fails is denied with a reason; an unevaluable cue is denied; an ambiguous/conflicting case abstains; a passing cue is allowed. If 1.1 showed the payload is not gateable, the wrapper-entry-point fallback performs the same checks and the tests target it instead.
- [ ] 4.2 Implement the hook and register it in the product hook configuration; verify the registration is discoverable by the existing hook battery/registry tests.
- [ ] 4.3 Targeted hook tests green; the deny reason names the failed cue and the workspace.

## 5. Authoring, retirement wiring and instruction surface

- [ ] 5.1 Wire the authoring contract: the worker instruction and the `skill-create` usage target staging only; promotion review boundary documented (owner approval for gate/tool/credential/harness skills).
- [ ] 5.2 Wire retirement: a failed/refuted settled outcome for a skill-used chain demotes the skill and writes the tombstone row (fail-open with a canonical warning on persistence failure; never silent).
- [ ] 5.3 Instruction surface: state the lifecycle in `skills/kunglao-agent/SKILL.md` (and the analysis skill where it triggers authoring); add a docs-contract test pinning the staging/active paths and the no-new-action rule.

## 6. Registration and verification

- [x] 6.1 Register the new module/hook on every registration face (README catalogue, tools/ext index if applicable, deploy manifest, liveness fingerprints, hygiene/formal-code baselines) — Gate 7/9/10 must pass.
- [x] 6.2 Adversarial mis-recall injection: an injected description-compatible skill with a failing cue is denied; an admitted skill that is used and refuted is demoted. Record both transcripts.
- [x] 6.3 Held-out A/B on a small sample: skills enabled vs disabled, record pass@1 and cost from the harness. A within-noise result is recorded as negative and the layer stays default-off.
- [x] 6.4 Full affected suites green; `openspec validate skill-crystallization` exits 0; handoff carries the measurement tables.

## Workflow follow-up

- Add a CHANGELOG bullet at the next release cut.
- Archive after merge.
