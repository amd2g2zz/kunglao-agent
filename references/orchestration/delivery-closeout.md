# Delivery and closeout — full protocol

Load this during Phase 5 (delivery), or when a closeout checklist item, the
deliverable-use review, or the downstream receipt needs its full mechanics.
The main skill carries the summary contract.

## Closeout

- The §6.3 closeout checklist lives in `references/governance/guardrails.md`
  (convergence is not completion; the checklist is the premature-convergence
  guard).
- Independent verification: blind_gate sign-off sampling plus an L1 re-run.
- The handoff-check must PASS before delivery is declared.

## Deliverable-use review

For a candidate fact contribution, use a fresh `general-purpose` Agent from
the orchestrator with `run_in_background: false` and a unique name such as
`deliverable-use-F001`. Put a single JSON assignment on the first line of
the prompt:

`{"schema":"deliverable-use-review/1","fact_id":"F001-example","deliverable":"notes/answer.md"}`

Put the normal `facts-snapshot:` checkpoint on the next line. Give the
checker the workspace and exact fact file. Ask it to inspect the deliverable
in context and compute SHA-256 over the bytes of both files. When the fact
contributes to the answer, the checker returns a single raw JSON object
directly as its final response, without a Markdown fence or hand-back
summary. Include `schema: "deliverable-use/1"`, the assigned `fact_id` and
`deliverable`, `fact_sha256`, `deliverable_sha256`, an exact shared `excerpt`
of at least 32 characters, `verdict: "used"`, and a `reason` explaining the
contribution. For incidental mentions, rejection, or uncertain use, return
`verdict: "unknown"`. The completion hook records and seals a positive
result using the host checker identity when the learning seal is armed.

The hook supplies `verifier_id` from the completed Agent result. After a
checker receipt appears in `<WORKSPACE>/runs/deliverable-use/`, run
the settlement rides `rlvr.settlement_gate.settle` (the synchronous environment's SETTLE phase; no operator settle pass)
to reconcile the original producer's credit. This review is optional for
completion.

If Claude Code's fork mode prevents a foreground result, the review needs a
session launched with `CLAUDE_CODE_FORK_SUBAGENT=0`. Background results and
hand-back summaries leave use unknown.

## Teardown

Converge first. The event loop dies with its process and leaves no heartbeat
credential file behind.

## Receipt and boundary

`scripts/release_receipt.py` plus the downstream contract
(`references/contracts/downstream-contract.md`) close the delivery.

System boundary: In = orchestrator + workers + modules + fact base + state
files + verify loop + dual hook + Phase 0. Out = hr-report (downstream),
report generation, symbol recovery as an end, CTI re-query.
