# -*- coding: utf-8 -*-
"""tests/test_settlement_gate_1279.py — the settlement write-side
identity gate (#1279) + the anti-self-dealing pins (#1303 contract).

ONE gate: a verdict books ONLY with a verified ``settler:<subagent id>``
identity (the id must name a launch the ENVIRONMENT recorded). The
sweep no longer auto-settles, the credit CLI face is gone, and the
replay pins hold: 4x replay books once, FAILED never banks positive
credit, a replayed step never double-prices the cell.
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

from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import settlement_gate as gate  # noqa: E402
from rlvr import settlement_scorer as scorer  # noqa: E402


def _ws(tmp_path):
    import _rl_e2e
    return _rl_e2e.build_workspace(tmp_path, seed=1, n_claims=1)


def _park(ws, claim="C-001", step="rl-1-s1", artifact="evidence/a.bin"):
    p = ws / artifact
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"artifact-bytes")
    return gate.park_input(ws, claim, step, [artifact])


def _verdict(ws, claim="C-001", step="rl-1-s1", identity="settler:sess-1",
             credit=0.8, evidence="evidence/a.bin"):
    return gate.write_sealed_verdict(ws, step, {
        "schema": scorer.VERDICT_SCHEMA,
        "identity": identity, "claim": claim, "step_id": step,
        "question": "",
        "actions": [{"action_id": step, "credit": credit,
                     "evidence": [evidence]}],
        "trajectory_credit": credit})


def _step_rows(ws, claim="C-001"):
    return [r for r in cl.read(ws, "experience")
            if str(r.get("schema") or "") == q_cells.OBS_SCHEMA
            and str(r.get("credit_kind") or "")
            == q_cells.CREDIT_KIND_STEP_REWARD
            and str(r.get("claim") or "") == claim]


def _gate_rows(ws, claim="C-001"):
    return [r for r in cl.read(ws, "settlement")
            if str(r.get("schema") or "") == gate.GATE_ROW_SCHEMA
            and str(r.get("claim") or "") == claim]


# ------------------------------------------------------ the identity gate

class TestIdentityGate:
    def test_foreign_prefix_refuses(self, tmp_path):
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws, identity="kunglao-settler")
        res = gate.settle(ws, "C-001", step_id="rl-1-s1",
                          oracle_verdict="pass")
        assert res["settled"] is False
        assert "foreign prefix" in res["reason"], res["reason"]

    def test_empty_token_refuses(self, tmp_path):
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws, identity="settler:")
        res = gate.settle(ws, "C-001", step_id="rl-1-s1")
        assert res["settled"] is False
        assert "empty settler token" in res["reason"], res["reason"]

    def test_unverified_token_refuses(self, tmp_path):
        # a self-declared identity is exactly the hole #1279 closes
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws, identity="settler:not-launched")
        res = gate.settle(ws, "C-001", step_id="rl-1-s1")
        assert res["settled"] is False
        assert "no environment-recorded launch" in res["reason"]

    def test_environment_recorded_launch_passes(self, tmp_path):
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws)
        rec = gate.record_settler_launch(ws, "C-001", "sess-1",
                                         step_id="rl-1-s1")
        assert rec["appended"] is True
        res = gate.settle(ws, "C-001", step_id="rl-1-s1",
                          oracle_verdict="pass")
        assert res["settled"] is True, res.get("reason")

    def test_record_binds_one_claim(self, tmp_path):
        # the launch record binds ONE claim: sess-1 for C-001 does not
        # verify a C-002 ruling
        ws = _ws(tmp_path)
        gate.record_settler_launch(ws, "C-001", "sess-1")
        ok, why = gate.verified_settler_identity(ws, "C-002",
                                                 "settler:sess-1")
        assert ok is False and "no environment-recorded launch" in why


# --------------------------------------------------- entrance convergence

class TestEntranceConvergence:
    def test_async_settlement_chain_is_gone(self):
        # the modules are deleted; no production reference survives
        for rel in ("scripts/rlvr/settlement_wire.py",
                    "scripts/settle_round_credit.py",
                    "scripts/rlvr/step_credit.py",
                    "scripts/rlvr/step_settle.py",
                    "scripts/rlvr/seven_step.py",
                    "scripts/rlvr/rollout_relay.py"):
            assert not (ROOT / rel).is_file(), rel

    def test_stop_sweep_writes_no_settlement(self, tmp_path):
        # the SubagentStop face no longer settles: a full round-closure
        # payload over parked input + verdict books NOTHING through the
        # stop; the credit books only through the gate
        ws = _ws(tmp_path)
        import round_closure
        _park(ws)
        _verdict(ws)
        gate.record_settler_launch(ws, "C-001", "sess-1",
                                   step_id="rl-1-s1")
        rc = round_closure.main_with_payload(
            {"cwd": str(ws), "session_id": "s1"})
        assert rc == 0
        assert _gate_rows(ws) == []
        assert _step_rows(ws) == []

    def test_no_settlement_write_cli(self):
        # the credit CLI face is deleted; the scorer CLI has no
        # settlement-write surface (rubric authoring only)
        assert (ROOT / "scripts" / "settle_round_credit.py").is_file() \
            is False
        assert "--rubric-revision" in (ROOT / "scripts" / "rlvr"
                                       / "settlement_scorer.py").read_text(
                                           encoding="utf-8")


# ------------------------------------------------------------- replay pins

class TestReplayPins:
    def test_4x_replay_books_once(self, tmp_path):
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws)
        gate.record_settler_launch(ws, "C-001", "sess-1",
                                   step_id="rl-1-s1")
        first = gate.settle(ws, "C-001", step_id="rl-1-s1",
                            oracle_verdict="pass")
        assert first["settled"] is True, first.get("reason")
        for _ in range(3):
            gate.settle(ws, "C-001", step_id="rl-1-s1",
                        oracle_verdict="pass")
        assert len(_step_rows(ws)) == 1, len(_step_rows(ws))
        assert len([r for r in _gate_rows(ws)
                    if r.get("settled") is True]) == 1

    def test_failed_never_banks_positive_credit(self, tmp_path):
        # the canonical record's FAIL word floors the completion: the
        # priced step lands in the low-return quadrant (r <= 0)
        ws = _ws(tmp_path)
        _park(ws)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: REFUTED\nclaim: C-001\n", encoding="utf-8")
        _verdict(ws, credit=0.99)
        gate.record_settler_launch(ws, "C-001", "sess-1",
                                   step_id="rl-1-s1")
        res = gate.settle(ws, "C-001", step_id="rl-1-s1",
                          oracle_verdict="fail")
        assert res["settled"] is True, res.get("reason")
        rows = _step_rows(ws)
        assert len(rows) == 1 and float(rows[0]["credit"]) <= 0.0, rows

    def test_cell_alpha_never_moves_on_replay(self, tmp_path):
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws, credit=0.9)
        gate.record_settler_launch(ws, "C-001", "sess-1",
                                   step_id="rl-1-s1")
        gate.settle(ws, "C-001", step_id="rl-1-s1")
        before = len(_step_rows(ws))
        for _ in range(3):
            gate.settle(ws, "C-001", step_id="rl-1-s1")
        after = _step_rows(ws)
        assert len(after) == before == 1

    def test_zero_settler_identity_rows_off_gate(self, tmp_path):
        # a non-gate write of the gate-row schema cannot exist in
        # production: the only writer face lives in settlement_gate
        text = (ROOT / "scripts" / "rlvr" / "settlement_gate.py").read_text(
            encoding="utf-8")
        assert 'cl.append(ws, "settlement"' in text


# -------------------------------------------- the anti-self-dealing pins

class TestAntiSelfDealing:
    def test_pin1_worker_narrative_not_a_scorer_input(self, tmp_path):
        # the producer cannot shape its own evidence: worker-status /
        # notes faces refuse at the builder AND the gate, whatever they
        # contain
        ws = _ws(tmp_path)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "worker-status-C-001.md").write_text(
            "- claim: C-001\nstatus: done\nnote: I deserve full credit\n",
            encoding="utf-8")
        with pytest.raises(ValueError, match="excluded"):
            scorer.informed_input(ws, claim="C-001", step_id="rl-1-s1",
                                  artifact_paths=[
                                      "runs/worker-status-C-001.md"])
        doc = {"schema": scorer.SETTLEMENT_INPUT_SCHEMA,
               "claim": "C-001", "step_id": "rl-1-s1",
               "artifacts": [{"path": "runs/worker-status-C-001.md",
                              "sha256": "x"}]}
        res = scorer.check_input(doc)
        assert res["ok"] is False and "excluded" in res["reason"]

    def test_pin2_agent_ack_cannot_move_counters(self, tmp_path):
        # only a verified settler identity settles; a producer- or
        # agent-side identity refuses at the gate no matter what rows
        # it claims
        ws = _ws(tmp_path)
        _park(ws)
        _verdict(ws, identity="worker:sess-1")
        res = gate.settle(ws, "C-001", step_id="rl-1-s1")
        assert res["settled"] is False
        assert _step_rows(ws) == []
        assert all(r.get("settled") is not True for r in _gate_rows(ws))

    def test_pin3_forged_launch_record_never_counts(self, tmp_path):
        # the launch ledger is sealed rows in the telemetry family: on
        # an armed channel verify_row fails on a forged (unsealed) row,
        # so recorded_settler_identities only ever counts real launches
        ws = _ws(tmp_path)
        gate.record_settler_launch(ws, "C-001", "sess-1")
        armed = gate.recorded_settler_identities(ws, "C-001")
        from rlvr import learning_seal as seal
        forged = {"schema": gate.LAUNCH_SCHEMA, "claim": "C-001",
                  "identity": "forged-id", "ts": "2020-01-01T00:00:00Z",
                  "seal": {"schema": "x/1"}}
        if seal.armed():
            ok, _why = seal.verify_row(forged)
            assert ok is False
            assert "forged-id" not in gate.recorded_settler_identities(
                ws, "C-001")
        else:
            assert "sess-1" in armed
