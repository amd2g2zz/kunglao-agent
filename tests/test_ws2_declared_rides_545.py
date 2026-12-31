# -*- coding: utf-8 -*-
"""Declared dispatch receipts and keyed settlement.

#1033 supersedes the old pi=1 and declaration-injected-candidate assumptions.
A declared action remains identified, behavior probability stays unknown,
and an outage never fabricates candidate support. Direct MC is deferred to #1034.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from e2e import checkpoints, llm_faces, model  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr.posterior_bank import PosteriorBank  # noqa: E402

FAMILY = "static-decompile"


def _ws(tmp_path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        "claims:\n- id: C-004\n  status: OPEN\n", encoding="utf-8")
    return ws


def _ctx(ws, declared: str):
    state = model.RunState(
        run_id="r", unit="u", family="release", repo=str(ROOT),
        task_dir=str(ROOT), ws=str(ws),
        evidence_dir=str(ws.parent / "ev"),
        budget_seconds=10, llm_mode="dry", started_ts="t",
        started_monotonic=0.0,
        anchors={"goal_verbatim": "g", "success_criterion": "s",
                 "verification_method": "reproduction"},
        method_family=declared)
    face = type("_Face", (), {"launch_dispatch": staticmethod(
        lambda request: "h")})()
    return checkpoints.RunContext(state=state, runner=object(), face=face,
                                  clock=object(), sleep_fn=lambda _s: None)


def _envelopes(ws) -> list[dict]:
    out = []
    p = ws / "runs" / "logs" / "e2e-audit.jsonl"
    for line in p.read_text(encoding="utf-8").splitlines():
        if "method_family_recorded" not in line:
            continue
        e = json.loads(line)
        d = e.get("detail")
        if isinstance(d, str):
            d = json.loads(d)
        out.append(d)
    return out




def test_sampler_failure_still_records_propensity_1(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    ctx = _ctx(ws, FAMILY)
    monkeypatch.setattr(checkpoints, "_sample_envelope_family",
                        lambda *a, **k: ("", None))
    request, _handle = checkpoints._launch_dispatch(ctx, "C-004", set())
    assert request.method_family == FAMILY
    env = _envelopes(ws)[-1]
    receipt = env["envelope"]
    assert receipt["propensity"] is None
    assert receipt["probability_source"] == "unknown"
    assert receipt["actual_method_family"] == FAMILY
    assert receipt.get("sampled_family") is None
    assert receipt["candidates"] == {}


def test_undeclared_path_stamps_the_exact_selection_law(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    from rlvr import priors
    (ws / "task_spec.yaml").write_text("family: static-replay\n")
    priors.seed_intake_prior(ws, families=[FAMILY])
    ctx = _ctx(ws, "")  # no declaration -> the sampler decides
    request, _handle = checkpoints._launch_dispatch(ctx, "C-004", set())
    assert request.method_family, "the sampler picked a family"
    receipt = _envelopes(ws)[-1]["envelope"]
    assert receipt.get("propensity") is not None
    assert receipt.get("probability_source") == "selection_law_exact"
    assert not receipt.get("declared"), \
        "the sampled path keeps its exact selection-law propensity, never the forced 1.0"
    assert q_cells.JSONLQStore(ws).observations(), \
        "the dispatch row is recorded either way"


def test_settle_unmatched_dispatch_writes_no_store_row(
        tmp_path, monkeypatch):
    """No pending q-cell dispatch row -> no family attribution -> the
    honest gap: no store row, never a fabricated bucket."""
    ws = _ws(tmp_path)
    ctx = _ctx(ws, "")
    monkeypatch.setattr(checkpoints, "_sample_envelope_family",
                        lambda *a, **k: ("", None))
    # a settle with NO launch at all (no dispatch row, no transition):
    checkpoints._land_dispatch(
        ctx, "C-404",
        llm_faces.ActRecord(claim="C-404", mode="auto", outcome="TIMEOUT",
                            detail={}),
        set(), {"acts": []})
    assert PosteriorBank(ws).load_rows() == [], \
        "unmatched settlements never fabricate store rows"




def test_executor_rejects_a_revoked_method_before_recording(tmp_path):
    ws = _ws(tmp_path)
    (ws / "task_spec.yaml").write_text(
        "constraints:\n  dynamic_re: forbidden\n", encoding="utf-8")
    ctx = _ctx(ws, "dynamic-trace")
    request, _ = checkpoints._launch_dispatch(ctx, "C-004", set())
    assert request is None
    assert q_cells.dispatch_rows(ws) == []


def test_executor_replaying_a_result_does_not_bank_twice(tmp_path):
    ws = _ws(tmp_path)
    request, _ = checkpoints._launch_dispatch(_ctx(ws, FAMILY), "C-004", set())
    act = llm_faces.ActRecord(
        claim="C-004", mode="auto", outcome="DISPATCHED", detail={})
    ctx = _ctx(ws, FAMILY)
    for _ in range(2):
        checkpoints._land_dispatch(
            ctx, act.claim, act, set(), {"acts": []},
            attempt_id=request.launch_id, dispatch_id=request.dispatch_id)
    assert q_cells.banked_mass(ws, request.dispatch_id)[2] == 1
