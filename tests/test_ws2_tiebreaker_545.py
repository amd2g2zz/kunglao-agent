# -*- coding: utf-8 -*-
"""tests/test_ws2_tiebreaker_545.py — the #548 UNFAIR verdict's fix, riding
the WS2 consumption switch. The censored-review data (PR #549): censored
acts moved Φ +0.079 while clean failures moved −0.009, yet both bank ≈0.5
credit — the punishment does not track state work. The tiebreaker: the
credit read applies PHI_TIEBREAK_WEIGHT · phi_delta BEFORE the [0,1] clamp,
so at equal banked credit the row that moved the state forward folds
stronger. r_incr stays the recorded raw material; Φ is the honest signal
(the cost term must not masquerade as signal — the #549 ruling), so the
one carried field is phi_delta.

Pins:

  1. fold: at equal banked credit, phi_delta separates the masses —
     censored-with-facts folds stronger than a clean failure.
  2. rows without phi_delta are bit-identical to the pre-change fold
     (the determinism wall).
  3. the clamp: a large positive phi_delta never pushes credit past 1.0.
  4. the store row carries phi_delta, and the warm-pool masses apply the
     same adjustment (both consumption faces move together).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import q_cells  # noqa: E402
from rlvr.posterior_bank import PosteriorBank  # noqa: E402


AK = "hypothesis-falsification|facts_snapshot|none|0"


def _row(sig, credit, phi_delta=None):
    # #804 de-compat: fixtures ride the keyed shape (the fold banks
    # arm_key-carrying rows only).
    return {"schema": q_cells.OBS_SCHEMA, "ts": "2026-10-07T00:00:00Z",
            "source": "settlement", "signature_hash": sig,
            "method_family": "hypothesis-falsification", "claim": None,
            "agent": None, "credit": credit, "arm_key": AK,
            "phi_delta": phi_delta}


def test_equal_credit_rows_separated_by_phi_delta():
    """The #548 shape survives as the warm-pool READ face: the
    tiebroken credit separates equal-credit rows by their Φ movement —
    the tiebreak lives on the consumption face (the posterior bank's warm
    pools), never in the posterior fold (the one update rule has no phi
    term)."""
    w_tb = q_cells.PHI_TIEBREAK_WEIGHT
    assert q_cells.tiebroken_credit(0.5, 0.2) \
        == pytest.approx(0.5 + w_tb * 0.2)
    assert q_cells.tiebroken_credit(0.5, -0.05) \
        == pytest.approx(0.5 - w_tb * 0.05)
    assert q_cells.tiebroken_credit(0.5, None) == pytest.approx(0.5)
    moved = q_cells.tiebroken_credit(0.5, 0.2)
    plain = q_cells.tiebroken_credit(0.5, None)
    assert moved > plain, \
        "the phi_delta tiebreaker breaks the equal-credit tie upward " \
        "for the state-moving row"


def test_rows_without_phi_delta_are_bit_identical():
    sig = "bbbb0000bbbb"
    rows = [_row(sig, 1.0), _row(sig, 0.0), _row(sig, 0.5)]
    view = q_cells.fold(q_cells.InMemoryStore(rows), gamma=1.0)
    cell = view.cells[(sig, AK)]
    assert cell.success == 1.5 and cell.failure == 1.5, \
        "absent phi_delta: the fold is byte-identical to the pre-change " \
        "kernel (x + W·0.0 must never leave a residue)"


def test_tiebreaker_never_pushes_credit_past_the_rail():
    effective = q_cells.tiebroken_credit(1.0, 0.9)
    assert effective == 1.0, "the clamp holds: effective credit in [0, 1]"
    assert q_cells.tiebroken_credit(0.0, -0.9) == 0.0


def test_non_numeric_phi_delta_fails_open_to_zero(tmp_path):
    sig = "dddd0000dddd"
    view = q_cells.fold(q_cells.InMemoryStore(
        [_row(sig, 0.5, phi_delta="bogus")]), gamma=1.0)
    cell = view.cells[(sig, AK)]
    assert cell.success == 0.5 and cell.failure == 0.5


def test_store_rows_carry_phi_delta_and_pools_apply_it(
        tmp_path, monkeypatch):
    """Both consumption faces move together: the store row records
    phi_delta and the warm-pool masses use the tiebroken credit."""
    ws = tmp_path / "ws"
    ws.mkdir()
    PosteriorBank(ws).append_raw_row({
        "schema": PosteriorBank.SCHEMA,
        "ts": "2026-10-07T00:00:00Z",
        "workspace_id": "ws-donor",
        "arm_key": "kdf-chain-reconstruction|facts_snapshot|none|1",
        "method_family": "kdf-chain-reconstruction",
        "feature_key": "none",
        "fingerprint": "fp",
        "status": "TIMEOUT",
        "credit": 0.5,
        "censored": False,
        "facts_citing": 2,
        "propensity": 1.0,
        "phi_delta": 0.2,
        "provenance": {"dispatch_id": "C-004"},
    })
    rows = PosteriorBank(ws).load_rows()
    assert rows[0]["phi_delta"] == 0.2
    pools = PosteriorBank(ws).warm_pools([
        "kdf-chain-reconstruction"])
    pool = pools["kdf-chain-reconstruction"]
    from rlvr import meta_arms  # noqa: PLC0415
    lam = meta_arms.LAMBDA
    eff = min(1.0, 0.5 + q_cells.PHI_TIEBREAK_WEIGHT * 0.2)
    assert pool.success == pytest.approx(lam * eff)
    assert pool.failure == pytest.approx(lam * (1.0 - eff))
    assert pool.rows == 1
