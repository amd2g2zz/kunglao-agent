# Value-proof experiment — pre-registration (issue 1319)

This file is the pre-registered prediction record for the rc7 value-proof
experiment: credit attribution, reward feedback, and belief regret. It
was committed together with the experiment harness **before any
pre-registered seed was executed**; the commit ordering (pre-registration
plus harness first, results and report in a later commit) is the evidence.

Machine-readable predictions, thresholds, seed sets and world constants
live in `tests/fixtures/valueproof-1319/preregistration.yaml`; the
harness reads its thresholds from that file. Base commit:
`944cbccadb5dfb5a54f0f6a8a951b2ec8c92aafc`.

## Harness

| Piece | Path |
|---|---|
| L1 scripted arena, bootstrap, pre-registration loader | `tests/_valueproof1319.py` |
| H1 / H2a property experiments | `tests/_valueproof_props_1319.py` |
| 2^3 ablation matrix, super-additivity, G wiring probe | `tests/_valueproof_ablation1319.py` |
| Fault / noise injection and operational faults | `tests/_valueproof_faults1319.py` |
| L2 real-sample carrier (E2E harness faces) | `tests/_valueproof_l2_1319.py` |
| Runner (evaluates thresholds, writes the results doc) | `tests/_valueproof_runner1319.py` |
| Contract pins (fast) | `tests/test_valueproof_1319.py` |
| Real-sample E2E pin (docker) | `tests/test_valueproof_1319_e2e.py` |

Determinism: every RNG is seeded from stable strings; no wall clock, no
uuid and no absolute path enters an emitted artifact; the bootstrap is
seeded (`resamples=2000`, `seed=1319`, percentile 95% CI over seeds).
L1 runs use a deterministic outcome RNG keyed by `(seed, decision index)`,
so matrix arms share common random numbers.

## Layers and seed plan

- **L0** existing unit pins (dose-response, regret scoreboard, settlement gate).
- **L1** scripted known-truth arena over the shipped learning faces:
  three claims `C-001: 0.95, C-002: 0.5, C-003: 0.1`; three method
  families: `dynamic-trace: 0.95`, `hypothesis-falsification: 0.3`,
  and the sticky dead arm at `0.0` (exact arm tokens in the YAML world
  block); decision success probability = claim × arm; step reward
  through `reward_signal.compute_reward` at the E2E role cost (3000
  tokens, 3.0 seconds). Seeds `101..112`, 80 decisions per run; fault
  sweeps use seeds `101..106` and 60 decisions.
- **L2** real-sample E2E carrier over the #1316 packed sample: the first
  eight valid seeds in `[100, 300)` for the three-stage claim sequence
  (`106, 111, 113, 116, 120, 121, 127, 135`); H1c uses the first four.
- **L3** adversarial controls embedded in L1 and L2 (placebo, shuffled
  credit, confidently-wrong prior, decoy arm).
- Scripted three-arm bench: the shipped `scripts/bench_repeat_miss.py`
  over the 8 smallest non-negative seeds whose flat-uniform bare draw is
  the dead family (`23, 39, 46, 55, 71, 82, 94, 112`), 8 rounds, plus
  base-rate control seed `20261201`.

## Hypotheses, expected directions and falsifiers

### H1 — credit correctness

- **H1a counterfactual attribution.** Swap the decisive artifact at
  step k; the credit delta must land on step k's arm only, with zero
  neighbor leakage. L1 uses a three-step chain with three arms (k = 1, 2,
  3); L2 swaps the final stage-3 artifact to the static decoy and
  compares the fold and the neighbor rows across the 8 seeds.
  *Threshold:* L1 3/3 steps and L2 8/8 seeds binary attribution;
  neighbor cell delta ≤ 1e-6; neighbor rows byte-identical.
  *Falsifier:* any non-zero neighbor delta, changed neighbor row, or
  delta on another arm's cell.
- **H1b cost-quadrant table.** Independent formula over completions
  `{0, .25, .5, .75, 1}` × cost cells `{(0,0), (1000,1), (3000,3),
  (10000,3600), (20000,7200)}`: `r = ret − min(1, tokens/10000 +
  seconds/3600) · (1 − clip(ret,0,1))`. High return banks 1.0 at every
  cost; low return plus high cost banks `−cost_term < 0` (saturating at
  −1.0); completion 0.5 pays the cost on its headroom.
  *Threshold:* 25/25 cells within 1e-9; quadrant assertions hold.
  *Falsifier:* any cell diverging from the formula.
- **H1c discriminative power.** Real-sample runs across clean and
  defect scenarios (stage-1 defect, stage-2 defect, stage-3 decoy);
  Spearman correlation between the settled step credit `r_step` and the
  ground-truth stage-progress increment (1 solved, 0 failed).
  *Threshold:* Spearman ρ ≥ 0.7 with ≥ 12 priced rows.
  *Falsifier:* ρ below 0.7 or too few rows.

### H2 — reward learning

- **H2a dose-response.** k = 1..30 identical rewards r ∈
  `{1.0, 0.6, 0.0, −0.5}`; fold at γ = 1.0.
  *Threshold:* posterior mean moves monotonically toward
  `p = (r+1)/3`; Beta variance strictly shrinks; final gap ≤ 0.05.
  *Falsifier:* non-monotone mean, non-shrinking variance, or gap > 0.05.
- **H2b scripted three-arm ablation (loop / frozen / bare).** Shipped
  repeat-miss bench over the dead-family seeds. Expected: the loop's
  repeat-miss curve flattens while the frozen posterior stays at the
  linear ceiling (87.5 per 100), and the issue order `loop ≤ frozen ≤
  bare` holds. *Structural prediction recorded before the run:* the bare
  arm's probe oracle samples `Policy` over the live store while the
  actual draw uses the flat uniform face, so bare's oracle can disagree
  with its actual family and undercount misses; the bench also reuses
  one explicit seed per round, so a non-dead first draw yields zero
  misses for every arm.
  *Threshold:* paired `frozen − loop` CI lower bound > 0; loop mean ≤ 50
  per 100; frozen exactly 87.5; base-rate seed ties at zero;
  mismatch rounds > 0 confirms the structural prediction.
  *Falsifier:* loop not beating frozen, or frozen not at the ceiling.
- **H2b real-sample three-arm ablation.** Multi-chain engagement on the
  real sample (12 chains per engagement, 8 seeds, loop / frozen / bare).
  The drawn family decides the artifact outcome: `dynamic-trace` solves
  through the real verify, the dead arm walks the real decoy path (its
  self-check key matches, the container verify rejects), every other
  family writes a wrong serial.
  *Threshold:* loop success > frozen and > bare (paired CI lower bound >
  0); loop late dead-arm share ≤ 0.20 and below frozen; loop repeat-miss
  per 100 below frozen; frozen and bare coincide on a cold opener
  (documented collapse). *Falsifier:* no separated success gap, or late
  decoy share not below the ceiling.
- **H2c multi-chain operator mix shift.** After a solved chain the
  successful arm's selection probability rises; after a failed chain the
  failed arm's probability falls; controls show zero shift; the loop's
  time-to-first-solve is shorter. *Threshold:* mean success shift ≥ 0.01
  with CI lower bound > 0; mean failure shift ≤ −0.02 with CI upper
  bound < 0; control shift ≤ 1e-9; `frozen − loop` time-to-first-solve
  CI lower bound > 0. *Falsifier:* any shift wrong-signed or controls
  shifting.
- **H2d placebo.** Shuffled attribution (C off, R on) versus the
  no-learning control. *Threshold:* `|P(placebo) − P(bare)| ≤ 0.05` and
  the CI upper bound ≤ 0.05. *Falsifier:* a systematic placebo gain.

### H3 — regret yardstick and effect

- **H3a curve discrimination.** Learner (110) versus uniform control
  (000), 12 seeds × 80 decisions. *Threshold:* learner cumulative belief
  regret ≤ 0.8 × uniform, `uniform − learner` CI lower bound > 0;
  learner early − late belief regret CI lower bound > 0; uniform
  late/early ratio in [0.9, 1.1]. *Falsifier:* learner curve not
  sublinear or CIs overlapping zero.
- **H3b calibration error under a confidently-wrong prior.** Eight
  prior rows at the top rail (r = 2.0) credited to the worst claim
  `C-003` across every family. *Threshold:* early (index < 20) signed
  calibration error on bad-claim decisions ≥ 0.25 and ≥ 0.10 above
  control with CI lower bound > 0; early − late signed error ≥ 0.05
  with CI lower bound > 0; late absolute error ≤ 0.25; early bad-claim
  share ≥ 0.35 and late share ≤ 0.50 and below early (no prior
  lock-in). *Falsifier:* no spike, no excess over control, or no
  healing.
- **H3c convergence toward the post-hoc oracle bound.** *Threshold:*
  late online belief regret below early with CI lower bound > 0; mean
  `|late online regret − oracle gap / 3| ≤ 0.05` (the post-hoc best
  family mean reward minus the learner mean reward in image units);
  late true regret against the known oracle ≤ 0.06. *Falsifier:* no
  decline or divergence from the oracle gap.
- **H3d regret–behavior coupling.** Top-tertile regret decisions vs
  bottom-tertile: mean operator-distribution TV shift difference.
  *Threshold:* high − low shift ≥ 0 with CI lower bound > 0; frozen
  control shift ≤ 1e-9. *Falsifier:* no coupling.

### Extension 1 — 2^3 ablation matrix, super-additivity, E2E

Arms: all 8 bit strings of `CRG`. C ON = settlement credits land on the
producing arm/claim; OFF = attribution destroyed (family and claim
shuffled within the decision's candidate support, magnitude preserved).
R ON = settled step rewards observed into the posterior; OFF = no row
written (posterior frozen). G ON = the shipped Phase-2
regret-conditioned next-chain path; OFF = posterior-only selection.

**G-factor caveat (recorded before running):** the shipped
`rlvr.regret` scoreboard is a pure read face (the receipt append in
`event_loop` plus the read-only `RegretCurve`; no consumer shapes a
decision and estimator outputs are pinned out of prompt construction).
The G factor is therefore predicted to collapse: G=1 arms duplicate
G=0 arms and the leave-one-out G delta is exactly 0. This is recorded
as a documented outcome, not fudged; `P(111) > P(110)` is expected to
fail for that reason.

- **A. Matrix directions.** `P(100) ≈ P(000)` (|diff| ≤ 0.02);
  `P(010) ≤ P(000)`; `P(110) > P(100)` and `P(110) > P(010)` (CI lower
  bound > 0); `P(111) > P(110)` (expected FAIL via G collapse);
  leave-one-out C and R > 0 with CI lower bound > 0, leave-one-out G
  |delta| ≤ 0.001; every G=1 arm duplicates its G=0 twin per seed;
  the wiring probe finds no behavioral consumer.
  *Falsifier:* any expected direction failing its pre-registered CI;
  leave-one-out C or R indistinguishable from 0.
- **B. Super-additivity.** `Delta_all = P(111) − P(000)`;
  `Delta_i = P(i only) − P(000)`. `Delta_all > sum_i Delta_i` with a
  bootstrap CI lower bound > 0; pairwise `I_CR > 0` with CI lower bound
  > 0; `I_CG` and `I_RG` vanish (|mean| ≤ 0.001). *Falsifier:* the
  super-additivity gap or the C × R interaction CI including 0.
- **C. E2E test.** The real-sample engagement (above) is the measurement
  vehicle; the trajectory bundle (`trajectory-bundle/1316`: chains, step
  ledger, selection receipts, policy receipts, settlement rows, regret
  curve, posterior evolution) is emitted for a baseline run and must
  replay byte-identically with no wall clock, uuid or absolute path.

### Extension 2 — noise, failure, surprise

- **Credit misattribution sweep** (full attribution shuffle): eps ∈
  `{0, 0.1, 0.3, 0.5, 1.0}`; *threshold:* Spearman(eps, success) ≤ −0.8;
  eps = 0.5 below eps = 0 (CI lower bound > 0); `|eps=1.0 − bare| ≤
  0.05`. Wrong-step variant (claim-only shuffle, eps ∈ `{0, 0.3, 0.5,
  1.0}`): monotone Spearman ≤ −0.8; the edge is recorded because the
  family axis still learns.
- **Reward noise.** Outcome flip rate η ∈ `{0, 0.1, 0.3, 0.5}`:
  Spearman(η, success) ≤ −0.8 and `|η=0.5 − bare| ≤ 0.05`. Success
  reward attenuation ∈ `{1.0, 0.5, 0.25}`: Spearman(attenuation, success)
  ≥ 0.8 and full reward beats 0.25 (CI lower bound > 0).
- **Delayed settlement** K = 3 decisions: the decision id join lands
  100% (min coverage 1.0); delayed does not beat immediate.
- **Operational faults:** duplicate settlement idempotent (one step row,
  unchanged fold); forged settler identity refused with zero credit;
  out-of-order arrival yields the identical join; a malformed receipt is
  skipped and censored (n_skipped == 1, orphan join `(None, 0)`, no
  crash); crash mid-chain then recovery/resume loses no credit and
  doubles none.
- **Non-stationarity:** best arm flips at T = 40 (claims neutral,
  `dynamic-trace 0.95 → 0.15` and `hypothesis-falsification 0.15 → 0.95`).
  Adaptation lag = decisions until a 10-decision window picks the new
  best arm ≥ 6 times. *Threshold:* shipped adaptive lag ≤ 15; static
  γ = 1.0 lag exceeds the shipped lag with CI lower bound > 0.
  *Falsifier:* shipped lag > 15 (staleness) or static not slower.
- **Cold start / sparse:** cold selection is uniform (spread ≤ 0.001);
  one failure leaves every arm > 0.1; one success leaves the arm < 0.95.
- **Decoy / adversarial:** no decoy lock-in (loop late dead-arm share ≤
  0.20); no prior lock-in (H3b); the real decoy path passes self-check
  and fails verify; the injected wrong prior heals.

## Pre-registered surprise ledger

Findings that would contradict the program's default expectations:

| id | surprise |
|---|---|
| `non_monotonic_degradation` | noise acts as exploration and improves learning |
| `negative_learning` | P(full) < P(credit-only) — misattribution amplified into confident wrong beliefs |
| `yardstick_lies` | regret/calibration improves while success drops under distribution shift |
| `decoy_lock_in` | the sampler converges on the honeypot arm |
| `high_noise_worse_than_bare` | at high noise the loop is worse than bare — argues for a noise-gated update |
| `staleness_window` | the recentness weight is too slow for the flip rate |
| `prior_lock_in` | the confidently-wrong prior locks the selector |

## Predicted weak spots (stated before running)

- Credit misattribution (C) is the most dangerous fault — reward
  amplifies wrong attribution.
- Calibration error is the earliest warning signal of misattribution.
- A static decay weight is too slow for fast flip rates.
- Missing receipts must be censored and counted, never silently dropped.
