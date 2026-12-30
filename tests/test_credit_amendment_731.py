# -*- coding: utf-8 -*-
"""tests/test_credit_amendment_731.py — the learning signal tracks the
ledger (issue 731).

`scalar.settle_round_credit` banks a dispatch's ladder credit into the
Q-cell store ONCE — at the first settlement. Every later correction of
the ledger value (the issue 433 late-cite amendment, evidence repair that
shifts `r`) refined the LEDGER only: the posterior carried the old
wrong credit forever, and a bank that failed on the first pass stayed
failed.

The fix, pinned here:

  1. a `credit_amendment` SIGNED kind rides the issue 712 verbatim-delta
     fold branch (no band, no tiebreak, no γ-EMA feeding, admitted to
     the posterior);
  2. `amend_settlement` moves banked mass to a target exactly once and
     is a no-op when already current;
  3. amendment rows carry `source: "credit-amendment"` so every
     settlement-keyed ad-hoc reader stays blind;
  4. the settle pass reconciles every already-settled row: corrected
     ledger → one amendment; missed bank → first bank via the q-cell
     faces DIRECTLY (the strategy store / L1 legs must not
     double-write); pure replay → nothing.

Harness-audit defensive pins (2026-10-16 three-agent sweep): the OPE
propensity Beta parameters are floored (a clawback stream can no
longer crash `betavariate`), and `cell_count` does not count a
correction as a new observation.

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import settle_round_credit as src  # noqa: E402
from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import strategy_store as ss  # noqa: E402

FAM = "static-symbolic"
AK = f"{FAM}|facts_snapshot|none|0"  # #804 regen: keyed shape


def _fail_bank_appends(monkeypatch) -> None:
    """Fail ONLY the experience-family appends — the q-cell bank rows.
    The settlement family rides the same consolidated boundary since the
    family move, and its writes must land for the repair to reconcile;
    a blunt global patch would erase the very rows pass 2 needs."""
    real_append = cl.append

    def _bank_rows_fail(ws, family, row, **kwargs):
        if family == "experience":
            return False
        return real_append(ws, family, row, **kwargs)

    monkeypatch.setattr(cl, "append", _bank_rows_fail)


# ---------- fixtures --------------------------------------------------------

def _ws(tmp_path: Path, claims: list[dict] | None = None) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims or []}), encoding="utf-8")
    return ws


def _dispatch(ws: Path, claim: str) -> str:
    """#800 R2: dispatch through the REAL face — mint the ledger row
    and stamp the pending observation with the dispatch id (a fixture
    row without the id settles nothing under the no-backcompat
    contract). Returns the dispatch_id."""
    from _dispatch_fixture import mint_one

    doc = yaml.safe_load((ws / "claim-register.yaml")
                         .read_text(encoding="utf-8"))
    row = next((c for c in (doc.get("claims") or [])
                if str(c.get("id")) == claim),
               {"id": claim, "status": "OPEN"})
    return mint_one(ws, row, family=FAM)


def _rows(ws: Path) -> list[dict]:
    return qc.JSONLQStore(ws).observations()


def _amendment_rows(ws: Path) -> list[dict]:
    return [r for r in _rows(ws)
            if r.get("credit_kind") == "credit_amendment"]


class _RecordingSchedule:
    """A γ schedule that records what the fold feeds it (the EMA pin)."""

    def __init__(self) -> None:
        self.observed: list[float] = []

    def gamma(self) -> float:
        return 0.9

    def observe(self, outcome) -> None:
        self.observed.append(float(outcome))


def _cell(ws: Path, gamma=1.0):
    return qc.fold(qc.JSONLQStore(ws), gamma=gamma)


def _cell_at(ws: Path, sig: str, gamma=1.0):
    """The ONE cell whose signature matches (the action-key half of the
    fold's key is the row's arm_key — the test pins mass, not keys)."""
    cells = [(k, c) for k, c in _cell(ws, gamma=gamma).cells.items()
             if k[0] == str(sig)]
    assert len(cells) == 1, cells
    return cells[0][1]


# ---------- 1. the fold: verbatim signed mass -------------------------------

def test_amendment_row_is_audit_only(tmp_path):
    """A signed amendment row is bookkeeping on the posterior face: the
    fold banks NOTHING from it (the amendment's operand is the
    banked_mass read, never the fold)."""
    ws = _ws(tmp_path)
    qc.append_observation(ws, "sig", FAM, 0.8, source="settlement", arm_key_col=AK,
                          claim="C-1", dispatch_id="C-1")
    qc.append_observation(ws, "sig", FAM, -0.6, source="credit-amendment", arm_key_col=AK,
                          credit_kind=qc.CREDIT_KIND_CREDIT_AMENDMENT,
                          failure_delta=0.6, claim="C-1",
                          dispatch_id="C-1")
    cell = _cell(ws).cells[("sig", AK)]
    # the settled outcome row banks its image p = (0.8+1)/3 = 0.6
    assert cell.success == pytest.approx(0.6)
    assert cell.failure == pytest.approx(0.4)


def test_amendment_excluded_from_gamma_ema(tmp_path):
    """The γ schedule never sees a bookkeeping row — a clawback is not
    even a stream position on the posterior face (its row is refused by
    the admission predicate)."""
    ws = _ws(tmp_path)
    qc.append_observation(ws, "sig", FAM, 0.6, source="settlement", arm_key_col=AK,
                          claim="C-1", dispatch_id="C-1")
    qc.append_observation(ws, "sig", FAM, -0.4,
                          source="credit-amendment", arm_key_col=AK,
                          credit_kind=qc.CREDIT_KIND_CREDIT_AMENDMENT,
                          failure_delta=0.4, claim="C-1",
                          dispatch_id="C-1")
    sched = _RecordingSchedule()
    _cell(ws, gamma=sched)
    # the outcome row's image p = (0.6+1)/3 is the ONLY observation
    assert sched.observed == [(0.6 + 1.0) / 3.0]


def test_amendment_and_verification_stay_inert(tmp_path):
    """A correction and a verification row are both audit-only on the
    posterior face: neither moves the fold (the correction's operand is
    the banked_mass read; the ledger row is its durable record)."""
    ws = _ws(tmp_path)
    qc.append_observation(ws, "sig", FAM, 0.8, source="settlement", arm_key_col=AK,
                          credit_kind="verification", claim="C-1",
                          dispatch_id="C-1")
    # the verification row alone creates no cell: refused outright
    assert [k for k in _cell(ws).cells if k[0] == "sig"] == []
    qc.append_observation(ws, "sig", FAM, -0.3,
                          source="credit-amendment", arm_key_col=AK,
                          credit_kind=qc.CREDIT_KIND_CREDIT_AMENDMENT,
                          failure_delta=0.3, claim="C-1",
                          dispatch_id="C-1")
    assert [k for k in _cell(ws).cells if k[0] == "sig"] == []
    # the outcome row beside them banks its image
    qc.append_observation(ws, "sig", FAM, 0.8, source="settlement", arm_key_col=AK,
                          claim="C-1", dispatch_id="C-1")
    cell = _cell_at(ws, "sig")
    assert cell.success == pytest.approx(0.6)
    assert cell.failure == pytest.approx(0.4)


# ---------- 2. the append boundary takes the signed credit ------------------

def test_boundary_takes_signed_amendment(tmp_path):
    ws = _ws(tmp_path)
    out = qc.append_observation(ws, "sig", FAM, -0.4,
                                source="credit-amendment", arm_key_col=AK,
                                credit_kind=qc.CREDIT_KIND_CREDIT_AMENDMENT,
                                failure_delta=0.4, claim="C-1",
                                dispatch_id="C-1", reason="ledger-x")
    row = out["row"]
    assert row["credit"] == -0.4          # NOT clamped
    assert row["failure_delta"] == 0.4
    assert row["reason"] == "ledger-x"
    assert row["source"] == "credit-amendment"


def test_solve_rows_keep_their_clamp_and_shape(tmp_path):
    """Byte-identity wall: a solve row keeps the [0,1] clamp and grows
    neither a kind column nor a reason column."""
    ws = _ws(tmp_path)
    out = qc.append_observation(ws, "sig", FAM, -0.4,
                                source="settlement", arm_key_col=AK, claim="C-1",
                                dispatch_id="C-1")
    row = out["row"]
    assert row["credit"] == 0.0           # clamped, as always
    assert "credit_kind" not in row
    assert "reason" not in row
    assert "failure_delta" not in row


# ---------- 3. amend_settlement: move mass to a target ----------------------

def test_amend_settlement_moves_mass_once(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-1")
    qc.observe_settlement(ws, "C-1", 0.2)
    out = qc.amend_settlement(ws, "C-1", 0.8, reason="ledger-amendment")
    assert out["appended"] is True
    rows = _amendment_rows(ws)
    assert len(rows) == 1
    assert rows[0]["source"] == "credit-amendment"
    assert rows[0]["reason"] == "ledger-amendment"
    cell = _cell_at(ws, rows[0]["signature_hash"])
    # the fold carries the settled 0.2 row's image (0.4, 0.6); the
    # amendment row itself banks nothing
    assert cell.success == pytest.approx(0.4)
    assert cell.failure == pytest.approx(0.6)


def test_amend_settlement_idempotent(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-1")
    qc.observe_settlement(ws, "C-1", 0.2)
    assert qc.amend_settlement(ws, "C-1", 0.8,
                               reason="r")["appended"] is True
    n = len(_rows(ws))
    again = qc.amend_settlement(ws, "C-1", 0.8, reason="r")
    assert again["appended"] is False
    assert len(_rows(ws)) == n            # byte-identical no-op


def test_amend_half_grid_target_is_idempotent(tmp_path):
    """The review's non-idempotence class: a target on the 6-dp HALF
    grid (the ms-precision wall-overrun reward shape lands exactly
    there) must converge. The target is rounded onto the SAME 6-dp grid
    the banked read and the delta rounding live on — an unrounded
    target oscillated ±1e-6 and re-appended every pass forever."""
    ws = _ws(tmp_path)
    _dispatch(ws, "C-1")
    qc.observe_settlement(ws, "C-1", 0.9979325)
    # the SAME value as target: zero-rounded delta, no row, ever
    assert qc.amend_settlement(
        ws, "C-1", 0.9979325, reason="r")["appended"] is False
    # a half-grid correction: at most ONE row, then converged
    _dispatch(ws, "C-2")
    qc.append_observation(ws, "sig2", FAM, 0.123456, source="settlement", arm_key_col=AK,
                          claim="C-2", dispatch_id="C-2")
    qc.amend_settlement(ws, "C-2", 0.1234565, reason="r")
    n = len(_rows(ws))
    for _ in range(3):
        again = qc.amend_settlement(ws, "C-2", 0.1234565, reason="r")
        assert again["appended"] is False
    assert len(_rows(ws)) == n            # no oscillation, no growth


def test_banked_mass_skips_verification_rows(tmp_path):
    """banked_mass mirrors the fold's admission: a verification row is
    inadmissible to the posterior, so the operand must not count it —
    otherwise the amendment math lands the WRONG direction. All three
    rows share the dispatch row's cell (the production identity)."""
    ws = _ws(tmp_path)
    _dispatch(ws, "C-1")
    sig = str([r for r in _rows(ws)
               if r.get("source") == "dispatch"][0]["signature_hash"])
    qc.observe_settlement(ws, "C-1", 0.2)
    qc.append_observation(ws, sig, FAM, 0.8, source="settlement", arm_key_col=AK,
                          credit_kind="verification", claim="C-1",
                          dispatch_id="C-1")
    assert qc.banked_mass(ws, "C-1") == (0.2, 0.8, 1)
    out = qc.amend_settlement(ws, "C-1", 0.8, reason="r")
    assert out["appended"] is True
    row = _amendment_rows(ws)[0]
    cell = _cell_at(ws, row["signature_hash"])
    # the amendment is audit-only: the fold keeps the settled row's
    # image (0.4, 0.6)
    assert cell.success == pytest.approx(0.4)
    assert cell.failure == pytest.approx(0.6)


def test_amend_is_the_honest_gap_when_nothing_banked(tmp_path):
    """No pending dispatch row and no banked row → the correction has no
    cell to land in: nothing written, never a fabricated bucket."""
    ws = _ws(tmp_path)
    out = qc.amend_settlement(ws, "C-404", 0.9, reason="r")
    assert out["appended"] is False
    assert out["matched"] is False
    assert _rows(ws) == []


def test_amend_identity_fallback_through_the_banked_row(tmp_path):
    """A pruned dispatch row must not orphan a correction: the latest
    banked settlement row carries the cell identity itself."""
    ws = _ws(tmp_path)
    qc.append_observation(ws, "sig-banked", FAM, 0.5,
                          source="settlement", arm_key_col=AK, claim="C-1",
                          dispatch_id="C-1")
    out = qc.amend_settlement(ws, "C-1", 0.9, reason="r")
    assert out["appended"] is True
    row = _amendment_rows(ws)[0]
    assert row["signature_hash"] == "sig-banked"
    cell = _cell(ws).cells[("sig-banked", AK)]
    # the settled 0.5 row's image (0.5, 0.5); the amendment banks nothing
    assert cell.success == pytest.approx(0.5)
    assert cell.failure == pytest.approx(0.5)


def test_amend_ladder_leg_banks_no_posterior_mass(tmp_path):
    """The ladder leg (dense step rows + its terminal residual) is
    bookkeeping: the fold banks NOTHING from it. The amendment's
    operand read (banked_mass) is the correction face, not the fold."""
    from rlvr import scalar as scalar_mod

    ws = _ws(tmp_path)
    _dispatch(ws, "C-1")
    qc.observe_step_credit(ws, "C-1", 0.3)
    d_s, d_f = scalar_mod._calibration_delta(
        0.7, 0.3, 1, band_ceil=qc.OBSERVATION_BAND_CEIL)
    qc.observe_step_calibration(ws, "C-1", d_s, failure_delta=d_f)
    sig = _rows(ws)[1]["signature_hash"]
    assert _cell_at(ws, sig).success == pytest.approx(0.0)
    assert _cell_at(ws, sig).failure == pytest.approx(0.0)
    # the amend row still lands (its own operand read works) and banks
    # nothing on the fold
    out = qc.amend_settlement(ws, "C-1", 0.9, reason="r")
    assert out["appended"] is True
    assert _amendment_rows(ws)[0]["signature_hash"] == sig
    assert _cell_at(ws, sig).success == pytest.approx(0.0)
    assert _cell_at(ws, sig).failure == pytest.approx(0.0)


# ---------- 4. banked_mass mirrors the fold ---------------------------------

def test_banked_mass_mirrors_the_fold(tmp_path):
    ws = _ws(tmp_path)
    # band-valued solve row: existence, zero mass — but it IS a row
    qc.append_observation(ws, "sig", FAM, 0.05, source="settlement", arm_key_col=AK,
                          claim="C-1", dispatch_id="C-1")
    s, f, n = qc.banked_mass(ws, "C-1")
    assert (s, f, n) == (0.0, 0.0, 1)
    # tiebroken solve row: the tiebroken value is the mass
    qc.append_observation(ws, "sig", FAM, 0.5, source="settlement", arm_key_col=AK,
                          claim="C-1", dispatch_id="C-1",
                          phi_delta=1.0)
    s, f, n = qc.banked_mass(ws, "C-1")
    tb = qc.tiebroken_credit(0.5, 1.0)
    assert s == pytest.approx(tb)
    assert f == pytest.approx(1.0 - tb)
    # a signed amendment rides verbatim
    qc.append_observation(ws, "sig", FAM, -0.2,
                          source="credit-amendment", arm_key_col=AK,
                          credit_kind=qc.CREDIT_KIND_CREDIT_AMENDMENT,
                          failure_delta=0.2, claim="C-1",
                          dispatch_id="C-1")
    s, f, n = qc.banked_mass(ws, "C-1")
    assert s == pytest.approx(tb - 0.2)
    assert f == pytest.approx(1.0 - tb + 0.2)
    assert n == 3


# ---------- 5. the settle pass reconciles ------------------------------------

def test_settle_pass_reconciles_a_corrected_ledger(tmp_path):
    """The e2e face: pass 1 banks r(REFUTED); the evidence is corrected;
    pass 2 appends exactly one amendment and the mass lands on the new
    target; pass 3 is a no-op."""
    ws = _ws(tmp_path, claims=[{"id": "C-9", "status": "REFUTED"}])
    _dispatch(ws, "C-9")
    src.run(ws)
    s1, _, _ = qc.banked_mass(ws, "C-9")
    n1 = len(_rows(ws))
    # the correction: the evidence flips to a proven, verified fact
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-9", "status": "PROVEN"}]}),
        encoding="utf-8")
    (ws / "facts" / "F-1.md").write_text(
        "---\nid: F-1\ntype: fact\nstatus: PROVEN\n"
        "verify_status: passes\nclaim_id: C-9\ncreator: C-9\n"
        "---\n\nbody\n", encoding="utf-8")
    out2 = src.run(ws)
    assert out2.get("amended") == 1, out2
    s2, f2, _ = qc.banked_mass(ws, "C-9")
    assert (s2, f2) != (s1, 1.0 - s1)     # the mass moved (target changed)
    assert len(_amendment_rows(ws)) == 1
    # pass 3: converged
    n2 = len(_rows(ws))
    out3 = src.run(ws)
    assert out3.get("amended") == 0
    assert len(_rows(ws)) == n2
    assert n2 > n1


def test_settle_pass_repair_never_reenters_banked(tmp_path, monkeypatch):
    """A bank that failed on the first pass is repaired on the next one
    via the q-cell faces — and the repaired dispatch must NOT appear in
    `banked` (the case-posterior leg keys on that set; a Bernoulli
    re-observation would double-count). The refusal is simulated at the
    ledger append boundary (the dispatch row itself must survive, so a
    directory trick cannot be used — it lives in the same family)."""
    ws = _ws(tmp_path, claims=[{"id": "C-9", "status": "REFUTED"}])
    _dispatch(ws, "C-9")
    _fail_bank_appends(monkeypatch)
    src.run(ws)                           # ledger settles; bank fails open
    monkeypatch.undo()
    out2 = src.run(ws)
    settlement_rows = [r for r in _rows(ws)
                       if r.get("source") == "settlement"]
    assert len(settlement_rows) == 1      # the repair landed
    assert out2.get("banked") == 0        # not re-reported as first-bank
    assert out2.get("amended") == 1


def test_repair_never_refires_the_store_writer(tmp_path, monkeypatch):
    """The missed-bank repair rides the q-cell faces DIRECTLY: the
    strategy-store writer must never fire from a reconcile."""
    ws = _ws(tmp_path, claims=[{"id": "C-9", "status": "REFUTED"}])
    _dispatch(ws, "C-9")
    _fail_bank_appends(monkeypatch)
    src.run(ws)
    monkeypatch.undo()

    from rlvr import scalar as scalar_mod

    def _boom(*a, **k):  # noqa: ANN002, ANN003
        raise AssertionError("store writer re-fired from the repair")

    monkeypatch.setattr(scalar_mod, "_bank_strategy_store_row", _boom)
    out2 = src.run(ws)
    assert out2.get("amended") == 1


def test_replay_without_correction_is_a_byte_noop(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-9", "status": "REFUTED"}])
    _dispatch(ws, "C-9")
    src.run(ws)
    n1 = len(_rows(ws))
    out2 = src.run(ws)
    assert out2.get("amended") == 0
    assert len(_rows(ws)) == n1


# ---------- 6. defensive reader fixes (audit findings) ----------------------

def test_cell_count_excludes_amendments(tmp_path):
    """A correction is not a new observation: the n_min evidence gate
    must not count amendment rows."""
    ws = _ws(tmp_path)
    store = ss.PosteriorStrategyStore(ws)
    qc.append_observation(ws, "sig", FAM, 0.7, source="settlement", arm_key_col=AK,
                          claim="C-1", dispatch_id="C-1")
    qc.append_observation(ws, "sig", FAM, -0.2,
                          source="credit-amendment", arm_key_col=AK,
                          credit_kind=qc.CREDIT_KIND_CREDIT_AMENDMENT,
                          failure_delta=0.2, claim="C-1",
                          dispatch_id="C-1")
    assert store.cell_count("sig") == 1
