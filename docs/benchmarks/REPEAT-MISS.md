# The repeat-miss benchmark — method and release protocol

The project claims the loop learns; this benchmark is the published,
replayable measurement behind that claim. One scripted task class is
replayed for N rounds under three arms, and the benchmark counts how
often each arm re-picks a method family that already failed in the same
run. The curve per release is the learning claim's evidence — the same
credibility pattern as the shipped goldens: raw runs committed, every
number re-derivable from them.

## The instrument

`scripts/bench_repeat_miss.py` drives the shipped mock-round harness
(`scripts/mock_round_harness.py`) through its public faces
(`fixture_unit` / `seed_workspace` / `run_round`) against a runtime
fixture: the shipped `mock-unit-v1` unit with the claim register
widened to one open claim per round and the task constraints
authorizing the benchmark's family support. Channel-independent, no
network, no paid calls; the harness's round-fixed clock keeps verdicts
machine-independent.

```
uv run python scripts/bench_repeat_miss.py --rounds 8 --seed 20261201 --out runs
```

Writes `runs/bench-repeat-miss.json` (raw, all rounds: per-round drawn
family, per-round seed, scripted outcome, candidate weights, decision,
miss flag, cumulative curve) and prints the summary table. The
serialization is deterministic — no wall clock, no uuid, no absolute
path — so a fixed-seed run reproduces the file byte-identically (the
fast smoke test pins this). Round 1 draws under the run seed verbatim
(the pre-registered dead-family seed set is defined on the round-1 flat
draw); each later round offsets the seed by the round axis
(`seed + round - 1`), so the flat uniform face is not a constant-family
replay of one draw across the whole run.

## The task class and its ground truth

Every round replays the same task class: a worker always produces, one
claim per round, and each method family has a FIXED per-scenario
verdict — the pre-registered ground truth:

- `static-decompile` is the dead family: it fails on every pick.
- `dynamic-trace` and `hypothesis-falsification` pass on every pick.

Because outcomes are family-conditional, re-picking a dead method is a
strictly wrong move and the metric isolates exactly that error. The
outcome is applied through the driver's probe: the public sampling face
predicts the family the round is about to draw — the SAME face the
arm's own selection uses (the flat uniform face over an empty cell
store under the bare arm's scheduler switch, the policy face for
loop/frozen) — and the probed state is restored byte-for-byte, so the
round re-draws the identical family and the oracle verdict is the
sticky law applied to that family. The sticky verdict rides the
harness's own settler ruling — the credit the learning faces bank is
the real production write path.

## The miss definition

A **repeat miss** is a round that drew a dead family after that family
already failed in an earlier round of the same arm run. The first
dead-family pick is the discovery failure (it is how the run learns the
family is dead); every later dead-family pick is a repeat miss. The
metric is reported per 100 dispatches, alongside the cumulative
per-round curve.

## The arms

| Arm | Faces | What it isolates |
|---|---|---|
| `loop` | learning live (default) | the shipped loop |
| `frozen` | the q-cell posterior store restored to its opening bytes before every round; the other learned faces (negative pools, termination) stay live | the posterior leg's contribution alone |
| `bare` | `KUNGLAO_SCHEDULER=uniform` (the shipped public ablation switch): flat prior over an empty cell store, learned extras withheld | no learning at all |

Pre-registered decision rule: the learning arm beats the frozen
posterior, and the frozen posterior beats bare — `loop ≤ frozen ≤ bare`
on repeat misses. A single-seed run can tie; the release curve reads
the published seed set, not one draw.

**Cold-opener collapse (documented).** The policy face builds a
uniform prior from the candidate support and ignores
`runs/llm-prior.json`, so with an empty opening posterior store (the
q-cell ledger starts empty) the frozen arm and the bare arm draw from
the same flat uniform face and replay identical selection trajectories.
Frozen is distinguishable from bare only when an opening posterior
exists; both arms stay in the report so the collapse is visible rather
than hidden.

## The release protocol

Every release candidate posts the curve. The table below is filled
from the committed raw JSON of the release run (see provenance).

| Release | seed | rounds | loop | frozen | bare |
|---|---|---|---|---|---|
| (next release train) | 20261201 | 8 | — | — | — |

Provenance: the raw run JSON is committed next to this doc as release
evidence (the goldens precedent) — `bench-repeat-miss.json` at the
release train's commit; the byte-identical replay contract means any
reviewer can regenerate it and must get the same bytes. The table's
numbers are read straight off that file; nothing is hand-copied from
uncommitted runs.
