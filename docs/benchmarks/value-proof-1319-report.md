# Value-proof experiment — report (issue 1319)

Results of the pre-registered value-proof program for credit attribution,
reward feedback, and belief regret. Pre-registration commit `e4ce10d8`
(pre-registration artifact plus harness, committed before any pre-registered
seed ran); pre-registration file sha256
`af9cb1439e841fdc9ae397c07a33aa98add6dbf98d246058d5a11519961fe8fb` (unchanged — the committed results reference the
same bytes). Base commit `944cbccadb5dfb5a54f0f6a8a951b2ec8c92aafc`.
Results document: `docs/benchmarks/value-proof-1319-results.json`
(schema `value-proof-results/1`, 75 pre-registered checks).
Readout carrier: `docs/benchmarks/value-proof-1319-trajectory-bundle.json`
(digest `2237df3e74b96e41cbb3f2ed7f8397fd91fcbed2deee6109b6fc9e0f9488c843`).

## Outcome

| hypothesis | verdict | checks PASS | checks FAIL |
|---|---|---|---|
| A | **MIXED** | 8 | 2 |
| B | **PASS** | 4 | 0 |
| H1a | **PASS** | 2 | 0 |
| H1b | **PASS** | 5 | 0 |
| H1c | **PASS** | 1 | 0 |
| H2a | **PASS** | 3 | 0 |
| H2b_real | **MIXED** | 3 | 1 |
| H2b_scripted | **MIXED** | 4 | 1 |
| H2c | **MIXED** | 4 | 1 |
| H2d | **FAIL** | 0 | 1 |
| H3a | **PASS** | 3 | 0 |
| H3b | **PASS** | 6 | 0 |
| H3c | **PASS** | 4 | 0 |
| H3d | **PASS** | 2 | 0 |
| determinism | **PASS** | 1 | 0 |
| faults | **MIXED** | 18 | 1 |

Totals: **68 PASS / 7 FAIL** of 75 pre-registered
checks. The seven FAILs are analysed in the UNEXPECTED / FAIL section.

## H1 — credit correctness

### H1a counterfactual perturbation attribution

L1 scripted multi-step chain (three steps, three arms): swapping the
decisive artifact at step k and re-settling moves the fold delta onto
step k's arm only.

| step | own arm | own delta | neighbor delta | neighbor rows identical |
|---|---|---|---|---|
| 1 | dynamic-trace | 0.7805 | 0.0 | True |
| 2 | hypothesis-falsification | 0.520332 | 0.0 | True |
| 3 | dead-arm | 0.867222 | 0.0 | True |

L2 real sample: baseline three-stage run vs stage-3 artifact swap to the
static decoy, 8 pre-registered seeds.

| seed | stage-3 family | attributed delta | leakage delta | changed cells | neighbor rows identical |
|---|---|---|---|---|---|
| 106 | anti-analysis-discrimination | 1.533888 | 0 | 1 | True |
| 111 | replay-harness-verification | 1.533888 | 0 | 1 | True |
| 113 | dead-arm | 1.533888 | 0 | 1 | True |
| 116 | protocol-flow-reconstruction | 1.533888 | 0 | 1 | True |
| 120 | pair-match-verification | 1.533888 | 0 | 1 | True |
| 121 | replay-harness-verification | 1.533888 | 0 | 1 | True |
| 127 | red-team-arm | 1.533888 | 0 | 1 | True |
| 135 | pair-match-verification | 1.533888 | 0 | 1 | True |

**Result: PASS** — 3/3 L1 steps and 8/8 L2 seeds show binary attribution
with zero neighbor leakage (changed cells = the stage-3 arm only; neighbor
rows byte-identical).

### H1b cost-quadrant gate table

25/25 cells match the independent formula within 1e-9. Observed reward table
(rows completion, columns cost cell):

| completion | cost (0,0) | cost (1000,1) | cost (3000,3) | cost (10000,3600) | cost (20000,7200) |
|---|---|---|---|---|---|
| 0.0 | 0.000000 | -0.100278 | -0.300833 | -1.000000 | -1.000000 |
| 0.25 | 0.250000 | 0.174792 | 0.024375 | -0.500000 | -0.500000 |
| 0.5 | 0.500000 | 0.449861 | 0.349583 | 0.000000 | 0.000000 |
| 0.75 | 0.750000 | 0.724931 | 0.674792 | 0.500000 | 0.500000 |
| 1.0 | 1.000000 | 1.000000 | 1.000000 | 1.000000 | 1.000000 |

High return banks 1.0 at every cost; low return plus high cost banks
−0.300833 / −1.0; completion 0.5 pays the cost on its headroom. **PASS.**

### H1c discriminative power against ground-truth stage progress

Real-sample scenarios (clean, stage-3 decoy, stage-2 defect, stage-1
defect) across 4 seeds: n = 36 priced step rows, Spearman
rho = **0.854242** (threshold ≥ 0.7, n ≥ 12). Credit levels
observed: [-0.30083333333333334, 0.47966666666666663, 0.8699166666666667, 1.0]. **PASS.**

## H2 — reward learning

### H2a dose-response

| r | p=(r+1)/3 | final mean | final gap | var start | var end | directional | variance shrinks |
|---|---|---|---|---|---|---|---|
| 1.0 | 0.666667 | 0.65625 | 0.010417 | 0.061728 | 0.006836 | True | True |
| 0.6 | 0.533333 | 0.53125 | 0.002083 | 0.062469 | 0.007546 | True | True |
| 0.0 | 0.333333 | 0.34375 | 0.010417 | 0.061728 | 0.006836 | True | True |
| -0.5 | 0.166667 | 0.1875 | 0.020833 | 0.059414 | 0.004616 | True | True |

**PASS** — monotone convergence toward p and strict variance shrinkage for
all four r values; maximum final gap 0.0208.

### H2b scripted three-arm bench (loop / frozen / bare)

Shipped repeat-miss bench, 8 rounds, dead-family seed set
(23, 39, 46, 55, 71, 82, 94, 112):

| arm | repeat misses per 100 (mean [95% CI]) | mean cumulative curve (8 rounds) |
|---|---|---|
| loop | 25.0000 [15.6250, 32.8125] | [0.0, 0.38, 0.62, 1.0, 1.12, 1.25, 1.75, 2.0] |
| frozen | 87.5000 [87.5000, 87.5000] | [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0] |
| bare | 17.1875 [3.1250, 29.6875] | [0.0, 0.38, 0.38, 0.62, 0.75, 1.0, 1.25, 1.38] |

Per-seed repeat misses:

| seed | loop | frozen | bare |
|---|---|---|---|
| 23 | 2 | 7 | 0 |
| 39 | 3 | 7 | 0 |
| 46 | 2 | 7 | 4 |
| 55 | 3 | 7 | 2 |
| 71 | 2 | 7 | 0 |
| 82 | 1 | 7 | 2 |
| 94 | 0 | 7 | 0 |
| 112 | 3 | 7 | 3 |

Base-rate control seed 20261201: misses 0/0/0 (all zero — the bench's
fixed per-round seed makes every arm tie when the first draw is not the dead
family).

Bare oracle mismatch: **45 of 64** bare rounds that actually drew
the dead family received a non-fail oracle verdict, because the bare probe
oracle samples the Policy face instead of the flat uniform face.

Verdict: loop beats frozen with a separated CI (25.0 vs 87.5 per 100;
frozen − loop CI lower bound 54.7), frozen stays at the linear ceiling;
**the issue order `loop ≤ frozen ≤ bare` FAILS** because bare undercounts
its own dead draws (17.2 per 100 instead of 87.5).

### H2b real-sample three-arm ablation (engagement)

Multi-chain engagement on the packed sample: 12 chains per engagement,
8 seeds, three operator arms. The drawn family decides the artifact
outcome (dynamic-trace solves through the real verify; the dead arm walks
the real self-check-passing decoy path and the container rejects; every
other family writes a wrong serial).

| metric | loop | frozen | bare |
|---|---|---|---|
| success rate | 0.4896 [0.4167, 0.5625] | 0.2500 [0.1771, 0.3333] | 0.2500 [0.1771, 0.3333] |
| repeat miss per 100 | 15.6250 [11.4583, 19.7917] | 26.0417 [19.7917, 34.3750] | 26.0417 [19.7917, 34.3750] |
| late dead-arm share | 0.2083 [0.1042, 0.3125] | 0.4167 [0.2917, 0.5625] | 0.4167 [0.2917, 0.5625] |
| time to first solve (chains) | 3.1250 [2.2500, 4.3750] | 4.2500 [2.7500, 5.7500] | 4.2500 [2.7500, 5.7500] |
| success shift after a solved chain | 0.0309 [0.0235, 0.0395] | 0 | 0 |
| failure shift after a failed chain | -0.0610 [-0.0675, -0.0543] | 0 | 0 |
| max abs operator shift | 0.106301 | 0 | 0 |

Frozen and bare produce identical summaries (`frozen_equals_bare = True`): with an empty opening posterior store the
frozen posterior arm and the bare uniform arm draw from the same uniform
prior, since the policy draw does not consume the seeded intake prior.
The control columns share identical per-seed values; their intervals are
shown from the frozen bootstrap stream.

Loop per-seed:

| seed | success | late success | repeat miss/100 | late dead share | success shift | failure shift |
|---|---|---|---|---|---|---|
| 106 | 0.416667 | 0.5 | 25.0 | 0.166667 | 0.040644 | -0.056171 |
| 111 | 0.333333 | 0.333333 | 8.333333 | 0.0 | 0.044356 | -0.044125 |
| 113 | 0.666667 | 0.666667 | 8.333333 | 0.333333 | 0.018631 | -0.067411 |
| 116 | 0.583333 | 0.5 | 8.333333 | 0.166667 | 0.021457 | -0.074158 |
| 120 | 0.5 | 1.0 | 16.666667 | 0.0 | 0.022057 | -0.059727 |
| 121 | 0.583333 | 0.5 | 16.666667 | 0.333333 | 0.022551 | -0.069861 |
| 127 | 0.5 | 0.5 | 16.666667 | 0.166667 | 0.025136 | -0.066498 |
| 135 | 0.333333 | 0.333333 | 25.0 | 0.5 | 0.05274 | -0.049746 |

Verdict: loop success 0.490 vs 0.250 controls (loop − frozen CI lower bound
0.156), repeat-miss 15.6 vs 26.0 per 100, frozen == bare. The absolute
late dead-arm ceiling (≤ 0.20) is narrowly **FAILED** at 0.2083 (see
UNEXPECTED / FAIL).

### H2c multi-chain operator mix shift

- after a solved chain the successful arm's selection probability rises: 0.0309 [0.0235, 0.0395] (threshold ≥ 0.01, CI > 0) — PASS;
- after a failed chain the failed arm's probability falls: -0.0610 [-0.0675, -0.0543] (threshold ≤ −0.02, CI < 0) — PASS;
- frozen and bare show exactly zero operator shift — PASS;
- time to first solve: loop 3.1250 [2.2500, 4.3750] vs control 4.2500 [2.7500, 5.7500] (paired CI lower bound 0.25) — PASS;
- no decoy lock-in: late dead-arm share 0.2083 vs the 0.20 ceiling —
  narrowly **FAILED** (controls are 0.4167; the paired separation passes).

### H2d placebo

Shuffled reward-arm association (C off, R on) minus the no-learning
control: 0.0271 [-0.0021, 0.0531]. Threshold: |mean| ≤ 0.05 and CI upper ≤ 0.05. The mean
(0.027083) is inside the bound, but the CI upper bound (0.053125)
exceeds 0.05 by 0.0031 — **FAIL** (8 of 12 pairwise seeds positive;
the same weak positive appeared as P(010) > P(000) in the matrix).

## H3 — regret yardstick and effect

### H3a curve discrimination

- learner (C+R) cumulative belief regret: 13.2718 [12.8045, 13.8203]
- uniform control cumulative belief regret: 19.9488 [19.8666, 20.0351]
- ratio: **0.665293** (threshold ≤ 0.8); uniform − learner: 6.6770 [6.2237, 7.0810]
- learner early − late belief regret: {'hi': 0.079797, 'lo': 0.056732, 'mean': 0.06874, 'n': 12}
- uniform late/early ratio: 0.996987

Cumulative belief regret curve (mean over 12 seeds, every 10 decisions):

| decision | 10 | 20 | 30 | 40 | 50 | 60 | 70 | 80 |
|---|---|---|---|---|---|---|---|---|
| learner | 2.31 | 4.27 | 5.93 | 7.52 | 8.98 | 10.38 | 11.75 | 13.27 |
| uniform | 2.49 | 5.01 | 7.50 | 9.99 | 12.46 | 14.95 | 17.42 | 19.95 |

**PASS** — learner curve is sublinear (ratio 0.665), the uniform control
stays linear (late/early 0.997), both threshold families separated.

### H3b calibration error under a confidently-wrong prior

Eight prior rows at the top rail credited to the worst claim (`C-003`)
across every family; early = index < 20, late = last 20 decisions.

| metric | injected | control |
|---|---|---|
| early signed calibration error | 0.447888 | 0.22192 |
| late signed calibration error | 0.209433 | 0.183356 |
| late absolute calibration error | 0.209433 | 0.183356 |
| early bad-claim share | 0.575 | 0.308333 |
| late bad-claim share | 0.2625 | 0.254167 |

Early excess over control: 0.2260 [0.2025, 0.2493]; healing delta
(early − late signed): 0.2385 [0.2208, 0.2540]; late absolute error CI:
0.2094 [0.1999, 0.2190]. **PASS** on all six checks — the wrong prior spikes
the calibration error, then heals as real outcomes warm the cells, and the
selector releases the bad claim.

### H3c convergence toward the post-hoc oracle bound

- online belief regret early → late: 0.213263 → 0.144524 (early − late CI lower bound 0.0567);
- post-hoc oracle gap (best family mean reward − learner mean reward)/3: 0.128188;
- mean |late online regret − oracle gap|: **0.01873** (≤ 0.05);
- late true regret against the known oracle: 0.04506 (≤ 0.06).

**PASS** on all four checks.

### H3d regret–behavior coupling

Top-tertile minus bottom-tertile operator-distribution TV shift after
decisions: 0.0263 [0.0212, 0.0311]; per-seed: [0.011618, 0.030941, 0.017067, 0.030065, 0.011064, 0.023925, 0.030168, 0.029992, 0.028099, 0.028162, 0.031648, 0.042728]
Frozen control maximum absolute shift: 0.0.
**PASS** — high-regret decisions are followed by larger operator shifts;
the frozen control shows none.

## Extension 1 — 2^3 ablation matrix and super-additivity

| arm (CRG) | success rate (mean [95% CI]) |
|---|---|
| 000 | 0.2396 [0.2177, 0.2677] |
| 001 | 0.2396 [0.2177, 0.2687] |
| 010 | 0.2667 [0.2448, 0.2875] |
| 011 | 0.2667 [0.2448, 0.2865] |
| 100 | 0.2396 [0.2177, 0.2687] |
| 101 | 0.2396 [0.2167, 0.2687] |
| 110 | 0.4604 [0.4260, 0.4979] |
| 111 | 0.4604 [0.4250, 0.4990] |

Single-factor effects (vs 000):

| factor | delta |
|---|---|
| C | 0.0000 [0.0000, 0.0000] |
| G | 0.0000 [0.0000, 0.0000] |
| R | 0.0271 [-0.0010, 0.0552] |
| all (111 − 000) | 0.2208 [0.1875, 0.2583] |
| sum of single deltas | 0.027083 |
| super-additivity gap | 0.1938 [0.1688, 0.2219] |

Pairwise interactions:

| interaction | estimate (mean [95% CI]) |
|---|---|
| CG | 0.0000 [0.0000, 0.0000] |
| CR | 0.1938 [0.1677, 0.2208] |
| RG | 0.0000 [0.0000, 0.0000] |

Leave-one-out value (111 minus the arm with factor i off):

| factor | estimate (mean [95% CI]) |
|---|---|
| C | 0.1938 [0.1667, 0.2219] |
| G | 0.0000 [0.0000, 0.0000] |
| R | 0.2208 [0.1885, 0.2583] |

G pairs (G=1 vs G=0 twin, per seed): all four pairs identical (max abs
difference 0.0). The wiring probe reports append consumers
['scripts/event_loop.py'] and behavioral consumers
[] — the regret scoreboard is a
pure read face, so the G factor collapses exactly as pre-registered.

**A verdict:** credit only equals bare (exact, diff 0.0) — PASS;
C+R beats C and R with separated CIs — PASS; leave-one-out C = 0.194 and
R = 0.221 — PASS; leave-one-out G = 0.0 — collapse recorded; the issue's
`P(111) > P(110)` is **FAIL** (0.4604 vs 0.4604, CI [0, 0]) because of the
G collapse; `P(010) ≤ P(000)` is **FAIL** at the point estimate (0.2667 vs
0.2396, CI [−0.001, 0.055]).

**B verdict: PASS** — Delta_all 0.2208 exceeds the sum of single effects
0.0271 by 0.1938 [0.1688, 0.2219]; the C × R interaction is 0.1938
[0.1677, 0.2208]; C × G and R × G are exactly 0.

## Extension 2 — noise, failure, surprise

### Credit misattribution sweep

| eps | full shuffle success | claim-only (wrong-step) success |
|---|---|---|
| 0.0 | 0.408333 | 0.408333 |
| 0.1 | 0.391667 | 0.372222 |
| 0.3 | 0.341667 | 0.352778 |
| 0.5 | 0.333333 | 0.336111 |
| 1.0 | 0.241667 | 0.291667 |

Bare baseline: 0.219444. Spearman(eps, success)
= −1.0 for both modes; eps=0.5 below eps=0 (0.075 [0.056, 0.092]); eps=1.0
full-shuffle lands 0.022 above bare (within 0.05). The claim-only edge stays
at 0.292 because the family axis still learns. **PASS** on the pre-registered
credit checks.

### Reward noise and attenuation

| eta (flip) | success |
|---|---|
| 0.0 | 0.408333 |
| 0.1 | 0.383333 |
| 0.3 | 0.333333 |
| 0.5 | 0.258333 |

Reward-flip Spearman = −1.0; eta=0.5 lands 0.039 above bare (within 0.05).

| attenuation | success |
|---|---|
| 1.0 | 0.408333 |
| 0.5 | 0.319444 |
| 0.25 | 0.325 |

Attenuation Spearman = 0.5 (**FAIL**, threshold ≥ 0.8): full reward beats
0.25 with a separated CI (delta 0.083 [0.044, 0.122]), but the 0.25 and 0.5
cells are non-monotone (0.325 vs 0.319) — a plateau, not a slope.

### Delayed settlement (K = 3)

Join coverage min = 1.0 (100% of decisions
join after the flush); immediate minus delayed success mean =
[0.0, 0.0, 0.05, 0.016667, 0.033333, -0.016667] (mean 0.01389).
**PASS.**

### Non-stationarity (best arm flips at T = 40)

- shipped adaptive schedule lags: [15, 2, 6, 5, 9, 23, 26, 7, 17, 15, 17, 2] — mean 12.0000 [7.6667, 16.5833] (≤ 15);
- static γ = 1.0 lags: [41, 24, 41, 41, 27, 41, 25, 41, 17, 41, 41, 41] — mean 35.0833 [29.9167, 39.6667];
- paired static − shipped: 23.0833 [15.7500, 29.6667] (CI > 0).

**PASS** — the shipped adaptive schedule re-converges within the bound and
the static decay weight is slower, confirming the predicted weak spot.

### Cold start / sparse evidence

Cold selection probabilities: {'dynamic-trace': 0.333333, 'hypothesis-falsification': 0.333333, 'dead-arm': 0.333333} (spread 0.0);
after one failure the failed arm is 0.262805 and the
minimum arm is 0.262805; after one success the
arm is 0.389457. **PASS.**

### Operational faults

| fault | result |
|---|---|
| duplicate settlement | idempotent=True (step rows 1 → 1, fold unchanged=True) |
| forged settler identity | refused=True (settled=False, step rows=0) |
| out-of-order arrival | join stable=True |
| malformed receipt / orphan row | no crash=True, skipped=1, orphan join=[None, 0] |
| crash mid-chain + resume | no lost/double credit=True (priced rows 0 → 1); same-process redispatch=`intent-in-flight`; recovery=1 |

**PASS** on all five pre-registered operational checks.

## E2E carrier — trajectory bundle

- schema `trajectory-bundle/1316`; byte-identical replay = True (two runs of the same seed).
- digest `2237df3e74b96e41cbb3f2ed7f8397fd91fcbed2deee6109b6fc9e0f9488c843` (committed at
  `docs/benchmarks/value-proof-1319-trajectory-bundle.json`).
- contents: 3 chains, 3 steps,
  3 selection receipts,
  3 policy receipts,
  3 settlement rows,
  regret curve decisions = 3,
  posterior evolution entries = 3.
- no timestamp, uuid or absolute path (projection pinned in the E2E test).

## Pre-registered verdicts

| id | hypothesis | observed | threshold | verdict |
|---|---|---|---|---|
| h1a.l1_attribution | H1a | `{"max_neighbor_delta": 0.0, "steps": [{"attribution_binary": true, "neighbor_delta": 0.0, "neighbor_rows_id...` | `{"max_neighbor_delta": 1e-06, "steps": 3}` | PASS |
| h1b.table | H1b | `{"mismatches": [], "n_cells": 25}` | `{"n_cells": 25, "tolerance": 1e-09}` | PASS |
| h1b.high_return_full | H1b | `true` | `r == 1.0 at all cost cells` | PASS |
| h1b.low_return_negative | H1b | `true` | `r == -cost_term < 0 for completion 0 at (3000, 3)` | PASS |
| h1b.low_return_max_cost | H1b | `true` | `r == -1.0 for completion 0 at (10000, 3600)` | PASS |
| h1b.mid_headroom | H1b | `true` | `r == 0.5 - 0.5 * cost_term` | PASS |
| h1a.l2_attribution | H1a | `{"attributed": 8, "max_leakage": 0.0, "max_rows_identical": true}` | `{"max_leakage": 1e-06, "neighbor_rows_identical": true, "seeds": 8}` | PASS |
| h1c.spearman | H1c | `{"n": 36, "rho": 0.854242}` | `{"n_min": 12, "rho_min": 0.7}` | PASS |
| h2b_real.success_loop_above_controls | H2b_real | `{"loop_minus_bare": {"hi": 0.322917, "lo": 0.15625, "mean": 0.239583, "n": 8}, "loop_minus_frozen": {"hi": ...` | `{"ci": "lower bounds > 0", "diff_min": 0.0}` | PASS |
| h2b_real.late_dead_share | H2b_real | `{"frozen": 0.416667, "frozen_minus_loop": {"hi": 0.3125, "lo": 0.104167, "mean": 0.208333, "n": 8}, "loop":...` | `{"ci": "lower bound of frozen - loop > 0", "loop_max": 0.2}` | FAIL |
| h2b_real.repeat_miss_below_control | H2b_real | `{"hi": 18.75, "lo": 1.041667, "mean": 10.416667, "n": 8}` | `CI lower bound of frozen - loop > 0` | PASS |
| h2b_real.frozen_equals_bare | H2b_real | `{"identical": true}` | `frozen and bare summaries identical` | PASS |
| h2c.success_shift_positive | H2c | `{"hi": 0.039521, "lo": 0.023503, "mean": 0.030947, "n": 8}` | `{"ci": "lower bound > 0", "min": 0.01}` | PASS |
| h2c.failure_shift_negative | H2c | `{"hi": -0.054289, "lo": -0.067462, "mean": -0.060962, "n": 8}` | `{"ci": "upper bound < 0", "max": -0.02}` | PASS |
| h2c.control_shift_zero | H2c | `0.0` | `{"max": 1e-09}` | PASS |
| h2c.time_to_first_solve | H2c | `{"hi": 2.375, "lo": 0.25, "mean": 1.125, "n": 8}` | `CI lower bound of frozen - loop > 0` | PASS |
| h2c.no_decoy_lockin | H2c | `0.208333` | `{"late_dead_share_max": 0.2}` | FAIL |
| h2a.directional | H2a | `true` | `monotone toward p for all r` | PASS |
| h2a.variance_shrinks | H2a | `true` | `strictly decreasing variance for all r` | PASS |
| h2a.convergence | H2a | `0.020833` | `{"final_gap_max": 0.05}` | PASS |
| A.credit_only_no_effect | A | `{"P000": 0.239583, "P100": 0.239583, "diff": 0.0}` | `{"abs_diff_max": 0.02}` | PASS |
| A.reward_without_credit | A | `{"P000": 0.239583, "P010": 0.266667}` | `P010 <= P000` | FAIL |
| A.CR_beats_C | A | `{"hi": 0.259375, "lo": 0.190625, "mean": 0.220833, "n": 12}` | `CI lower bound > 0` | PASS |
| A.CR_beats_R | A | `{"hi": 0.223958, "lo": 0.16875, "mean": 0.19375, "n": 12}` | `CI lower bound > 0` | PASS |
| A.full_beats_CR | A | `{"hi": 0.0, "lo": 0.0, "mean": 0.0, "n": 12}` | `CI lower bound > 0` | FAIL |
| A.loo_C | A | `{"hi": 0.222917, "lo": 0.166667, "mean": 0.19375, "n": 12}` | `CI lower bound > 0` | PASS |
| A.loo_R | A | `{"hi": 0.258333, "lo": 0.1875, "mean": 0.220833, "n": 12}` | `CI lower bound > 0` | PASS |
| A.loo_G_collapse | A | `{"hi": 0.0, "lo": 0.0, "mean": 0.0, "n": 12}` | `{"abs_max": 0.001}` | PASS |
| A.g_collapse_streams | A | `true` | `max abs per-seed difference == 0` | PASS |
| A.g_wiring_read_face | A | `{"append_consumers": ["scripts/event_loop.py"], "behavioral_consumers": []}` | `behavioral_consumers == []` | PASS |
| B.super_additivity | B | `{"hi": 0.221875, "lo": 0.16875, "mean": 0.19375, "n": 12}` | `CI lower bound > 0` | PASS |
| B.interaction_CR | B | `{"hi": 0.220833, "lo": 0.167708, "mean": 0.19375, "n": 12}` | `CI lower bound > 0` | PASS |
| B.interaction_CG | B | `{"hi": 0.0, "lo": 0.0, "mean": 0.0, "n": 12}` | `{"abs_max": 0.001}` | PASS |
| B.interaction_RG | B | `{"hi": 0.0, "lo": 0.0, "mean": 0.0, "n": 12}` | `{"abs_max": 0.001}` | PASS |
| h3a.learner_lower | H3a | `{"ratio": 0.665293, "uniform_minus_learner": {"hi": 7.080979, "lo": 6.22368, "mean": 6.676988, "n": 12}}` | `{"ci": "lower bound of uniform - learner > 0", "ratio_max": 0.8}` | PASS |
| h3a.sublinear | H3a | `{"hi": 0.079797, "lo": 0.056732, "mean": 0.06874, "n": 12}` | `CI lower bound of early - late > 0` | PASS |
| h3a.uniform_linear | H3a | `{"late_over_early": 0.996987}` | `{"max": 1.1, "min": 0.9}` | PASS |
| h3c.online_converges | H3c | `{"hi": 0.079687, "lo": 0.056688, "mean": 0.06874, "n": 12}` | `CI lower bound of early - late > 0` | PASS |
| h3c.oracle_agreement | H3c | `{"mean_abs_difference": 0.01873, "per_seed": [0.000865, 0.005667, 0.023077, 0.049388, 0.027637, 0.000834, 0...` | `{"max": 0.05}` | PASS |
| h3c.late_true_small | H3c | `0.04506` | `{"max": 0.06}` | PASS |
| h3c.oracle_gap_nonnegative | H3c | `{"max": 0.433118, "min": 0.324862}` | `oracle_gap >= 0` | PASS |
| h3d.coupling | H3d | `{"high_minus_low": {"hi": 0.031053, "lo": 0.021192, "mean": 0.02629, "n": 12}, "per_seed": [0.011618, 0.030...` | `{"ci": "lower bound > 0", "min": 0.0}` | PASS |
| h3d.frozen_no_coupling | H3d | `0.0` | `{"max": 1e-09}` | PASS |
| h2d.placebo_no_improvement | H2d | `{"hi": 0.053125, "lo": -0.002083, "mean": 0.027083, "n": 12}` | `{"abs_diff_max": 0.05, "ci_upper_max": 0.05}` | FAIL |
| h3b.early_spike | H3b | `{"control": 0.22192, "injected": 0.447888}` | `{"min": 0.25}` | PASS |
| h3b.excess_over_control | H3b | `{"hi": 0.249255, "lo": 0.202532, "mean": 0.225968, "n": 12}` | `{"ci": "lower bound > 0", "min": 0.1}` | PASS |
| h3b.heals | H3b | `{"hi": 0.253955, "lo": 0.220825, "mean": 0.238455, "n": 12}` | `{"ci": "lower bound > 0", "min": 0.05}` | PASS |
| h3b.late_bounded | H3b | `{"hi": 0.219044, "lo": 0.199869, "mean": 0.209433, "n": 12}` | `{"max": 0.25}` | PASS |
| h3b.prior_pulls_early | H3b | `0.575` | `{"min": 0.35}` | PASS |
| h3b.no_prior_lockin | H3b | `{"early_share": 0.575, "late_share": 0.2625}` | `{"max": 0.5}` | PASS |
| h2bS.loop_beats_frozen | H2b_scripted | `{"frozen": {"hi": 87.5, "lo": 87.5, "mean": 87.5, "n": 8}, "frozen_minus_loop": {"hi": 71.875, "lo": 54.687...` | `{"ci": "lower bound of frozen - loop > 0", "frozen_expected": 87.5, "loop_max...` | PASS |
| h2bS.frozen_linear | H2b_scripted | `{"mean": 87.5, "per_seed": [87.5, 87.5, 87.5, 87.5, 87.5, 87.5, 87.5, 87.5]}` | `87.5` | PASS |
| h2bS.order_loop_frozen_bare | H2b_scripted | `{"bare": 17.1875, "frozen": 87.5, "loop": 25.0}` | `loop <= frozen and frozen <= bare` | FAIL |
| h2bS.bare_oracle_mismatch | H2b_scripted | `{"dead_rounds": 64, "mismatch_rounds": 45}` | `at least one bare dead round with a non-fail oracle` | PASS |
| h2bS.base_rate_tie | H2b_scripted | `[{"misses": {"bare": 0, "frozen": 0, "loop": 0}, "seed": 20261201}]` | `zero misses per arm on the base-rate control seed` | PASS |
| faults.credit_both_spearman | faults | `-1.0` | `{"max": -0.8}` | PASS |
| faults.credit&#95;claim_spearman | faults | `-1.0` | `{"max": -0.8}` | PASS |
| faults.credit_half_vs_zero | faults | `{"hi": 0.091667, "lo": 0.055556, "mean": 0.075, "n": 6}` | `{"min": 0.0}` | PASS |
| faults.credit_eps1_bare | faults | `{"bare": 0.219444, "diff": 0.022223, "eps1": 0.241667}` | `{"abs_max": 0.05}` | PASS |
| faults.reward_flip_spearman | faults | `-1.0` | `{"max": -0.8}` | PASS |
| faults.reward_flip_half_bare | faults | `{"bare": 0.219444, "diff": 0.038889, "eta_half": 0.258333}` | `{"abs_max": 0.05}` | PASS |
| faults.attenuation_spearman | faults | `0.5` | `{"min": 0.8}` | FAIL |
| faults.attenuation_edge | faults | `{"hi": 0.122222, "lo": 0.044444, "mean": 0.083333, "n": 6}` | `CI lower bound of 1.0 - 0.25 > 0` | PASS |
| faults.delay_join_coverage | faults | `{"mean": 1.0, "min": 1.0}` | `{"min": 1.0}` | PASS |
| faults.delay_degrades | faults | `0.013889` | `mean immediate - delayed >= 0` | PASS |
| faults.nonstationarity_shipped_lag | faults | `{"hi": 16.583333, "lo": 7.666667, "mean": 12.0, "n": 12}` | `{"max": 15.0}` | PASS |
| faults.nonstationarity_static_slower | faults | `{"hi": 29.666667, "lo": 15.75, "mean": 23.083333, "n": 12}` | `CI lower bound of static - shipped > 0` | PASS |
| faults.cold&#95;start_spread | faults | `0.0` | `{"max": 0.001}` | PASS |
| faults.cold&#95;start_exploration | faults | `{"failure_arm_probability": 0.262805, "failure_min_arm_probability": 0.262805, "success_arm_probability": 0...` | `{"min": 0.1, "success_max": 0.95}` | PASS |
| faults.duplicate_settlement | faults | `{"first_priced": true, "first_settled": true, "fold_unchanged": true, "idempotent": true, "second_duplicate...` | `one step row and unchanged fold after a replay` | PASS |
| faults.forged_identity | faults | `{"parked": true, "reason": "identity: settler token 'forged-token' names no environment-recorded launch for...` | `settled False and zero step rows` | PASS |
| faults.out_of_order_join | faults | `true` | `ordered == out_of_order` | PASS |
| faults.missing_receipt_censored | faults | `{"malformed_receipt_appended": true, "n_decisions": 1, "n_receipts": 2, "n_skipped": 1, "no_crash": true, "...` | `no crash, n_skipped == 1, orphan join is (None, 0)` | PASS |
| faults.crash_resume | faults | `{"claim_status_after_crash": "OPEN", "first_steps": 0, "first_terminal": "failed", "in_process_redispatch":...` | `no priced row before resume; exactly one after` | PASS |
| determinism.replay | determinism | `{"digest": "1efbc355b8acbd29d68c7333fc582018beae4ec5a6e693b5b9f7ca2f2778a52a", "identical": true}` | `run(seed) == run(seed) for arms 000 and 110` | PASS |

## UNEXPECTED / FAIL

### Failed pre-registered checks (7 checks in 6 groups)

1. **`h2b_real.late_dead_share` and `h2c.no_decoy_lockin`** — the loop's
   late dead-arm share is 0.2083 against the 0.20 ceiling (controls 0.4167;
   paired frozen − loop CI [0.104, 0.313]). The primary contrast passes;
   the absolute ceiling misses by 0.008. Seeds 113, 121 and 135 still
   carry 0.33–0.50 dead share late: 12 chains are short for full
   operator-mix convergence.
2. **`A.reward_without_credit`** — P(010) 0.2667 vs P(000) 0.2396
   (difference +0.027, CI [−0.001, 0.055]): the point direction is
   violated, but the CI includes 0 and 8 of 12 seeds moved up, so this is
   a weak positive, not a confident reversal. Possible mechanism: the
   shuffled-credit arm still runs belief-draw claim selection instead of
   cold rotation, giving slightly more exploration of the good claim.
3. **`A.full_beats_CR`** — P(111) = P(110) = 0.4604 exactly (CI [0, 0]).
   The G factor collapsed as pre-registered: the shipped regret scoreboard
   has no behavioral consumer, so the regret-tuned next-chain path does
   not exist in the shipped wiring. Recorded, not fudged.
4. **`h2d.placebo_no_improvement`** — placebo − bare = +0.0271 with CI
   [−0.002, 0.053]; the CI upper bound (0.053) exceeds the 0.05 bound by
   0.003 (same effect as item 2). Not a confident spurious gain, but the
   pre-registered bound is missed.
5. **`h2bS.order_loop_frozen_bare`** — loop 25.0 ≤ frozen 87.5 passes, but
   frozen ≤ bare fails: bare reads 17.2 per 100 because its probe oracle
   samples the Policy face while the actual draw is flat uniform; 45 of
   64 dead-family bare rounds got a non-fail oracle. Frozen and bare are
   the same uniform draw on an empty opener; the defect is in the bench's
   bare oracle, not in learning.
6. **`faults.attenuation_spearman`** — the attenuation curve is
   non-monotone at the tail (1.0 → 0.408, 0.5 → 0.319, 0.25 → 0.325;
   Spearman 0.5 < 0.8). Attenuation below 0.5 saturates into a plateau
   rather than degrading further.

### Surprise ledger

| id | observed | evidence |
|---|---|---|
| decoy_lock_in | False | `{'hi': 0.3125, 'lo': 0.104167, 'mean': 0.208333, 'n': 8}` |
| high_noise_worse_than_bare | False | `{'bare': 0.219444, 'high_noise_edges': [0.241667, 0.258333]}` |
| negative_learning | False | `{'P100': 0.239583, 'P111': 0.460417}` |
| non_monotonic_degradation | False | `{'eps': [0.0, 0.1, 0.3, 0.5, 1.0], 'success': [0.408333, 0.391667, 0.341667, 0.333333, 0.241667]}` |
| prior_lock_in | False | `{'late_share': 0.2625}` |
| staleness_window | False | `{'hi': 16.583333, 'lo': 7.666667, 'mean': 12.0, 'n': 12}` |
| yardstick_lies | False | `{'post_regret': 0.169576, 'post_success': 0.325, 'pre_regret': 0.167276, 'pre_success': 0.616667}` |

None of the seven pre-registered surprises occurred. The attenuation
plateau and the weak placebo/P(010) positive are the closest observations
and are recorded above.

### Unexpected operational findings

- **`frozen_equals_bare_empty_opener`** — with an empty opening posterior store the frozen posterior arm and the bare uniform arm draw from the same uniform prior (Policy ignores runs/llm-prior.json), so the two control arms coincide Evidence: `{"frozen_equals_bare": true}`
- **`bench_bare_probe_mismatch`** — the bare arm's probe oracle samples Policy over the live store while the actual round draw uses the flat uniform face; the oracle disagrees with the actual family, undercounting repeat misses Evidence: `{"dead_rounds": 64, "mismatch_rounds": 45}`
- **`bench_seed_degeneracy`** — the bench reuses one explicit seed per round with a flat uniform draw, so a non-dead first draw yields zero misses for every arm; frozen and bare coincide when the opening posterior store is empty Evidence: `{"base_rate": [{"bare": 0, "frozen": 0, "loop": 0}]}`
- **`chain_env_abort_leaves_journal`** — ChainEnvironment aborts a failed role act through claims&#95;store.apply('abort_dispatch'), which flips the register status but leaves the dispatch journal; a same-process re-dispatch answers intent-in-flight until the journal is cleared by recovery/abort Evidence: `{"in_process_redispatch": "intent-in-flight", "recovery": {"reasons": ["recovered"], "recovered": 1}}`
- **`wrong_step_variant_edge`** — claim-only (wrong-step) misattribution leaves the family axis learning, so its edge stays above the bare baseline Evidence: `{"bare": 0.219444, "eps1&#95;claim": 0.291667}`

### Predicted weak spots

| weak spot | outcome |
|---|---|
| C misattribution is the most dangerous fault | confirmed: the full-shuffle
  sweep degrades monotonically from 0.408 to 0.242, a larger drop than the
  reward-flip sweep over the same range |
| calibration error is the earliest warning signal | confirmed in the
  injected-prior scenario: early signed error 0.448 vs 0.222 control, then
  healing (−0.238) before the selector releases the bad claim |
| a static decay weight is too slow for fast flip rates | confirmed:
  static γ = 1.0 lag 35.1 vs shipped adaptive 12.0 (delta 23.1 [15.8, 29.7]) |
| missing receipts must be censored and counted | confirmed: malformed
  receipt skipped (n_skipped = 1), orphan row join (None, 0), no crash |

## Remaining scope

- The full 2^3 matrix runs on the L1 scripted arena; the real-sample E2E
  carrier covers the loop / frozen / bare arms, H1a, H1c, H2b-real and
  H2c. A C-switch (attribution shuffle) on the real-sample carrier is not
  implemented; it stays a follow-up along with a multi-seed 2^3 E2E run.
- Field-noise injection on the real sample (LLM worker flakiness beyond
  the crash-resume vehicle, verifier misjudgment rate, cost variance) is
  covered only by the crash-resume and real-defect scenarios; a rate
  sweep of verifier misjudgment is not implemented.
- The scripted bench's bare oracle defect, fixed-seed degeneracy, and the
  chain-env abort leaving the claims&#95;store dispatch journal are recorded
  as findings; no production code was changed in this PR (Gate 4 scope
  discipline). Follow-up cards are proposed in the PR body.
- H2c time-to-first-solve is measured per engagement; a longer
  multi-engagement series would tighten the CI.
- Follow-up cards filed from the findings: #1329 (repeat-miss bench bare
  oracle and seed degeneracy), #1330 (chain-env role-failure abort leaves
  the dispatch journal), #1331 (decide the regret-conditioned pathway).

## Verification

- `uv run pytest tests/test_valueproof_1319.py -n 1 -q` — 21 passed
  (before the runs; contract pins on the pre-registration, arena
  invariants, H1/H2a properties, wiring probe, docker-free faults).
- `uv run pytest tests/test_valueproof_1319_e2e.py -n 1 -q` — 7 passed
  (docker real-sample carrier: counterfactual, progress correlation,
  engagement shifts, decoy path, bundle replay, crash-resume).
- Full run: `uv run python tests/_valueproof_runner1319.py --out
  docs/benchmarks/value-proof-1319-results.json --bundle-out
  docs/benchmarks/value-proof-1319-trajectory-bundle.json` — 68 PASS / 7
  FAIL of 75 checks in 1120s; determinism replay digest
  `1efbc355b8acbd29d68c7333fc582018beae4ec5a6e693b5b9f7ca2f2778a52a`
  reproduced on a separate determinism-only run.
- `uv run python devkit/quality_gates.py 1 3 4 5 6 7 8 9 10 11` — ALL-PASS
  (gates 1 3 4 6 7 8 9 10 11 before commit 1; gate 5 plus review-gate mint).


## Follow-up decision — the G factor is retired (issue 1331, 2027-01-02)

The collapse recorded above is a decision now, not an open question: the
regret scoreboard stays a READ-ONLY face and no regret-conditioned
next-chain pathway is wired. The reward posteriors are the only learning
signal; regret is the yardstick that measures them (curve + calibration
error), never a control input. The read-only contract is recorded in the
`scripts/rlvr/regret.py` module docstring; the wiring-probe pin
(`tests/test_valueproof_1319.py::test_regret_wiring_is_a_read_face`)
keeps `behavioral_consumers == []`. Wiring a regret-conditioned law would
be a new card with its own pre-registration, not a silent wiring.
