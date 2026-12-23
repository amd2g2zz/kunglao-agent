# -*- coding: utf-8 -*-
"""tests/test_cost_breaker_1197.py — cost attribution + control-plane
breaker.

The live defect: cockpit alarms reported ``analysis=0`` and ratios up to
1.5e7 because the analysis side counted worker OUTPUT tokens only — the
worker transcripts' 198M input tokens (the actual analysis-side spend)
were excluded. This suite pins the corrected split (worker input + cache
+ output), the blind-sample suppression, and the runtime-switched
``machine <= analysis x k`` breaker at dispatch admission.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cost_input_capture as cic  # noqa: E402
import worker_budget_sinks as sinks  # noqa: E402


def _row(*, sidechain: bool, inp: int = 0, cache: int = 0,
         out: int = 0) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": "2026-12-12T00:00:00.000Z",
        "isSidechain": sidechain,
        "message": {"role": "assistant", "usage": {
            "input_tokens": inp, "cache_read_input_tokens": cache,
            "output_tokens": out}},
    })


def _session(tmp_path: Path, main_rows: list[str],
             workers: dict[str, list[str]] | None = None) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    tx = proj / "sess-1.jsonl"
    tx.write_text("\n".join(main_rows) + "\n", encoding="utf-8")
    if workers:
        side = proj / "sess-1" / "subagents"
        side.mkdir(parents=True, exist_ok=True)
        for name, rows in workers.items():
            (side / name).write_text("\n".join(rows) + "\n",
                                     encoding="utf-8")
    return tx


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _face(ws: Path, *, machine: int, analysis_input: int,
          analysis_output: int, ts: str | None = None) -> dict:
    now = ts or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    total = analysis_input + analysis_output
    doc = {
        "ts": now,
        "machine_input_tokens": machine,
        "analysis_input_tokens": analysis_input,
        "analysis_output_tokens": analysis_output,
        "analysis_total_tokens": total,
        "ratio": machine / max(total, 1) if total else 0.0,
        "alarm": bool(total) and machine / max(total, 1) > 1.0,
    }
    (ws / cic.COCKPIT_RATIO_REL).write_text(json.dumps(doc),
                                            encoding="utf-8")
    return doc


# --------------------------------------------------------------- attribution
def test_analysis_side_counts_worker_input_and_output(tmp_path):
    tx = _session(
        tmp_path, [_row(sidechain=False, inp=1000)],
        workers={"agent-a.jsonl": [_row(sidechain=True, inp=2000,
                                        cache=500, out=100)]})
    machine, analysis = cic._fold_usage(tx)
    assert machine == 1000, "machine stays orchestrator input only"
    assert analysis == 2600, (
        "analysis spend is worker input + cache + output — the live run's "
        "198M worker input tokens are the denominator that was missing")
    face = cic.cockpit_ratio(_ws(tmp_path), tx)
    assert face["analysis_input_tokens"] == 2500
    assert face["analysis_output_tokens"] == 100
    assert face["analysis_total_tokens"] == 2600
    assert face["ratio"] == 1000 / 2600


def test_blind_sample_is_marked_and_never_alarms(tmp_path):
    """The pre-worker window has no analysis sample — it is BLIND, not a
    15M:1 ratio against analysis=0."""
    ws = _ws(tmp_path)
    tx = _session(tmp_path, [_row(sidechain=False, inp=15_000_000)])
    face = cic.cockpit_ratio(ws, tx)
    assert face["analysis_total_tokens"] == 0
    assert face["analysis_blind"] is True
    assert face["ratio"] is None
    assert face["alarm"] is False
    actions: list[str] = []
    for path in (ws / "runs" / "logs").glob("kunglao-*.jsonl"):
        actions += [json.loads(ln).get("action")
                    for ln in path.read_text(encoding="utf-8").splitlines()
                    if ln.strip()]
    assert "cockpit_ratio_alarm" not in actions


def test_alarm_ratio_uses_the_analysis_total(tmp_path):
    ws = _ws(tmp_path)
    tx = _session(tmp_path, [_row(sidechain=False, inp=9000)],
                  workers={"agent-a.jsonl": [
                      _row(sidechain=True, inp=100, out=1000)]})
    face = cic.cockpit_ratio(ws, tx)
    assert face["alarm"] is True
    assert face["ratio"] == 9000 / 1100


# ------------------------------------------------------------------- breaker
def test_breaker_constant_and_runtime_switch_are_declared():
    import runtime_switches as rs
    assert cic.COST_BREAKER_K == 2.0
    assert rs.get_float("KUNGLAO_COST_BREAKER_K") == 2.0
    assert rs.get_bool("KUNGLAO_COST_BREAKER") is True


def test_tripped_breaker_refuses_dispatch_with_a_named_reason(
        tmp_path, capsys):
    ws = _ws(tmp_path)
    _face(ws, machine=3000, analysis_input=400, analysis_output=600)
    assert sinks.check_cost_breaker({"workspace": str(ws)})[0] is False
    paths = {
        "workspace": str(ws),
        "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }
    rc = sinks.pre_check(
        {"tool_input": {"name": "w", "description": "",
                        "prompt": '{"kunglao_dispatch": {"version": 2, '
                                  '"claim": "C-001", "tier": 1, '
                                  '"tools": ["grep"], "agent": "w"}}'}},
        paths)
    err = capsys.readouterr().err
    assert rc == 2, err
    assert "REJECT costbreaker" in err
    assert "machine=3000" in err and "analysis=1000" in err
    telemetry = ws / "runs" / "gate-telemetry.jsonl"
    rows = [json.loads(ln) for ln in telemetry.read_text(
        encoding="utf-8").splitlines() if ln.strip()]
    assert rows[-1]["gate"] == "worker_budget.costbreaker"
    assert rows[-1]["rc"] == 2


def test_switch_off_is_the_recorded_escape(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    _face(ws, machine=3000, analysis_input=400, analysis_output=600)
    monkeypatch.setenv("KUNGLAO_COST_BREAKER", "0")
    ok, reason = sinks.check_cost_breaker({"workspace": str(ws)})
    assert ok is True and reason == ""


def test_cold_stale_and_blind_faces_fail_open(tmp_path, monkeypatch):
    # cold: no face
    ws = _ws(tmp_path)
    assert sinks.check_cost_breaker({"workspace": str(ws)}) == (True, "")
    # stale: older than the sample TTL
    old = (datetime.now(timezone.utc)
           - timedelta(minutes=cic.COCKPIT_FACE_TTL_MIN + 1)
           ).strftime("%Y-%m-%dT%H:%M:%SZ")
    _face(ws, machine=3000, analysis_input=100, analysis_output=0, ts=old)
    assert sinks.check_cost_breaker({"workspace": str(ws)}) == (True, "")
    # blind: analysis_total == 0
    _face(ws, machine=3000, analysis_input=0, analysis_output=0,
          ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert sinks.check_cost_breaker({"workspace": str(ws)}) == (True, "")


def test_breaker_trips_only_beyond_k(tmp_path):
    ws = _ws(tmp_path)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _face(ws, machine=2500, analysis_input=500, analysis_output=500, ts=now)
    verdict = cic.breaker_verdict(ws)
    assert verdict["tripped"] is True  # 2500 > 1000 x 2.0
    assert verdict["k"] == 2.0
    assert verdict["ratio"] == 2.5
    _face(ws, machine=2000, analysis_input=500, analysis_output=500, ts=now)
    assert cic.breaker_verdict(ws)["tripped"] is False  # 2000 <= 1000 x 2.0
