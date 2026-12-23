# issue-1169-skill-lifecycle-wiring — design

## Sanctioned usage writer and claim resolution

The PreToolUse cue gate is the only production face that sees every
Skill invocation, so its ALLOW tail is the recording point: after the
cue passes and the conflict/scope checks are clean, the gate calls
`rlvr.skill_usage.record_use`. The writer resolves one claim from the
workspace's live chain context, in strict tier order:

1. the open rollout chain (`rollout_chain.chains(status="open")`), using
   its `claim`/`dispatch_id`/`decision_id`;
2. the live pending chain decision (`runs/.chain-decisions/pending-*.json`
   validated through `rollout_chain.pending_decision`), using the
   record's claim and `consumed_by` dispatch;
3. the unsettled dispatch-launch stash (`runs/dispatch-launch-*.json`),
   using the stash claim and seal-checked dispatch id.

Exactly one distinct claim must sit in the first populated tier. Zero
claims records nothing; several claims (an ambiguous tier) records
nothing rather than guessing. The appended `skill-outcome/1` row carries
skill, claim, workspace, verdict, and dispatch/session linkage when
known. Recording is fail-open: a fault is one canonical warn and a
non-recording result, never a changed gate verdict.

The chain view is read only when `runs/rollout-chains.jsonl` exists, so a
workspace with no learning state stays silent (the gate's clean-stderr
contract).

Module split: the resolver and writer live in `rlvr/skill_usage.py`, not
in `skill_store.py`. The store stays 694 lines (under the 800-line
structure limit) and the usage module is a single-purpose leaf. The gate
never imports the module at hook import time; a partial deploy degrades
to a local stderr trace, never a crashing gate.

## Promotion criterion revision (sanction)

The issue's Fix section says “two independent settled outcomes from
distinct workspaces”. Its own Scope line says: “learning reads stay
WITHIN the task (no cross-task pooling) per the owner ruling”, and the
owner ruling is that learning reads never pool across workspaces. The
two statements conflict for promotion. Revision:

- an admission evidence row counts only when its recorded workspace is
  the promoting workspace;
- independence is a distinct claim (one chain per claim), deduplicated;
- the claim must read as settled with positive credited content through
  `rollout_chain._settled_credit` — settlement is never recomputed;
- the floor is two independent settled chains in the SAME workspace.

Cross-workspace outcome rows remain recordable (the row names where the
use happened) but are not admission evidence here; demotion likewise
refuses an out-of-scope workspace. The two worker-facing skill surfaces
and the lifecycle reference state the workspace-scoped criterion, so the
contract text and the code cannot drift.

## Sensitive candidates

A candidate touching gates, tools, credentials or the harness is held for
owner approval. The contract is declarative plus conservative:

- frontmatter `sensitive: true` or a category list declares the surface;
- the candidate's name, description, scope and tags are scanned for the
  same category words (gate/hook/settings, tool/toolchain/install,
  credential/secret/password/apikey, harness/allowedtools);
- the hold is checked before the cue is executed, so an unapproved
  privileged candidate never runs its executable cue;
- the release is a non-empty `owner_approval` reference in the same
  frontmatter.

## Promotion executor

`settle_round_credit.run` calls `skill_store.promote_staged(ws)` inside
the existing non-dry-run block, after the per-dispatch retirement sweep.
The executor enumerates staged candidates, skips any whose verified
outcomes are below the floor without running its cue, and calls
`promote` for the rest. A sensitive candidate returns
`owner-approval-required`; an ineligible candidate returns the store's
reason. A per-candidate fault is one canonical warn and never stops the
sweep. The pass reports `skill_promotions` additively. There is no rank,
no top-k and no capacity.

## Demotion and the evidence barrier

`demote_failed_uses` matches a settled claim against active skills whose
`skill-outcome/1` rows name that claim in this workspace. `demote` moves
the skill back to staging, appends a `skill-demotion/1` barrier row to
the skill's own outcome log, then appends one `skill-tombstone/1` row to
`runs/skill-tombstones.jsonl`. Evidence readers take only rows after the
last barrier, so a demotion cannot be undone by the same settle pass
reusing pre-demotion evidence; re-admission needs two fresh settled
chains. Persistence faults are one canonical warn each and never undo the
demotion.

## Worker instruction and WS1 budget

The worker brief gains an “Active skills (consult, then author)” section:
invoke a matching active workspace skill first (the cue gate runs its
cue), and author a missing procedure with
`scripts/skill_create.py ... --from <SKILL.md>` into staging only.
The instruction is paid for by compressing the brief's description,
trial-and-error paragraph and shelf-miss paragraph. Measured result:
constitution 32,733 bytes + template 22,132 = 54,865 bytes against the
WS1 ratchet 55,102 (237 bytes of headroom), so the ratchet stays green.
The main skill file is 40,717 bytes against the 40,960-byte cap.

## Failure posture

Every new production face is fail-open with one canonical warn: usage
recording never changes the gate verdict; the executor never kills the
settle pass; demotion records never undo the move. The only fail-closed
surface remains the gate's own adjudication, unchanged.

## Alternatives considered

- Hook writes `record_outcome` directly: rejected — claim resolution
  would be duplicated and untestable outside the hook, and the “no
  unsanctioned writer” line would be enforced only by convention.
- Cross-workspace promotion evidence: rejected by the owner ruling quoted
  in the issue's Scope line.
- Rank/top-k/capacity promotion: rejected by the issue (“No rank/top-k,
  no capacity”).
- Time-based evidence reset after demotion: rejected — timestamps have
  second granularity and sibling rows can land in the same second; the
  barrier row is order-based and deterministic.
