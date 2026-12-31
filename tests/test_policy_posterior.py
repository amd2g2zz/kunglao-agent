# -*- coding: utf-8 -*-
"""tests/test_policy_posterior.py — the segment-2 posterior contract:
one posterior, one scenario key, one update rule, open candidates.

Pins:

  a. N failures monotonically lower the cell mean; alpha+beta grows in N
     past the old 10-pseudo-count ceiling (the anchor cap must never
     bind the LOCAL cell's own evidence — the acceptance floor
     mean < 0.01, std < 0.02 at N=1000 replaces the pre-fix
     0.1008/0.091 plateau).
  b. scenario isolation: a scenario's local cell is not suppressed by
     another scenario beyond the capped anchor (the foreign-scenario
     family mass enters only as min(SHRINK_CAP, n_anchor) pseudo-counts,
     so the isolated scenario's evidence total stays at the
     prior-plus-cap bound while the observed scenario's total grows
     unboundedly).
  c. purity: with a fixed seed, read-only operations do not change the
     next draw; identical seeds replay identical draw sequences.
  d. open vocabulary: an unregistered but TOKEN-valid proposed arm
     enters the candidate set with selection probability > 0, and an arm
     observed in q_cells or declared by the running rollout joins the
     candidate support without any registry edit.
  e. canonical merge: two proposals with the same canonical token
     resolve to ONE arm (candidate dedupe), and one arm's evidence
     spread over its sub-cells pools into the single family-grain
     posterior at the scenario (sub-cell pooling).
  f. horizontal-scale pin: the same reward repeated moves the cell mean
     monotonically toward its p = (r+1)/3 image.
  g. isolation pin: rows at other anchors/families never change a cell's
     banked (success, failure) masses.
  h. receipt persistence: a workspace-backed sample appends the full
     selection receipt to the decision ledger with decision_id, seed and
     the code version.
  i. prompt purity: no prompt-construction face formats posterior
     alpha/beta values into text (grep pin).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(SCRIPTS),):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import q_cells  # noqa: E402
from rlvr import state as ssig  # noqa: E402
from rlvr.policy import Policy  # noqa: E402

S1 = "a" * 12
S2 = "b" * 12
FAM_A = "static-decompile"
FAM_B = "dynamic-trace"
OPEN_ARM = "custom-smt-trace"
AK = f"{FAM_A}|facts_snapshot|none|0"


def _step_row(sig: str, arm_key: str, r: float, cost: float | None = None,
              ts: str = "2026-12-30T00:00:00Z") -> dict:
    """The single observation model's row shape: one row = one step
    reward (scenario_sig, arm_key, r_step, cost). Kindless: the fold
    banks every kindless settled row, never bookkeeping kinds."""
    return {"schema": q_cells.OBS_SCHEMA, "ts": ts,
            "source": "settlement", "signature_hash": sig,
            "method_family": q_cells.family_of_action(arm_key),
            "arm_key": arm_key, "credit": r, "cost_t": cost}


def _store(rows):
    return q_cells.InMemoryStore(rows)


def _mean(fold_view, sig: str, fam: str) -> float:
    a, b = q_cells.cell_posterior(fold_view, sig, fam)
    return a / (a + b)


def _beta_std(a: float, b: float) -> float:
    var = (a * b) / ((a + b) ** 2 * (a + b + 1.0))
    return var ** 0.5


# ------------------------------------------------------------- (a)

def test_failures_lower_the_mean_monotonically_without_a_ceiling():
    rows = [_step_row(S1, AK, -1.0) for _ in range(1000)]
    means = []
    totals = []
    for n in (1, 5, 20, 100, 1000):
        fold_view = q_cells.fold(_store(rows[:n]), gamma=1.0)
        a, b = q_cells.cell_posterior(fold_view, S1, FAM_A)
        means.append(a / (a + b))
        totals.append(a + b)
    assert all(x > y for x, y in zip(means, means[1:])), means
    assert all(x < y for x, y in zip(totals, totals[1:])), totals
    # the 10-pseudo-count ceiling is gone: local evidence grows past it
    assert totals[-1] > 10.0
    # the acceptance floor: N=1000 failures land far below the old
    # 0.1008/0.091 plateau
    a, b = q_cells.cell_posterior(q_cells.fold(_store(rows), gamma=1.0),
                                  S1, FAM_A)
    assert a / (a + b) < 0.01
    assert _beta_std(a, b) < 0.02


# ------------------------------------------------------------- (b)

def test_foreign_scenario_suppression_is_capped_at_the_anchor():
    rows = [_step_row(S1, AK, -1.0) for _ in range(1000)]
    fold_view = q_cells.fold(_store(rows), gamma=1.0)
    a_obs, b_obs = q_cells.cell_posterior(fold_view, S1, FAM_A)
    a_iso, b_iso = q_cells.cell_posterior(fold_view, S2, FAM_A)
    # the observed scenario outgrew the cap; the isolated one cannot
    assert a_obs + b_obs > 10.0
    # the isolated scenario's evidence total sits at the cap bound:
    # BASE(2) + min(SHRINK_CAP, n_anchor) — never the foreign total
    assert a_iso + b_iso <= 2.0 + q_cells.SHRINK_CAP + 1e-9
    # ... and its mean stays above the observed scenario's collapse
    assert a_iso / (a_iso + b_iso) > a_obs / (a_obs + b_obs)


def test_scenario_local_mass_pools_across_sub_cells():
    """A family's sub-cells at ONE scenario pool into the family-grain
    local mass (the bare-family cell no writer banks is not the read)."""
    rows = [_step_row(S1, AK, 1.0) for _ in range(4)]
    rows += [_step_row(S1, f"{FAM_A}|other-recipe|none|0", 1.0)
             for _ in range(4)]
    fold_view = q_cells.fold(_store(rows), gamma=1.0)
    a, b = q_cells.cell_posterior(fold_view, S1, FAM_A)
    # 8 settled successes: p = 2/3 per row -> local (16/3, 8/3); the
    # leave-one-out anchor is empty (the local mass IS the family mass)
    assert a == pytest.approx(1.0 + 16.0 / 3.0)
    assert b == pytest.approx(1.0 + 8.0 / 3.0)


# ------------------------------------------------------------- (c)

def test_fixed_seed_reads_do_not_move_the_next_draw(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    control = Policy(store=_store([]), seed=20261230)
    subject = Policy(store=q_cells.JSONLQStore(ws), seed=20261230)
    args = {"candidates": [FAM_A, FAM_B], "decision_id": "dec-pure"}
    first_c = control.sample(S1, **args)
    first_s = subject.sample(S1, **args)
    assert first_c["family"] == first_s["family"]
    # the read-only faces: ledger projections + a fresh fold + a
    # scenario re-key must all leave the draw sequence untouched
    assert q_cells.settlement_rows(ws) == []
    assert q_cells.dispatch_rows(ws) == []
    q_cells.fold(q_cells.JSONLQStore(ws))
    ssig.scenario_signature(ws)
    second_c = control.sample(S1, **args)
    second_s = subject.sample(S1, **args)
    assert second_c["family"] == second_s["family"], (
        "a read-only face moved the next draw")


def test_same_seed_policies_replay_identical_sequences():
    rows = [_step_row(S1, AK, 1.0) for _ in range(3)]
    draws = []
    for _ in range(2):
        p = Policy(store=_store(rows), seed=77)
        draws.append([p.sample(S1, candidates=[FAM_A, FAM_B])["family"]
                      for _ in range(5)])
    assert draws[0] == draws[1]


# ------------------------------------------------------------- (d)

def test_unregistered_token_enters_the_candidate_set(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    from method_families import candidate_support, validate_method_family
    assert validate_method_family(OPEN_ARM, ws) == (True, "")
    assert OPEN_ARM not in candidate_support(ws)
    # one observed arm: the support opens without a registry edit
    q_cells.observe_step_reward(ws, S1, f"{OPEN_ARM}|facts_snapshot|none|0",
                                1.0)
    assert OPEN_ARM in candidate_support(ws)
    p = Policy(store=q_cells.JSONLQStore(ws), seed=5)
    receipt = p.sample(S1, candidates=[FAM_A, OPEN_ARM],
                       decision_id="dec-open-arm")
    assert OPEN_ARM in receipt["candidates"]
    assert receipt["candidates"][OPEN_ARM]["selection_probability"] > 0.0


def test_rollout_declared_arm_joins_the_support(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    from method_families import candidate_support
    from rlvr import rollout_chain
    out = rollout_chain.write_pending(ws, decision_id="dec-open",
                                      claim="C-001", family=OPEN_ARM,
                                      signature=S1)
    assert out["written"], out
    assert OPEN_ARM in candidate_support(ws)


# ------------------------------------------------------------- (e)

def test_same_canonical_token_resolves_to_one_arm():
    p = Policy(store=_store([]), seed=1)
    receipt = p.sample(S1, candidates=["  custom-smt-trace  ",
                                       "custom-smt-trace"])
    names = sorted(receipt["candidates"])
    assert names == [OPEN_ARM], names


def test_sub_cell_evidence_pools_into_one_family_posterior():
    rows = ([_step_row(S1, f"{FAM_A}|r1|none|0", 1.0) for _ in range(2)]
            + [_step_row(S1, f"{FAM_A}|r2|v1|1", 1.0) for _ in range(2)])
    fold_view = q_cells.fold(_store(rows), gamma=1.0)
    # the keyed read: own cell only + the capped leave-one-out anchor
    # (n_anchor = 2, m = 7/12, w = 2 -> alpha = 1 + 7/6 + 4/3)
    a_keyed, b_keyed = q_cells.cell_posterior(
        fold_view, S1, FAM_A, arm_key=f"{FAM_A}|r1|none|0")
    assert a_keyed == pytest.approx(3.5)
    assert b_keyed == pytest.approx(2.5)
    # the family-grain read pools every sub-cell: local (8/3, 4/3),
    # the anchor is empty
    a_fam, b_fam = q_cells.cell_posterior(fold_view, S1, FAM_A)
    assert a_fam == pytest.approx(1.0 + 8.0 / 3.0)
    assert b_fam == pytest.approx(1.0 + 4.0 / 3.0)


# ------------------------------------------------------------- (f)

def test_repeated_reward_converges_monotonically_toward_its_p():
    rows = [_step_row(S1, AK, 1.0) for _ in range(40)]
    means = [_mean(q_cells.fold(_store(rows[:n]), gamma=1.0), S1, FAM_A)
             for n in (1, 2, 4, 10, 40)]
    p = 2.0 / 3.0
    assert all(x < y for x, y in zip(means, means[1:])), means
    assert means[-1] == pytest.approx(p, abs=0.02)
    dists = [abs(m - p) for m in means]
    assert all(x > y for x, y in zip(dists, dists[1:])), dists


# ------------------------------------------------------------- (g)

def test_foreign_anchor_and_family_never_move_a_cell():
    base = [_step_row(S1, AK, 1.0), _step_row(S1, AK, 1.0)]
    foreign = ([_step_row(S2, f"{FAM_B}|facts_snapshot|none|0", 1.0),
                _step_row(S1, f"{FAM_B}|facts_snapshot|none|0", -1.0),
                _step_row(S2, AK, -1.0)])
    f_base = q_cells.fold(_store(base), gamma=1.0)
    f_both = q_cells.fold(_store(base + foreign), gamma=1.0)
    cell_base = f_base.cells[(S1, AK)]
    cell_both = f_both.cells[(S1, AK)]
    assert (cell_both.success, cell_both.failure) \
        == (cell_base.success, cell_base.failure)


# ------------------------------------------------------------- (h)

def test_sample_receipt_lands_in_the_decision_ledger(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    p = Policy(ws=ws, seed=11)
    receipt = p.sample(S1, candidates=[FAM_A], decision_id="dec-77")
    assert receipt["decision_id"] == "dec-77"
    assert receipt["receipt_appended"] is True
    from rlvr import consolidated_ledger as cl
    rows = cl.read(ws, "telemetry")
    stamped = [r for r in rows
               if str(r.get("schema") or "") == "policy-decision-receipt/1"]
    assert len(stamped) == 1
    row = stamped[0]
    assert row["decision_id"] == "dec-77"
    assert row["seed"] == 11
    assert row["code_version"]
    assert row["family"] == FAM_A
    assert row["candidates"][FAM_A]["alpha"] >= 1.0


def test_receipt_requires_a_decision_id_when_workspace_backed(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    p = Policy(ws=ws, seed=3)
    with pytest.raises(ValueError):
        p.sample(S1, candidates=[FAM_A])


# ------------------------------------------------------------- (i)

def test_no_posterior_numbers_in_prompt_construction_faces():
    faces = ("scripts/rlvr/compose.py",
             "scripts/strategy_sections.py",
             "scripts/rlvr/decision_context.py")
    pattern = re.compile(
        r"""(\bsampling_alpha\b|\bsampling_beta\b|["']alpha["']|["']beta["'])""")
    hits: list[str] = []
    for rel in faces:
        text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        if pattern.search(text):
            hits.append(rel)
    assert not hits, (
        f"posterior alpha/beta values referenced in prompt-construction "
        f"faces: {hits}")
