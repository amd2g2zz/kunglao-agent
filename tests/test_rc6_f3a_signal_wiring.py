# -*- coding: utf-8 -*-
"""tests/test_rc6_f3a_signal_wiring.py — rc6 F3a signal-face wiring.

Pins the eight e1219 wiring gaps (K8, K9, K10, K14, K16, K17, K18, K19):

  K8  observe_reward / observe_signed_step_credit reach the event bus
      (settle.appended receipts) and the observation face; a legacy
      ladder row does not drive the policy.
  K9  the blind SubagentStop path banks the gated signed step credit.
  K10 the A1 settle resolves the register status and creates the pool
      episode (milestones drive progress when present).
  K14 the blind ledger row (apply_trajectory_settlement) stamps the
      rubric version.
  K16 micro calibration reads settled/verification-derived evidence,
      never worker-writable fact frontmatter.
  K17 two consecutive decide invocations keep the policy posterior.
  K18 the step receipt carries its credit (observable); credit.banked
      and credit.clawback have production emitters.
  K19 sealed-only latest-reward read; anchor-scoped micro family mass;
      the verified-dead faces are deleted.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
for _p in (ROOT / "scripts", ROOT / "hooks", HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import decide_face  # noqa: E402
import event_loop  # noqa: E402
import round_closure  # noqa: E402
from rlvr import episode_pool  # noqa: E402
from rlvr import launch_stash  # noqa: E402
from rlvr import ledger as rl  # noqa: E402
from rlvr import learning_seal as seal  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import reward_signal as rs  # noqa: E402
from rlvr import rubric  # noqa: E402
from rlvr import scalar  # noqa: E402
from rlvr import signal_binding  # noqa: E402
from rlvr import step_ledger  # noqa: E402

FAM = "static-decompile"


def _ws(tmp_path: Path, claims=None) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    rows = claims or [{"id": "C-001", "status": "IN_PROGRESS"}]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    return ws


def _registry(ws: Path) -> None:
    event_loop.emit(ws, "run.launched", {"task": "seed"})


def _events(ws: Path) -> list[dict]:
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text(
        encoding="utf-8"))
    return doc.get("events", [])


def _dispatch(ws: Path, claim: str, family: str = FAM,
              dispatch_id: str | None = None,
              signature: str | None = None) -> dict:
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": family, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim, dispatch_id=dispatch_id, signature=signature)
    assert out["appended"], out
    return out


def _fact(ws: Path, name: str, claim: str, *, status: str = "PROVEN",
          verify_status: str = "passes", **extra) -> Path:
    meta = {"id": name, "type": "fact", "status": status,
            "verify_status": verify_status, "claim_id": claim,
            "creator": claim, "reproduce": "python checker.py", **extra}
    path = ws / "facts" / f"{name}.md"
    path.write_text(
        "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\nbody\n",
        encoding="utf-8")
    return path


def _verification(ws: Path, claim: str, word: str = "verified") -> None:
    (ws / "runs" / f"verification-{claim}.md").write_text(
        f"verifier-identity: checker-a\nverdict: {word}\n",
        encoding="utf-8")


def _observations(ws: Path) -> list[dict]:
    return qc.JSONLQStore(ws).observations()


# --------------------------------------------------------------- K8 -------

def test_k8_new_observation_faces_emit_settle_receipts(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    _dispatch(ws, "C-001")
    reward = qc.observe_reward(
        ws, "C-001",
        {"completion": 1.0, "milestone_progress": 0.0,
         "cost_term": 0.0, "r": 0.8},
        rubric_version=1)
    assert reward["appended"]
    signed = qc.observe_signed_step_credit(
        ws, "C-001", -0.4, reason="step-boundary")
    assert signed["appended"]

    receipts = [e["detail"]["row"] for e in _events(ws)
                if e["kind"] == "settle.appended"]
    a1 = [r for r in receipts
          if r.get("credit_kind") == qc.CREDIT_KIND_A1_REWARD]
    step = [r for r in receipts
            if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]
    assert a1, receipts
    assert a1[-1]["source"] == qc.A1_SOURCE
    assert a1[-1]["credit"] == pytest.approx(0.8)
    assert a1[-1]["method_family"] == FAM
    assert a1[-1]["arm_key"] and a1[-1]["dispatch_id"]
    assert step, receipts
    assert step[-1]["credit"] == pytest.approx(-0.4)
    assert step[-1]["arm_key"] and step[-1]["method_family"] == FAM

    state = event_loop.LoopState(ws)
    observed = [state.update(e) for e in _events(ws)]
    observed = [o for o in observed if o is not None]
    assert any(abs(c - 0.8) < 1e-6 for _a, c in observed), observed
    assert any(abs(c + 0.4) < 1e-6 for _a, c in observed), observed
    assert all(a in event_loop.ACTION_SPACE for a, _c in observed)


def test_k8_legacy_ladder_row_does_not_move_the_policy(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    _dispatch(ws, "C-001")
    out = qc.observe_settlement(ws, "C-001", 1.0)
    assert out["appended"]
    events = _events(ws)
    rows = [e["detail"].get("row") for e in events
            if e["kind"] == "settle.appended"]
    assert rows and any(isinstance(r, dict) and r.get("credit") == 1.0
                        for r in rows), rows
    state = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    for event in events:
        obs = state.update(event)
        if obs is not None:
            policy.observe(*obs)
    assert policy.observations == 0
    assert all(v == 1.0 for v in policy.alpha.values())
    assert all(v == 1.0 for v in policy.beta.values())


# --------------------------------------------------------------- K9 -------

def _stop_ws(tmp_path: Path, *, claim_status: str = "IN_PROGRESS") -> Path:
    ws = _ws(tmp_path, claims=[{"id": "C-001",
                                "status": claim_status}])
    _dispatch(ws, "C-001")
    doc = launch_stash.record_launch(
        ws, "C-001", "static-first", action_type="dispatch")
    assert doc is not None
    stash = ws / "runs" / "dispatch-launch-C-001.json"
    raw = json.loads(stash.read_text(encoding="utf-8"))
    raw["ts"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    stash.write_text(json.dumps(raw), encoding="utf-8")
    _fact(ws, "F900", "C-001")
    (ws / "runs" / "worker-status-C-001.md").write_text(
        "status: DONE\ntokens: 1000\nduration_s: 30\n", encoding="utf-8")
    row = step_ledger.build_step_row(
        session_id="sess-w", tool="Bash", tool_input={"command": "step"},
        tool_response={"stdout": "ok"})
    assert step_ledger.record_step(ws, row) is not None
    return ws


def test_k9_blind_stop_banks_the_signed_step_credit(tmp_path):
    ws = _stop_ws(tmp_path)
    receipt = round_closure._kernel_faces(ws, session_id="sess-w") or {}
    assert receipt.get("step_credit") is not None
    assert receipt.get("credit_banked") is True
    assert float(receipt["step_credit"]) > 0.0
    rows = [r for r in _observations(ws)
            if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]
    assert rows, "the blind stop path must bank the signed step credit"
    assert float(rows[-1]["credit"]) == pytest.approx(
        float(receipt["step_credit"]))


def test_k9_envelope_closed_yields_no_positive_credit(tmp_path):
    ws = _stop_ws(tmp_path, claim_status="REFUTED")
    receipt = round_closure._kernel_faces(ws, session_id="sess-w") or {}
    assert receipt.get("step_credit") == 0.0
    assert receipt.get("credit_banked") is False
    rows = [r for r in _observations(ws)
            if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]
    assert all(float(r["credit"]) <= 0.0 for r in rows), rows


def test_k9_unreproduced_or_cost_only_step_banks_nothing(tmp_path):
    from rlvr import step_credit as sc
    assert sc.signed_step_credit([], outcome="completed",
                                 cost_t=0.5) == 0.0
    assert sc.signed_step_credit(
        [{"status": "PROVEN", "verify_status": "verified",
          "claim_id": "C-001"}],
        outcome="completed", cost_t=0.5) == 0.0
    assert sc.signed_step_credit(
        [{"status": "PROVEN", "verify_status": "passes"}],
        outcome="blocked", cost_t=0.5) == 0.0
    ws = _stop_ws(tmp_path)
    (ws / "facts" / "F900.md").write_text(
        "---\nid: F900\ntype: fact\nstatus: PROVEN\n"
        "verify_status: verified\nclaim_id: C-001\ncreator: C-001\n"
        "---\n\nbody\n", encoding="utf-8")
    receipt = round_closure._kernel_faces(ws, session_id="sess-w") or {}
    assert receipt.get("step_credit") == 0.0
    assert receipt.get("credit_banked") is False
    assert not [r for r in _observations(ws)
                if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]


# --------------------------------------------------------------- K10 ------

def test_k10_proven_claim_default_status_resolves_completion(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "PROVEN"}])
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001")
    assert out["reward"]["completion"] == 1.0
    assert out["reward"]["r"] == pytest.approx(1.0)


def test_k10_settlement_creates_the_pool_episode(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "PROVEN"}])
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001")
    path = episode_pool.episode_path(ws, "C-001")
    assert path.is_file(), "the production settle leg must write the episode"
    doc, _body = __import__("rlvr.episode_schema", fromlist=["read_episode_file"]).read_episode_file(path)
    assert doc["claim"] == "C-001"
    assert doc["reward"]["r"] == pytest.approx(out["reward"]["r"])


def test_k10_episode_milestones_drive_progress(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "PROVEN"}])
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    doc = {
        "schema": "episode/1", "id": "E-C-001", "claim": "C-001",
        "created": "2026-12-15T00:00:00Z",
        "updated": "2026-12-15T00:00:00Z",
        "context_features": ["lane-binary"],
        "commits": [{"seq": 1, "action": "deliver",
                     "summary": "claim settled"}],
        "outcome": {"status": "completed", "verified": True,
                    "evidence_ref": ""},
        "cost": {"tokens": 1000.0, "seconds": 60.0},
        "utility": {"retrievals": 0, "citations": 0, "utility": 0.0},
        "reusable_fragments": [],
        "milestones": [{"id": "M-1", "desc": "verify the result",
                        "verified": True, "evidence_ref": ""}],
        "attribution": "", "surprise": False,
    }
    episode_pool.write_episode(ws, doc)
    out = rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    assert out["reward"]["milestone_progress"] == pytest.approx(1.0)
    assert out["reward"]["r"] == pytest.approx(2.0)


# --------------------------------------------------------------- K14 ------

def test_k14_trajectory_settlement_stamps_rubric_version(tmp_path):
    ws = _ws(tmp_path)
    assert rl.record(ws, kind="task", anchor="C-1", signals=[])[
        "appended"]
    verdict = {"actions": [{"action_id": "a1", "credit": 0.8,
                            "evidence": ["task/C-1"]}],
               "trajectory_credit": 0.8}
    res = scalar.apply_trajectory_settlement(
        ws, "task/C-1", verdict, oracle_verdict="pass",
        has_reproducible_evidence=False)
    assert res["settled"], res
    row = rl.fold(ws, "task/C-1")
    st = (row or {}).get("settlement") or {}
    assert st.get("rubric_version") == rubric.current_version(ws)


# --------------------------------------------------------------- K16 ------

def test_k16_tampered_facts_do_not_raise_micro_calibration(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-001")
    _fact(ws, "F100", "C-001")  # worker-writable frontmatter: PROVEN/passes
    assert qc.observe_signed_step_credit(ws, "C-001", 0.3)["appended"]
    scalar.bank_micro_calibration(ws, "C-001", "C-001")
    cal = [r for r in _observations(ws)
           if r.get("credit_kind") == qc.CREDIT_KIND_MICRO_CALIBRATION]
    assert cal, "calibration row expected (no settled evidence -> endpoint 0)"
    assert float(cal[0]["credit"]) <= 0.0, (
        "a worker-written fact alone must never raise the micro mass")


def test_k16_evidence_settled_claim_calibrates_positive(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-001")
    _verification(ws, "C-001", word="verified")
    assert qc.observe_signed_step_credit(ws, "C-001", 0.3)["appended"]
    scalar.bank_micro_calibration(ws, "C-001", "C-001")
    cal = [r for r in _observations(ws)
           if r.get("credit_kind") == qc.CREDIT_KIND_MICRO_CALIBRATION]
    assert cal, "an evidence-settled claim must calibrate"
    assert float(cal[0]["credit"]) > 0.0


# --------------------------------------------------------------- K17 ------

def test_k17_consecutive_decide_invocations_retain_the_posterior(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "IN_PROGRESS"}])
    (ws / "runs" / "worker-status-C-001.md").write_text(
        "[x] step: s1 | status: in-progress\n", encoding="utf-8")
    event_loop.emit(ws, "credit.banked", {
        "arm": "run_chain", "credit": 1.0,
        "row": {"credit": 1.0, "credit_kind": qc.CREDIT_KIND_SIGNED_STEP,
                "method_family": "probe", "claim": "C-001"}})
    state_path = ws / "runs" / "thompson-policy.json"
    decide_face.decide_once(ws, seed=1)
    assert state_path.is_file(), "decide must persist the policy state"
    first = json.loads(state_path.read_text(encoding="utf-8"))
    assert first["alpha"]["run_chain"] == pytest.approx(2.0)
    assert first["observations"] == 1
    decide_face.decide_once(ws, seed=1)
    second = json.loads(state_path.read_text(encoding="utf-8"))
    assert second["alpha"]["run_chain"] == pytest.approx(2.0)
    assert second["observations"] == 1
    # the decide turn never swallows control events for the loop listener
    assert any(e["kind"] == "credit.banked"
               for e in event_loop.iter_pending(ws))


def test_k17_terminal_decide_persists_the_observed_posterior(tmp_path):
    ws = _ws(tmp_path, claims=[])
    event_loop.emit(ws, "credit.banked", {
        "arm": "run_chain", "credit": 1.0,
        "row": {"credit": 1.0, "credit_kind": qc.CREDIT_KIND_SIGNED_STEP,
                "method_family": "probe", "claim": "C-001"}})
    decide_face.decide_once(ws, seed=1)
    doc = json.loads(
        (ws / "runs" / "thompson-policy.json").read_text(encoding="utf-8"))
    assert doc["alpha"]["run_chain"] == pytest.approx(2.0)
    assert doc["observations"] == 1
    assert any(e["kind"] == "credit.banked"
               for e in event_loop.iter_pending(ws))


# --------------------------------------------------------------- K18 ------

def test_k18_step_receipt_observation_is_non_none(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    round_closure.emit_loop_events(
        ws, {"claim": "C-002", "attempt_id": "a-1", "step_id": "s-1",
             "outcome": "completed", "step_credit": 0.55,
             "credit_banked": True}, "sess-1")
    settle = [e for e in _events(ws) if e["kind"] == "settle.appended"]
    assert settle
    state = event_loop.LoopState(ws)
    obs = state.update(settle[-1])
    assert obs is not None
    assert obs[1] == pytest.approx(0.55)


def test_k18_unbanked_step_receipt_is_not_observed(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    round_closure.emit_loop_events(
        ws, {"claim": "C-002", "step_id": "s-1", "step_credit": 0.9,
             "credit_banked": False}, "sess-1")
    settle = [e for e in _events(ws) if e["kind"] == "settle.appended"]
    assert settle
    state = event_loop.LoopState(ws)
    assert all(state.update(e) is None for e in settle)


def test_k18_stop_step_credit_is_observed_once(tmp_path):
    ws = _stop_ws(tmp_path)
    _registry(ws)
    receipt = round_closure._kernel_faces(ws, session_id="sess-w") or {}
    assert receipt.get("credit_banked") is True
    assert receipt.get("credit_emitted") is True
    state = event_loop.LoopState(ws)
    obs = [state.update(e) for e in _events(ws)
           if e["kind"] == "settle.appended"]
    observed = [o[1] for o in obs if o is not None]
    target = float(receipt["step_credit"])
    assert sum(1 for c in observed if abs(c - target) < 1e-9) == 1


def test_k17_pending_event_applies_once_after_many_seen_keys(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "IN_PROGRESS"}])
    (ws / "runs" / "worker-status-C-001.md").write_text(
        "[x] step: s1 | status: in-progress\n", encoding="utf-8")
    event_loop.emit(ws, "credit.banked", {
        "arm": "run_chain", "credit": 1.0,
        "row": {"credit": 1.0, "credit_kind": qc.CREDIT_KIND_SIGNED_STEP,
                "method_family": "probe", "claim": "C-001"}})
    state_path = ws / "runs" / "thompson-policy.json"
    state_path.write_text(json.dumps({
        "schema": decide_face.POLICY_STATE_SCHEMA,
        "alpha": {a: 1.0 for a in event_loop.ACTION_SPACE},
        "beta": {a: 1.0 for a in event_loop.ACTION_SPACE},
        "observations": 0,
        "seen_events": [f"old-{i:04d}" for i in range(300)],
    }), encoding="utf-8")
    decide_face.decide_once(ws, seed=1)
    first = json.loads(state_path.read_text(encoding="utf-8"))
    assert first["alpha"]["run_chain"] == pytest.approx(2.0)
    assert first["observations"] == 1
    assert all(not k.startswith("old-") for k in first["seen_events"])
    assert first["seen_events"]
    decide_face.decide_once(ws, seed=1)
    second = json.loads(state_path.read_text(encoding="utf-8"))
    assert second["alpha"]["run_chain"] == pytest.approx(2.0)
    assert second["observations"] == 1


def test_k18_positive_topup_with_negative_failure_delta_is_banked(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    _dispatch(ws, "C-001")
    _verification(ws, "C-001", word="verified")
    assert qc.observe_signed_step_credit(ws, "C-001", -0.5)["appended"]
    out = scalar.bank_micro_calibration(ws, "C-001", "C-001")
    assert out is not None and out.get("appended")
    row = out.get("row") or {}
    assert float(row.get("credit")) > 0.0
    assert float(row.get("failure_delta")) < 0.0
    events = _events(ws)
    assert not [e for e in events if e["kind"] == "credit.clawback"]
    cal_receipts = [
        e["detail"]["row"] for e in events
        if e["kind"] == "settle.appended"
        and e["detail"].get("row", {}).get("credit_kind")
        == qc.CREDIT_KIND_MICRO_CALIBRATION]
    assert cal_receipts
    assert float(cal_receipts[-1]["credit"]) > 0.0
    state = event_loop.LoopState(ws)
    obs = [state.update(e) for e in events
           if e["kind"] == "settle.appended"]
    assert any(o is not None and o[1] > 0.0 for o in obs)


def test_k18_banked_credit_emits_credit_banked(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    _dispatch(ws, "C-001")
    assert qc.observe_signed_step_credit(ws, "C-001", 0.4)["appended"]
    banked = [e for e in _events(ws) if e["kind"] == "credit.banked"]
    assert banked, "a banked credit must emit credit.banked"
    assert banked[-1]["detail"].get("arm")


def test_k18_clawback_emits_credit_clawback(tmp_path):
    ws = _ws(tmp_path)
    _registry(ws)
    _dispatch(ws, "C-001")
    _verification(ws, "C-001", word="refuted")
    assert qc.observe_signed_step_credit(ws, "C-001", 0.9)["appended"]
    out = scalar.bank_micro_calibration(ws, "C-001", "C-001")
    assert out is not None and out.get("appended")
    claw = [e for e in _events(ws) if e["kind"] == "credit.clawback"]
    assert claw, "a negative micro calibration must emit credit.clawback"
    assert claw[-1]["detail"].get("arm")
    assert claw[-1]["detail"].get("reason")


# --------------------------------------------------------------- K19 ------

def test_k19_latest_reward_row_reads_sealed_rows_only(
        tmp_path, monkeypatch):
    key = tmp_path / "learning.key"
    monkeypatch.setattr(seal, "KEY_PATH", key, raising=False)
    monkeypatch.setattr(seal, "_ANCHOR", {"build": None}, raising=False)
    monkeypatch.setattr(seal, "_NOTICE", {"shown": False}, raising=False)
    monkeypatch.setattr(seal, "_FACE", {"shown": False}, raising=False)
    monkeypatch.setattr(seal, "_POSTURE", {"armed": None}, raising=False)
    assert seal.provision()["armed"] is True
    ws = _ws(tmp_path)
    _dispatch(ws, "C-001")
    out = qc.observe_reward(
        ws, "C-001",
        {"completion": 1.0, "milestone_progress": 0.0,
         "cost_term": 0.0, "r": 0.1}, rubric_version=1)
    assert out["appended"]
    raw = {"schema": qc.OBS_SCHEMA, "source": qc.A1_SOURCE,
           "claim": "C-001", "credit": 0.99,
           "reward_block": {"settlement_kind": "PROVEN", "r": 0.99},
           "rubric_version": 1, "ts": "2026-12-31T00:00:00Z"}
    with (ws / "runs" / "experience.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(raw) + "\n")
    latest = rs._latest_reward_row(ws, "C-001")
    assert latest is not None
    assert latest.get("credit") == pytest.approx(0.1)


def test_k19_micro_family_mass_is_anchor_scoped(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-001")
    assert qc.observe_signed_step_credit(ws, "C-001", -0.7)["appended"]
    anchor = qc.task_open_signature(ws)
    other = "000000000000" if anchor != "000000000000" else "111111111111"
    ak = qc.arm_key(FAM, "facts_snapshot", "none", 0)
    out = qc.append_observation(
        ws, other, FAM, -0.9, source="settlement", claim="C-002",
        dispatch_id="C-002", arm_key_col=ak,
        credit_kind=qc.CREDIT_KIND_SIGNED_STEP)
    assert out["appended"]
    fold = qc.micro_fold(qc.default_store(ws))
    anchor_s = sum(c.success for (sig, _a), c in fold.cells.items()
                   if sig == anchor)
    anchor_f = sum(c.failure for (sig, _a), c in fold.cells.items()
                   if sig == anchor)
    all_f = sum(c.failure for c in fold.cells.values())
    assert all_f - anchor_f > 0.5
    binding = signal_binding.binding(ws, "C-001", FAM)
    mass = binding["micro"]["family_mass"][FAM]
    assert mass["failure"] == pytest.approx(round(anchor_f, 6))
    assert mass["success"] == pytest.approx(round(anchor_s, 6))


def test_k19_dead_faces_are_deleted():
    for name in ("on_settlement", "step_reward", "phi_contraction_gain",
                 "audit_fact_mass"):
        assert not hasattr(rs, name), name
    assert not hasattr(event_loop.ThompsonPolicy, "calibrated_mean")
