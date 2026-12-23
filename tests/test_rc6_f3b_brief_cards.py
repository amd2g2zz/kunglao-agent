# -*- coding: utf-8 -*-
"""tests/test_rc6_f3b_brief_cards.py — rc6 F3b brief/cards/group-route/legacy-fold.

Pins the four P1 gaps:

  K11 worker brief injection has a production caller: the PreToolUse
      Agent hook appends the pending decision's signal binding and the
      applicable compose cards to the dispatch prompt via updatedInput
      (idempotent, fail-open loud).
  K12 compose cards consume the production settlement band vocabulary
      (TRAJECTORY) with the same direction semantics and the existing
      3-consecutive same-direction floor.
  K13 group settlement (target=None) routes through the same censoring
      route check as the target branch — censored/pending banks nothing.
  K15 decision seeds derive from the A1 selection face, never from
      legacy ladder/signed-step rows; audit/report faces still render.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import worker_budget_sinks as sinks  # noqa: E402
from rlvr import compose  # noqa: E402
from rlvr import ledger as rl  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import scalar  # noqa: E402
from rlvr import settlement_wire as wire  # noqa: E402
from rlvr import signal_binding  # noqa: E402

FAM = "static-decompile"


# ---------------------------------------------------------------- K11 -------

def _hook_paths(ws: Path) -> dict:
    ws.mkdir(parents=True, exist_ok=True)
    import event_loop
    event_loop.register_listener(ws, session="f3b-t")
    return {
        "workspace": str(ws),
        "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }


def _hook_prompt(family: str = FAM) -> str:
    env = {"version": 1, "claim": "C-001", "tier": 1,
           "tools": ["grep"], "agent": "w-test",
           "method_family": family, "action_type": "static_re",
           "context_recipe": "facts_snapshot",
           "verification_mode": "replay", "control": "orchestrator"}
    return json.dumps({"kunglao_dispatch": env}) + "\nfacts-snapshot: 1 facts"


def _hook_ws(tmp_path: Path, *, binding: bool = True,
             cards: bool = False) -> tuple[Path, dict]:
    ws = tmp_path / "ws"
    paths = _hook_paths(ws)
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001",
                                    "status": "IN_PROGRESS"}]}),
        encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "constraints:\n  vm_detonation: allowed\n", encoding="utf-8")
    if binding:
        from rlvr import rollout_chain
        b = signal_binding.binding(ws, "C-001", FAM)
        out = rollout_chain.write_pending(
            ws, decision_id="cd-f3b-1", claim="C-001", family=FAM,
            prompt_binding=b)
        assert out["written"], out
    if cards:
        fp = "abcdabcdabcd"
        card = compose.mint_card(
            kind="success_recipe", scope_fingerprint=fp,
            method_family=FAM,
            text="prefer this family for matching states; verify first",
            backing_refs=["task/card-1"], minted_tick=1,
            minted_settlements=2)
        compose.save_card(ws, card)
    return ws, paths


def _hook_payload(prompt: str, tool_use_id: str | None = None) -> dict:
    payload: dict = {"tool_input": {"name": "w-test", "description": "",
                                    "prompt": prompt}}
    if tool_use_id is not None:
        payload["tool_name"] = "Agent"
        payload["tool_use_id"] = tool_use_id
    return payload


def _updated_prompt(capsys) -> tuple[dict, str | None]:
    out = capsys.readouterr().out
    if not out.strip():
        return {}, None
    resp = json.loads(out)
    updated = (resp.get("hookSpecificOutput") or {}).get("updatedInput")
    if not isinstance(updated, dict):
        return resp, None
    return resp, updated.get("prompt")


def _extract_block(prompt: str) -> dict:
    """Parse the JSON block between the KUNGLAO_DISPATCH_CONTEXT fences."""
    start = prompt.index("```json")
    end = prompt.index("```", start + len("```json"))
    return json.loads(prompt[start + len("```json"):end])


def test_k11_hook_emits_updated_input_with_binding_and_cards(tmp_path, capsys):
    ws, paths = _hook_ws(tmp_path, binding=True, cards=True)
    prompt = _hook_prompt()
    rc = sinks.pre_check(_hook_payload(prompt), paths)
    assert rc == 0, capsys.readouterr().err
    _resp, updated_prompt = _updated_prompt(capsys)
    assert updated_prompt is not None, "the hook must emit updatedInput"
    assert updated_prompt.startswith(prompt)
    assert "KUNGLAO_DISPATCH_CONTEXT" in updated_prompt
    block = _extract_block(updated_prompt)
    assert block["claim_id"] == "C-001"
    assert block["signal_binding"]["schema"] == signal_binding.SCHEMA
    assert block["signal_binding"]["prompt_fields"]["family"] == FAM
    cards = (block.get("worker_cards") or {}).get("cards") or []
    assert any(c.get("method_family") == FAM for c in cards), cards
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-001.json")
        .read_text(encoding="utf-8"))
    assert pending.get("consumed_by")


def test_k11_verifier_role_dispatches_get_no_brief_and_keep_pending(
        tmp_path, capsys):
    for agent in ("kunglao-redteam", "kunglao-settler", "verdict-scorer"):
        ws, paths = _hook_ws(tmp_path / agent, binding=True, cards=True)
        payload = _hook_payload(_hook_prompt(FAM))
        payload["tool_input"]["name"] = agent
        rc = sinks.pre_check(payload, paths)
        captured = capsys.readouterr()
        assert rc == 0, f"{agent}: {captured.err}"
        assert "updatedInput" not in captured.out, (
            f"{agent}: verifier-role dispatch must get no worker brief")
        doc = json.loads(
            (ws / "runs" / ".chain-decisions" / "pending-C-001.json")
            .read_text(encoding="utf-8"))
        assert not doc.get("consumed_by"), (
            f"{agent}: verifier dispatch consumed the pending decision")
        assert not doc.get("stale")


def test_k11_no_binding_or_cards_emits_no_updated_input(tmp_path, capsys):
    ws, paths = _hook_ws(tmp_path, binding=False, cards=False)
    rc = sinks.pre_check(_hook_payload(_hook_prompt()), paths)
    assert rc == 0, capsys.readouterr().err
    _resp, updated_prompt = _updated_prompt(capsys)
    assert updated_prompt is None, "no binding/cards -> no updatedInput"


def test_k11_cards_from_dispatch_envelope_family_without_decision(
        tmp_path, capsys):
    ws, paths = _hook_ws(tmp_path, binding=False, cards=True)
    rc = sinks.pre_check(_hook_payload(_hook_prompt(FAM)), paths)
    assert rc == 0, capsys.readouterr().err
    _resp, updated_prompt = _updated_prompt(capsys)
    assert updated_prompt is not None
    block = _extract_block(updated_prompt)
    assert "signal_binding" not in block
    cards = (block.get("worker_cards") or {}).get("cards") or []
    assert any(c.get("method_family") == FAM for c in cards), cards


def test_k11_stale_consumed_decision_does_not_leak_into_later_dispatch(
        tmp_path, capsys):
    ws, paths = _hook_ws(tmp_path, binding=True, cards=True)
    rc = sinks.pre_check(_hook_payload(_hook_prompt(FAM)), paths)
    assert rc == 0, capsys.readouterr().err
    _resp, once = _updated_prompt(capsys)
    assert once is not None
    # a later dispatch of the claim with a DIFFERENT envelope family: the
    # consumed decision is marked stale by the gate; neither its binding
    # nor its old-family cards may ride this prompt.
    rc2 = sinks.pre_check(
        _hook_payload(_hook_prompt("dynamic-trace")), paths)
    assert rc2 == 0, capsys.readouterr().err
    _resp2, later = _updated_prompt(capsys)
    assert later is None, "stale pending decision leaked into a later dispatch"


def test_k11_corrupt_pending_decision_warns_and_fails_open(
        tmp_path, capsys):
    ws, paths = _hook_ws(tmp_path, binding=False, cards=False)
    d = ws / "runs" / ".chain-decisions"
    d.mkdir(parents=True, exist_ok=True)
    (d / "pending-C-001.json").write_text("{not json", encoding="utf-8")
    rc = sinks.pre_check(_hook_payload(_hook_prompt()), paths)
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "updatedInput" not in captured.out
    assert "pending_decision" in captured.err


def test_k11_reentry_is_idempotent(tmp_path, capsys):
    ws, paths = _hook_ws(tmp_path, binding=True, cards=True)
    prompt = _hook_prompt()
    rc = sinks.pre_check(_hook_payload(prompt), paths)
    assert rc == 0, capsys.readouterr().err
    _resp, once = _updated_prompt(capsys)
    assert once is not None
    assert once.count("KUNGLAO_DISPATCH_CONTEXT") == 2  # open + close marker
    rc2 = sinks.pre_check(
        _hook_payload(once, "toolu_f3b_2"), paths)
    assert rc2 == 0, capsys.readouterr().err
    _resp2, twice = _updated_prompt(capsys)
    assert twice is None, "an already-injected prompt must not re-inject"


def test_k11_render_fault_fails_open_loud(tmp_path, capsys, monkeypatch):
    import dispatch_context
    ws, paths = _hook_ws(tmp_path, binding=True, cards=True)

    def _boom(*_a, **_kw):
        raise RuntimeError("f3b-render-boom")

    monkeypatch.setattr(dispatch_context, "worker_brief_inject", _boom)
    rc = sinks.pre_check(_hook_payload(_hook_prompt()), paths)
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "updatedInput" not in captured.out, captured.out
    assert "worker_brief" in captured.err
    assert "f3b-render-boom" in captured.err


# ---------------------------------------------------------------- K12 -------

def _traj_row(ws: Path, rid: str, family: str, *, reward: float,
              tier: str) -> None:
    """One production-shaped blind-task settlement row: band TRAJECTORY,
    traffic reward/tier, method_family signal (scalar.apply_trajectory_settlement
    shape)."""
    full = f"task/{rid}"
    out = rl.record(
        ws, kind="task", anchor=rid, rollout_id=full,
        signals=[{"type": "method_family", "source": "envelope",
                  "value": family, "ts": "2026-12-14T00:00:00Z"}])
    assert out.get("appended") is True, out
    out = rl.settle(ws, full, {
        "reward": reward, "band": "TRAJECTORY",
        "rule_id": scalar.RULE_TRAJECTORY_CREDIT,
        "evidence_refs": [full], "tier": tier})
    assert out.get("appended") is True, out


def test_k12_three_production_failures_mint_dead_path(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    for i in range(3):
        _traj_row(ws, f"f-{i}", FAM, reward=0.0, tier="RED")
    report = compose.refresh_cards(ws, tick=1)
    cards = compose.load_cards(ws)
    dead = [c for c in cards if c["kind"] == "dead_path"
            and c["method_family"] == FAM]
    assert report["minted"] == 1 and len(dead) == 1, report
    assert dead[0]["backing_refs"] == [
        "task/f-0", "task/f-1", "task/f-2"]


def test_k12_three_production_successes_mint_success_recipe(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    for i in range(3):
        _traj_row(ws, f"s-{i}", FAM, reward=1.0, tier="GOLD")
    report = compose.refresh_cards(ws, tick=1)
    cards = compose.load_cards(ws)
    good = [c for c in cards if c["kind"] == "success_recipe"
            and c["method_family"] == FAM]
    assert report["minted"] == 1 and len(good) == 1, report


def test_k12_two_rows_do_not_mint(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    for i in range(2):
        _traj_row(ws, f"f-{i}", FAM, reward=0.0, tier="RED")
    report = compose.refresh_cards(ws, tick=1)
    assert report["minted"] == 0
    assert compose.load_cards(ws) == []
    assert report["held_back"]


def test_k12_mixed_directions_do_not_mint(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    _traj_row(ws, "f-0", FAM, reward=0.0, tier="RED")
    _traj_row(ws, "s-1", FAM, reward=1.0, tier="GOLD")
    _traj_row(ws, "f-2", FAM, reward=0.0, tier="RED")
    report = compose.refresh_cards(ws, tick=1)
    assert report["minted"] == 0
    assert compose.load_cards(ws) == []


# ---------------------------------------------------------------- K13 -------

def _settle_ws(tmp_path: Path, status: str) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001", "status": status}]}),
        encoding="utf-8")
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": FAM, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim="C-001")
    assert out["appended"], out
    return ws


def _rows(ws: Path) -> list[dict]:
    return qc.JSONLQStore(ws).observations()


def test_k13_group_censored_settlement_banks_nothing(tmp_path):
    ws = _settle_ws(tmp_path, "DEFERRED")
    res = {"settled": True, "settlement": {"reward": 0.8}}
    out = wire._finalize_settlement(ws, "C-001", res, target=None,
                                    awaiting_execution=False)
    rows = _rows(ws)
    assert not [r for r in rows
                if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]
    assert not [r for r in rows if r.get("source") == qc.A1_SOURCE]
    bank = out.get("q_cell_bank") or {}
    assert bank.get("route") == scalar.ROUTE_CENSORED, out


def test_k13_group_pending_settlement_banks_nothing(tmp_path):
    ws = _settle_ws(tmp_path, "NEGATIVE")
    (ws / "facts" / "F001.md").write_text(
        "---\n" + yaml.safe_dump(
            {"id": "F001", "status": "NEGATIVE", "claim_id": "C-001",
             "creator": "C-001"}, sort_keys=False) + "---\n\nbody\n",
        encoding="utf-8")
    res = {"settled": True, "settlement": {"reward": 0.8}}
    out = wire._finalize_settlement(ws, "C-001", res, target=None,
                                    awaiting_execution=False)
    rows = _rows(ws)
    assert not [r for r in rows
                if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]
    assert not [r for r in rows if r.get("source") == qc.A1_SOURCE]
    assert (out.get("q_cell_bank") or {}).get("route") \
        == scalar.ROUTE_PENDING, out


def test_k13_group_clean_settlement_banks_micro_and_a1(tmp_path):
    ws = _settle_ws(tmp_path, "PROVEN")
    res = {"settled": True, "settlement": {"reward": 0.8}}
    out = wire._finalize_settlement(ws, "C-001", res, target=None,
                                    awaiting_execution=False)
    rows = _rows(ws)
    signed = [r for r in rows
              if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]
    a1 = [r for r in rows if r.get("source") == qc.A1_SOURCE]
    assert signed, rows
    assert a1, rows
    assert not (out.get("q_cell_bank") or {}).get("route")


# ---------------------------------------------------------------- K15 -------

def _seed_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001",
                                    "status": "IN_PROGRESS"}]}),
        encoding="utf-8")
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": FAM, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim="C-001")
    assert out["appended"], out
    return ws


def _seed_signature(ws: Path) -> int:
    return qc.q_cells_seed_state(ws)[0].getrandbits(64)


def test_k15_legacy_rows_do_not_move_the_decision_seed(tmp_path):
    ws = _seed_ws(tmp_path)
    base = _seed_signature(ws)
    # ladder solve row, dense step row, ladder residual, judge bonus
    assert qc.observe_settlement(ws, "C-001", 0.9)["appended"]
    assert qc.observe_step_credit(ws, "C-001", 0.4)["appended"]
    assert qc.observe_step_calibration(
        ws, "C-001", 0.1, failure_delta=0.1)["appended"]
    assert qc.observe_judge_bonus(ws, "C-001", 0.2)["appended"]
    # legacy writers' rows are audit-only on both learning faces
    assert qc.selection_fold(qc.JSONLQStore(ws), gamma=1.0).cells == {}
    micro = qc.micro_fold(qc.JSONLQStore(ws), gamma=1.0)
    assert all(c.success == 0.0 and c.failure == 0.0
               for c in micro.cells.values()), micro.cells
    # signed step credit moves the micro face but never the seed
    assert qc.observe_signed_step_credit(ws, "C-001", -0.6)["appended"]
    assert qc.micro_fold(qc.JSONLQStore(ws), gamma=1.0).cells
    assert _seed_signature(ws) == base


def test_k15_a1_rows_move_the_decision_seed(tmp_path):
    ws = _seed_ws(tmp_path)
    base = _seed_signature(ws)
    out = qc.observe_reward(
        ws, "C-001",
        {"completion": 1.0, "milestone_progress": 0.0,
         "cost_term": 0.0, "r": 0.8},
        rubric_version=1)
    assert out["appended"], out
    assert qc.selection_fold(qc.JSONLQStore(ws), gamma=1.0).cells
    assert _seed_signature(ws) != base


def test_k15_audit_faces_still_render(tmp_path):
    import rl_digest
    ws = _seed_ws(tmp_path)
    assert qc.observe_settlement(ws, "C-001", 0.9)["appended"]
    assert qc.observe_signed_step_credit(ws, "C-001", -0.4)["appended"]
    table = qc.cell_table(ws)
    assert table["schema"] == qc.CELLS_SCHEMA
    assert table["cells"], table
    report = qc.reindex(tmp_path)
    assert report["schema"] == qc.REINDEX_SCHEMA
    assert report["cells"], report
    move = rl_digest._cell_move_text(ws, "C-001")
    assert "cell α" in move
