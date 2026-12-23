# skill-progressive-disclosure-1183 — cap skill text, disclose on demand

## Why

Loading a skill alone burned ~50 KB of context before any work started.
Long text dilutes attention, and verbose where it does not matter while
omitting the load-bearing details pushes agents to read source code to
discover operational facts (the live-run evidence: settling an
over-envelope worker, and the worker status contract, were both discovered
by reading hooks source). The skill surface must stay small, state its
contract inline, and route every detail to a resolvable reference.

## What Changes

- `skills/kunglao-agent/SKILL.md` shrinks from 51,817 bytes to <= 40,960
  bytes by moving long-form narrative into `references/` behind one-line
  pointers.
- The main skill keeps inline: the subcommand surface, analysis entry
  gates, the convergence-loop turn contract (`armed -> decide -> execute`
  plus the decide rc contract 0/2/10-13/14/20), the settlement
  requirement, the action-space arms, the critical ledger locations, and
  a `## Routing table` of when-to-read-what.
- New reference homes carry the moved detail:
  `references/orchestration/rl-learning-system.md`,
  `references/orchestration/skill-lifecycle.md`,
  `references/orchestration/delivery-closeout.md`; the dispatch runtime
  and timer/settle mechanics extend
  `references/orchestration/dispatch-protocol.md` and
  `references/orchestration/operational-mechanics.md`.
- New mechanical pins: a 40 KiB per-skill byte-budget test and a
  routing-resolvability test (targets exist; cited `_index-<domain>.md`
  names resolve; no dangling repo path in the body).
- The critical-disclosure audit answers settling/killing an over-envelope
  worker, the rc-to-action mapping, sanctioned PQ-claim creation, the
  fact-status vocabulary pointer, and the ledger locations from the
  skill surface plus one hop.

## Impact

- Affected surfaces: `skills/kunglao-agent/SKILL.md`, `references/`
  (three new files + two extended, `_INDEX.md` and `_INDEX.yaml` pins),
  two new tests.
- Deployed surface: the skill package and references materialize through
  the deploy manifest; regeneration runs last.
- Behavior pins: the rollout-contract vocabulary (`chain-decision/1`,
  `prior_chains`, `cold_registry`, the action-space members), disposition
  vocabulary, fact-status terms, the five hard prohibitions, the five
  behaviors, and the three-way decision-rights matrix stay on the main
  skill surface.
