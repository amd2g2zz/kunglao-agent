# RL learning system (rl-v2) — mechanism detail

Load this when implementing or debugging the learning layer, or when a
settlement/credit question needs the full protocol. The main skill carries
the operational summary (unit, disposition vocabulary, ledger locations);
this file carries the mechanism.

## Unit

The rollout chain — the main skill's "Rollout chain — the unit of work".

## The decision protocol

The learning layer runs OVER the convergence loop, not beside it: one pass
of the decision protocol per dispatch — `select → assign → execute →
terminate → settle → credit → belief` (faces under
`experiments/learning-loop/`, wired by `loop.py`; local-only source tree,
never deployed).

**Disposition** — every rollout ends in exactly one evidence-gated
`disposition/1` row (`SOLVED > OUT_OF_SCOPE > CENSORED_ENV >
ATTEMPTED_EXHAUSTED > INFRA > FAILED > SURRENDER`, first match wins),
written by `rlvr/disposition.write_row` to `runs/disposition/<episode>.json`,
mirrored into the telemetry ledger and announced by `disposition_recorded`.
Consumers read that row, never a second classifier; a refusal without a
corroborated wall is `SURRENDER`, never `CENSORED_ENV`.

- **select** — the DTS selector samples the next task from the ledger's
  terminal rollout returns: one Thompson draw per candidate (exploration
  is the Beta(1,1) prior, not a bolt-on); never a mean-argmax.
- **assign** — the method assigner combines the planner's family ranking
  (P) with the ledger's shrunk per-family Beta posterior (Q) in one
  proportional draw; a rank tilts, evidence decides.
- **execute** — construction-style worker brief; the loop's termination
  faces watch it.
- **terminate** — β(s_t) ends a rollout on question-covered / loss-cut /
  deadline terminator (the family-prior deadline); it is the ONLY
  rollout-ender — the stagnation face advises (`stagnation-advice/1`,
  advisory data, `terminates: false`) and never ends anything.
- **settle** — per-dispatch settlement prices ONE dispatch: the three
  verification layers arrive as data and are recorded verbatim — never
  re-run, re-ordered, or re-litigated; the conjunctive gate banks +1.0
  only when every layer passes.
- **credit** — settled rows become advantages `A = R − V(s)` with
  confidence modulation (an uncertain outcome attenuates its own update).
- **belief** — the fact base aggregates into the structured P(s) read
  (`belief-snapshot/1`, six cognition elements, every element sourced
  from an existing face — nothing invented).

## Parameters and enforcement

The action-parameter contract is `scripts/rlvr/action_params.py`: a
fail-closed specification card — required/unknown/out-of-range parameters
refuse, and the effective default is recorded explicitly. The dispatch
slot count is a chosen per-round parameter (range 1..5), recorded at the
decision row; the harness gates (≤3 in-flight, worker_budget) bind on top.

## What learns

The (situation-signature × arm) Beta posteriors and the task posteriors,
γ-folded over the consolidated ledger.

## Where the ledger lives

`<WORKSPACE>/runs/experience.jsonl` — the ledger is LOOP-OWNED: init does
not seed it (the loop's bootstrap creates its substrate), and neither
operators nor workers hand-edit it; a hand edit is precisely the corruption
the loop would then learn from. The upgrade purge carves out
`experiments/**` (local-only, never deployed), so upgrades never sweep the
loop's source tree. Chain-decision rows live under `runs/.chain-decisions/`;
authored chain plans under `runs/chain-plan/`.
