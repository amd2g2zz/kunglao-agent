# -*- coding: utf-8 -*-
"""tests/test_learning_liveness_1241.py — the learning displacement battery.

The falsifiable acceptance for "every chain is fine-tuned by credit":
settle credits in, MEASURE the next chain's dispatch shape moving.

  1. RELATIVE ADVANTAGE — two claims with the SAME total credit but
     opposite trends: the improving claim out-draws the declining one
     (credit banks as deviation from the cell's own mean — the selection
     question is relative). Switch off -> absolute banking (identical
     totals bank identical mass).
  2. FLAT CELL — a stable claim banks NOTHING under the relative
     advantage (neutral, never a winner by level).
  3. DATA-GATED AUTHORITY — below K settled mass the LLM prior dominates
     the family draw; at K+M the credit theta takes over (the prior's
     exponent is zero). K/M ride runtime switches (#1241).
  4. CROSS-RUN RESTORE — the decide face's persisted posterior
     round-trips (the loop resumes with the learned alpha/beta).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS, ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import runtime_switches  # noqa: E402
from rlvr import dispatch_selection as ds  # noqa: E402
from rlvr import priors  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402

FAM_A = "static-decompile"
FAM_B = "dynamic-trace"

_TASK_SPEC = (
    "family: native-signature\nlane: binary\n"
    "verification_method: replay-evidence\n"
    "constraints:\n  dynamic_re: allowed\n"
    "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
    "    candidates: [static-decompile, dynamic-trace]\n"
)


def _ws(tmp_path: Path, claims=("C-001", "C-002", "C-003")) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    rows = [{"id": cid, "status": "OPEN", "answers_question": "PQ1"}
            for cid in claims]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(_TASK_SPEC, encoding="utf-8")
    priors.seed_intake_prior(ws, families=[FAM_A, FAM_B])
    return ws


def _anchor(ws: Path) -> str:
    return qc.task_open_signature(ws)


def _settle(ws: Path, claim: str, reward: float, family: str = FAM_A) -> None:
    """Bank one settlement's MACRO reward (the selection feed is the A1
    reward row — the scalar ladder is audit-only)."""
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": family, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim)
    assert out["appended"], out
    block = {"completion": max(reward, 0.0), "milestone_progress": 0.0,
             "cost_term": 0.0, "r": reward}
    assert qc.observe_reward(ws, claim, block,
                             rubric_version=1)["appended"]


def _select(ws: Path, seed: int, family: str = FAM_A) -> dict:
    anchor = _anchor(ws)
    return ds.select_claims(ws, anchor, family, seed=seed)["candidates"]


def _draw_means(ws: Path, family: str = FAM_A, seeds=range(64)) -> dict:
    anchor = _anchor(ws)
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for seed in seeds:
        cands = _select(ws, seed, family=family)
        for cid, cand in cands.items():
            sums[cid] = sums.get(cid, 0.0) + cand["value"]
            counts[cid] = counts.get(cid, 0) + 1
    return {cid: w / counts[cid] for cid, w in sums.items()}


def _chosen_counts(ws: Path, seeds=range(64), family: str = FAM_A) -> dict:
    anchor = _anchor(ws)
    counts: dict[str, int] = {}
    for seed in seeds:
        chosen = ds.select_claims(ws, anchor, family, seed=seed)["chosen"]
        if chosen:
            counts[chosen] = counts.get(chosen, 0) + 1
    return counts


# ------------------------------------------- 1. relative advantage (trend)

def test_relative_advantage_prefers_the_improving_claim(tmp_path):
    """Same total credit, opposite trends: the improving claim out-draws
    the declining one — the selection question is relative. 10 rounds
    per claim: the deviation mass must dominate the Beta(1,1) base for
    the displacement to be decisive at this history depth."""
    ws = _ws(tmp_path)
    for _ in range(4):
        _settle(ws, "C-001", 0.1)
    for _ in range(6):
        _settle(ws, "C-001", 0.9)
    for _ in range(6):
        _settle(ws, "C-002", 0.9)
    for _ in range(4):
        _settle(ws, "C-002", 0.1)
    draws = _draw_means(ws)
    assert draws["C-001"] > draws["C-002"], draws


def test_relative_advantage_off_banks_absolute(tmp_path, monkeypatch):
    """Switch off -> the legacy absolute banking: the pooled cell banks
    BOTH claims' credits (under ON the deviations net most of it out)."""
    monkeypatch.setenv("KUNGLAO_RELATIVE_ADVANTAGE", "0")
    ws = _ws(tmp_path)
    for r in (0.1, 0.2, 0.9):
        _settle(ws, "C-001", r)
    for r in (0.9, 0.2, 0.1):
        _settle(ws, "C-002", r)
    view = qc.selection_fold(qc.default_store(ws))
    assert len(view.cells) == 1  # both claims share the frozen anchor cell
    success = sum(c.success for c in view.cells.values())
    # absolute banking: the 0.9s bank as success at (near) full level —
    # under ON the deviations net them out (success ≈ 0.6)
    assert success > 1.2, success


def test_improving_outdraws_the_flat_neutral_claim(tmp_path):
    """A flat claim (all rows = its own mean) is NEUTRAL under the
    relative advantage (deviations zero — the prior mean survives); the
    improving claim's positive deviations out-draw it. The pin compares
    the drawn theta means over the seed grid (a 64-seed count split over
    three arms with near-equal reference ratios is draw noise, not a
    law)."""
    ws = _ws(tmp_path)
    for _ in range(10):
        _settle(ws, "C-001", 0.5)    # flat: deviations zero
    for r in (0.1,) * 4 + (0.2,) * 3 + (0.9,) * 3:
        _settle(ws, "C-002", r)      # improving: positive deviation mass
    draws = _draw_means(ws)
    assert draws["C-002"] > draws["C-001"], draws


# ------------------------------------- 2. data-gated credit authority

def _family_draw(ws: Path, prior: dict, seed: int = 7) -> dict:
    import random  # noqa: PLC0415 — the seeded draw
    sig = qc.task_open_signature(ws)
    store = qc.default_store(ws)
    return qc.sample_method_family(
        sig, prior, store, rng=random.Random(seed))


def _step_fail(ws: Path, claim: str, rounds: int, family: str = FAM_A) -> None:
    """Feed `rounds` signed micro step credits (-1.0) — the family
    draw's own cell feed (micro_fold), the face the authority gate
    reads."""
    for i in range(rounds):
        did = f"d{'%04d' % i}" + "d0d"
        out = qc.observe_signed_step_credit(
            ws, did[-12:], -1.0, method_family=family, reason="battery")
        assert out.get("appended"), out


def test_authority_discounts_a_failed_family_as_it_ramps(tmp_path,
                                                          monkeypatch):
    """The deterministic displacement pin: the SAME 45-failure record
    under authority OFF draws from the cell posterior plus prior
    pseudo-counts (the prior holds the failed family up); under
    authority ON the sampling Beta is the credit posterior alone —
    the failing family is discounted harder as authority ramps, and
    the receipt reports the ramp (0 below K, 1 above K+M)."""
    ws = _ws(tmp_path)
    k = runtime_switches.get_int("KUNGLAO_CREDIT_AUTHORITY_K")
    m = runtime_switches.get_int("KUNGLAO_CREDIT_AUTHORITY_M")
    _step_fail(ws, "C-001", k + 3 * m + 5)
    sig = qc.task_open_signature(ws)
    store = qc.default_store(ws)

    monkeypatch.setenv("KUNGLAO_CREDIT_AUTHORITY_K", "10000")
    off = _family_draw(ws, {FAM_A: 0.6, FAM_B: 0.4}, seed=5)
    monkeypatch.setenv("KUNGLAO_CREDIT_AUTHORITY_K", str(k))
    on = _family_draw(ws, {FAM_A: 0.6, FAM_B: 0.4}, seed=5)
    monkeypatch.delenv("KUNGLAO_CREDIT_AUTHORITY_K", raising=False)

    assert off["candidates"][FAM_A]["credit_authority"] == 0.0
    assert on["candidates"][FAM_A]["credit_authority"] == 1.0
    # under authority the prior's pseudo-counts are GONE: the sampling
    # Beta IS the credit posterior; without authority the prior adds
    # PRIOR_STRENGTH at the normalised prior mean (0.6 / 0.4)
    on_c = on["candidates"][FAM_A]
    off_c = off["candidates"][FAM_A]
    assert on_c["sampling_alpha"] == pytest.approx(on_c["alpha"])
    assert on_c["sampling_beta"] == pytest.approx(on_c["beta"])
    assert off_c["sampling_alpha"] == pytest.approx(
        off_c["alpha"] + qc.PRIOR_STRENGTH * 0.6)
    assert off_c["sampling_beta"] == pytest.approx(
        off_c["beta"] + qc.PRIOR_STRENGTH * 0.4)


# ------------------------------------------- 3. cross-run restore

def test_persisted_posterior_restores_across_runs(tmp_path):
    """Batch-1 persistence: the decide face's posterior file round-trips
    — the loop resumes with the learned alpha/beta, not Beta(1,1)."""
    import decide_face  # noqa: E402
    ws = _ws(tmp_path)
    policy = decide_face.event_loop.ThompsonPolicy(seed=3)
    policy.observe("run_chain", 0.8)
    decide_face.PolicyStateFile(ws).save(policy, [])
    loaded = decide_face.PolicyStateFile(ws).load(seed=99)[0]
    assert loaded.alpha["run_chain"] == pytest.approx(
        policy.alpha["run_chain"])
    assert loaded.beta["run_chain"] == pytest.approx(
        policy.beta["run_chain"])
