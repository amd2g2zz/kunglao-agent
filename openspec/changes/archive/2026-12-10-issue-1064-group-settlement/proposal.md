## Why

A blinded verdict that can certify only a group result must not train an arbitrary member. The current wire can accept a group-labeled action and post the entire reward to the last dispatch for the claim.

## What Changes

- Extend the existing blind-input and signed-verdict contract with an explicit group scope and bound member dispatch identities.
- Keep the existing rollout ledger as the group credit destination and prevent attribution to individual method arms absent verified individual evidence.
- Record a member's individually verified credit as a `member_credit` component keyed to its original dispatch, never as a second task rollout.

## Capabilities

### Modified Capabilities
- `dispatch-attribution`: separate independently evidenced group results from individual action credit.

## Impact

Relevant paths are the input builder and verdict checker in `scripts/rlvr/settlement_scorer.py` and `scalar.py`, and producer lookup, replay and deferred banking in `settlement_wire.py`. The rollout-ledger kind registry and `references/contracts/reward-rules.yaml` gain the bounded `member_credit` kind. Existing single-dispatch callers keep their current semantics. `agents/kunglao-settler.md` gains the group-ruling instructions and the deploy manifest carries the updated hashes.
