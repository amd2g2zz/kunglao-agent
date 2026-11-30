# -*- coding: utf-8 -*-
"""tests/test_rlvr_dashboard.py — the opt-in dashboard face (Card B3).

Contract pins for scripts/rlvr/dashboard.py (the failing-then-passing
write order: the pins existed and failed before the face did):

  1. collect() on an empty workspace -> a valid dashboard-doc/1 with
     empty panels (a read face never crashes on absence);
  2. FULL BACKFILL: two generations of history written through the real
     producers (q_cells trajectory rows, step grains, dispatch rejects,
     censored rows, settlement-wire + cost-event rows, roi settlement)
     are ALL present in one doc — history starts from day one, never
     from enable-time;
  3. ATTENTION ranked <= 3 with exhausted reject streaks first;
  4. CURVES reuses the winrate face verbatim + the steps-to-settle
     series over the settlement-grain step rows;
  5. render_html -> one self-contained stdlib-only HTML page carrying
     the five fixed panels + per-chain drill-down (state carried by
     glyphs, no script element at all);
  6. the opt-in gate: flag off -> refuse with zero writes (zero cost
     when off); flag on -> runs/dashboard.html written; an explicit
     --html OUT forces one render even when the flag is off;
  7. --watch is the documented-not-wired tick-host hook: refusing it
     names the wiring point.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts",):
    if str(_p) != "" and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import rlvr.dashboard as dashboard  # noqa: E402
from rlvr import consolidated_ledger, dispatch_reject  # noqa: E402
from rlvr import key_freeze, q_cells, step_ledger  # noqa: E402
import roi_settlement  # noqa: E402

T0 = "2025-11-01T00:00:00Z"
T1 = "2025-11-02T00:00:00Z"
T2 = "2025-11-03T00:00:00Z"
NOW = "2026-01-01T00:00:00Z"
PANELS = ("ACT", "CHAINS", "CURVES", "EVENTS", "ATTENTION")


# ----------------------------------------------------------------- helpers

def _wire_row(claim: str, *, settled: bool, ts: str,
              oracle_verdict: str = "", to: str = "") -> dict:
    """One settlement-wire/1 row (the shape the settle face writes),
    appended through the consolidated ledger's public append face."""
    return {
        "schema": "settlement-wire/1",
        "ts": ts,
        "claim": claim,
        "identity": "settler:test",
        "input_path": "runs/blind/C-001.json",
        "verdict_path": "evidence/verdict.json",
        "artifacts": 2,
        "settlement": None,
        "settled": settled,
        "reason": "ok" if settled else "pending",
        "oracle_verdict": oracle_verdict,
        "claim_event": "SETTLE_PASS" if settled else "",
        "claim_transition": {"ok": bool(to), "from": "IN_PROGRESS",
                             "to": to, "reason": "test"},
    }


def _cost_row(ts: str, amount: float) -> dict:
    return {"schema": "cost-event/1", "ts": ts, "amount": amount,
            "source": "test-hook"}


def _learning_key_doc(keys: dict[str, str]) -> dict:
    return {"schema": key_freeze.FROZEN_SCHEMA,
            "task_signature": "sig" * 12,
            "keys": {fam: {"key": k, "churn": 0.0}
                     for fam, k in keys.items()},
            "ts": T0}


def _gen1(ws: Path) -> None:
    """Generation one: a SETTLED chain (actions -> results -> step
    grains -> roi settlement -> settlement wire -> promotion) plus the
    cost side face."""
    roi_settlement.record_intent(str(ws), "C-001", "probe", ["aes-kdf"],
                                 "byte-exactness unknown", "facts/F001.md")
    roi_settlement.settle_intent(str(ws), "C-001", {"verdict": "confirmed",
                                               "ts": T1})
    q_cells.append_action(ws, "decompose", "rl-gen1", "C-001",
                          step_id="s1", ts=T0)
    q_cells.append_result(ws, "rl-gen1", "s1", verified=True, r_t=0.5,
                          verdict="pass", R_t=1.0, A_t=0.1, ts=T0)
    q_cells.append_action(ws, "decompose", "rl-gen1", "C-001",
                          step_id="s2", ts=T1)
    q_cells.append_result(ws, "rl-gen1", "s2", verified=True, r_t=0.5,
                          verdict="pass", R_t=1.0, A_t=0.1, ts=T1)
    step_ledger.record_step_grain(ws, step_ledger.build_step_grain_row(
        session_id="sess-1", claim_ref="C-001", step_id="s1",
        call_ids=["c1"], first_ts=T0, last_ts=T0, ts=T0))
    step_ledger.record_step_grain(ws, step_ledger.build_step_grain_row(
        session_id="sess-1", claim_ref="C-001", step_id="s2",
        call_ids=["c2"], first_ts=T1, last_ts=T1, ts=T1))
    assert consolidated_ledger.append(ws, "settlement", _wire_row(
        "C-001", settled=True, ts=T1, oracle_verdict="pass",
        to="PROVEN"))
    consolidated_ledger.append(ws, "settlement", _cost_row(T1, 1.5))


def _gen2(ws: Path) -> None:
    """Generation two: an OPEN chain (claim C-002 — never settled) with
    one in-flight step and a censored record."""
    q_cells.append_action(ws, "assign_step", "rl-gen2", "C-002",
                          step_id="s2",
                          params={"method_family": "aes-kdf"}, ts=T2)
    q_cells.append_result(ws, "rl-gen2", "s2", verified=False, r_t=None,
                          verdict="", ts=T2)
    q_cells.append_action(ws, "decompose", "rl-gen2", "C-002",
                          step_id="s3", ts=T2)
    q_cells.append_censored(ws, "toolchain", "vm down", source="test",
                            claim="C-002", rollout_id="rl-gen2", ts=T2)


def _rejects(ws: Path, claim: str, n: int) -> None:
    for i in range(n):
        row = dispatch_reject.build_reject_row(
            claim=claim, reason="env-check", detail=f"bounce {i}",
            ts=T2)
        dispatch_reject.append_reject(ws, row)


def _register(ws: Path, claims: dict[str, str]) -> None:
    lines = ["claims:"] + [f"  - id: {cid}\n    status: {st}"
                           for cid, st in claims.items()]
    (ws / "claim-register.yaml").write_text("\n".join(lines) + "\n",
                                            encoding="utf-8")


def _full_ws(tmp_path: Path) -> Path:
    """The two-generation workspace, built through the public producers."""
    ws = tmp_path / "ws"
    ws.mkdir()
    _gen1(ws)
    _gen2(ws)
    _rejects(ws, "C-009", dispatch_reject.REJECT_RETRY_MAX + 1)
    _register(ws, {"C-001": "IN_PROGRESS", "C-002": "IN_PROGRESS",
                   "C-009": "IN_PROGRESS"})
    key_path = ws / "runs" / "learning-key.json"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(json.dumps(_learning_key_doc({"aes-kdf": "k-1"})),
                        encoding="utf-8")
    return ws


# -------------------------------------------------------------------- pins

def test_collect_empty_workspace_returns_valid_doc_with_empty_panels(
        tmp_path: Path) -> None:
    # Arrange
    ws = tmp_path / "ws"
    ws.mkdir()

    # Act
    doc = dashboard.collect(ws, now=NOW)

    # Assert
    assert doc["schema"] == "dashboard-doc/1"
    assert doc["counts"] == {"chains": 0, "open_chains": 0, "steps": 0,
                             "events": 0, "attention": 0}
    assert doc["chains"] == []
    assert doc["act"] == {"open_chains": [], "in_flight_steps": []}
    assert doc["events"] == []
    assert doc["attention"] == []
    assert doc["curves"]["winrate"]["n_settlements"] == 0
    assert doc["curves"]["steps_to_settle"]["series"] == []
    assert doc["generated"] == NOW


def test_collect_backfills_two_generations_of_history(tmp_path: Path) -> None:
    # Arrange
    ws = _full_ws(tmp_path)

    # Act
    doc = dashboard.collect(ws, now=NOW)

    # Assert
    ids = [c["id"] for c in doc["chains"]]
    assert ids == ["rl-gen1", "rl-gen2"]  # append order = chronology
    gen1, gen2 = doc["chains"]
    assert gen1["state"] == "settled"
    assert gen1["oracle_verdict"] == "pass"
    assert gen1["transition_to"] == "PROVEN"
    assert gen1["steps"] == 2
    assert gen1["rounds"] == 2
    assert gen2["state"] == "open"
    assert gen2["censored_n"] == 1
    assert doc["act"]["in_flight_steps"] == [
        {"chain": "rl-gen2", "step_id": "s3", "ts": T2, "kind": "decompose"}]
    kinds = [e["kind"] for e in doc["events"]]
    assert "settlement" in kinds
    assert "refusal" in kinds
    assert "promotion" in kinds


def test_collect_attention_ranks_exhausted_rejects_first_and_caps_at_three(
        tmp_path: Path) -> None:
    # Arrange
    ws = _full_ws(tmp_path)

    # Act
    doc = dashboard.collect(ws, now=NOW)

    # Assert
    items = doc["attention"]
    assert len(items) <= 3
    assert items[0]["kind"] == "reject-streak"
    assert items[0]["severity"] == "blocked-boundary"
    assert items[0]["subject"] == "C-009"
    kinds = [i["kind"] for i in items]
    assert len(kinds) == len(set(kinds))


def test_collect_curves_reuse_winrate_and_steps_to_settle(
        tmp_path: Path) -> None:
    # Arrange
    ws = _full_ws(tmp_path)

    # Act
    doc = dashboard.collect(ws, now=NOW)

    # Assert
    assert doc["curves"]["winrate"]["n_settlements"] == 1
    assert doc["curves"]["winrate"]["overall"]["rate"] == 1.0
    series = doc["curves"]["steps_to_settle"]["series"]
    assert len(series) == 1
    assert series[0]["claim"] == "C-001"
    assert series[0]["steps"] == 2
    assert series[0]["settled_ts"] == T1


def test_render_html_contains_five_fixed_panels_and_drilldown(
        tmp_path: Path) -> None:
    # Arrange
    ws = _full_ws(tmp_path)
    doc = dashboard.collect(ws, now=NOW)

    # Act
    html = dashboard.render_html(doc)

    # Assert
    for title in PANELS:
        assert f">{title}</h2>" in html
    assert "rl-gen1" in html          # chain table
    assert "chain-rl-gen1" in html    # drill-down anchor
    assert "<script" not in html      # stdlib-only: no JS at all
    assert "▶" in html                # the in-flight glyph


def test_cli_gate_off_refuses_and_writes_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    # Arrange
    ws = _full_ws(tmp_path)
    monkeypatch.delenv("KUNGLAO_DASHBOARD", raising=False)
    out_rel = ws / "runs" / "dashboard.html"

    # Act
    rc = dashboard.main([str(ws)])

    # Assert
    assert rc == 0
    assert not out_rel.exists()
    assert "KUNGLAO_DASHBOARD" in capsys.readouterr().out


def test_cli_gate_on_renders_runs_dashboard_html(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    # Arrange
    ws = _full_ws(tmp_path)
    monkeypatch.setenv("KUNGLAO_DASHBOARD", "1")
    out_rel = ws / "runs" / "dashboard.html"

    # Act
    rc = dashboard.main([str(ws)])

    # Assert
    assert rc == 0
    html = out_rel.read_text(encoding="utf-8")
    for title in PANELS:
        assert title in html


def test_cli_html_flag_forces_one_render_even_when_gate_off(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    ws = _full_ws(tmp_path)
    monkeypatch.delenv("KUNGLAO_DASHBOARD", raising=False)
    out = tmp_path / "forced.html"

    # Act
    rc = dashboard.main([str(ws), "--html", str(out)])

    # Assert
    assert rc == 0
    assert out.is_file()
    assert "ATTENTION" in out.read_text(encoding="utf-8")


def test_cli_watch_refuses_and_names_the_wiring_point(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    # Arrange
    ws = _full_ws(tmp_path)
    monkeypatch.delenv("KUNGLAO_DASHBOARD", raising=False)

    # Act
    rc = dashboard.main([str(ws), "--watch"])

    # Assert
    assert rc == 2
    assert "tick" in capsys.readouterr().out
    assert not (ws / "runs" / "dashboard.html").exists()
