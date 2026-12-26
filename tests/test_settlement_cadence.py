# -*- coding: utf-8 -*-
"""tests/test_settlement_cadence.py — the worker stop must SURFACE the
settler drain deterministically.

The live run shape this pins: the stop face parked the blind input, but
no convergence decision carrying ``pending_settlements`` followed the
stop, so the settler was never dispatched. The cadence face extends the
worker-stop path: a parked (unruled) blind input with no decision
carrying it yields ONE synchronous convergence decision, persisted
through the canonical decision face (the convergence ledger snapshot and
the decision-snapshot event both carry the conditional key). The
refusal affordances also name the verification action:

  * the write-gate R1 refusal names the red-team dispatch;
  * the completion gate's UNDELIVERED reason names the settler drain
    first when settlements are parked, else the red-team dispatch.

No periodic mechanism is involved: the stop itself is the decide beat.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _factories import write_claims_register, write_hook_state  # noqa: E402

import round_closure as rc  # noqa: E402

CLAIM = "C-9"
OPEN_EXPIRED = "2026-01-01T00:00:00Z"
TOKEN_A = "tok-a"
TOKEN_B = "tok-b"


# ------------------------------------------------------------ fixtures

def _ws(tmp_path: Path) -> Path:
    """A minimal analysis workspace: one in-progress claim + an artifact."""
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "evidence").mkdir()
    (ws / "evidence" / "raw-step.bin").write_bytes(
        b"raw-step-artifact-bytes")
    (ws / "claim-register.yaml").write_text(
        "claims:\n  - id: C-9\n    status: IN_PROGRESS\n", encoding="utf-8")
    return ws


def _seed_pending_step(ws: Path) -> None:
    """A pending worker step (launch stash + session row). The artifact is
    stamped AFTER the launch: the step window is (launch_ts, now] and a
    same-second artifact can land outside it (the settle-wire fixture
    lesson)."""
    from rlvr import launch_stash as ir
    from rlvr import step_ledger as sl
    ir.record_launch(ws, CLAIM, "grab", 0.5, action_type="dispatch")
    artifact = ws / "evidence" / "raw-step.bin"
    stamp = datetime.now(timezone.utc).timestamp()
    os.utime(artifact, (stamp, stamp))
    sl.record_step(ws, {"schema": "step-record/1",
                        "ts": "2026-10-24T11:59:30Z",
                        "session_id": "sess-w", "call_id": "c1",
                        "tool_name": "Bash", "duration_ms": 10})


def _klog_rows(ws: Path) -> list[dict]:
    rows: list[dict] = []
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return rows
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _decision_receipts(ws: Path) -> list[dict]:
    """The persisted canonical decision receipts (the ``decision_snapshot``
    event detail — the face the stop's decide beat persists)."""
    out = []
    for row in _klog_rows(ws):
        if row.get("action") != "decision_snapshot":
            continue
        try:
            out.append(json.loads(str(row.get("detail") or "")))
        except ValueError:
            continue
    return out


def _parked(ws: Path, claim: str) -> None:
    (ws / "runs" / f"settlement-input-{claim}.json").write_text(
        json.dumps({"schema": "blind-settlement-input/1",
                    "identity": "kunglao-settler", "claim": claim,
                    "question": "q?", "artifacts": [],
                    "rules": None}) + "\n", encoding="utf-8")


# --------------------------------------------- 1. the worker-stop cadence

def test_stop_with_parked_input_persists_a_decision_carrying_it(
        tmp_path) -> None:
    ws = _ws(tmp_path)
    _seed_pending_step(ws)
    receipt = rc._kernel_faces(ws, session_id="sess-w", agent_id="w9") or {}

    # the blind input parked (the production writer) ...
    assert (ws / "runs" / f"settlement-input-{CLAIM}.json").is_file()
    assert receipt["blind_settlement"]["parked_claims"] == [CLAIM]
    pending = [{"claim": CLAIM,
                "path": f"runs/settlement-input-{CLAIM}.json"}]

    # ... and the canonical decision face now carries it, tagged with
    # THIS stop invocation's one-shot token
    receipts = _decision_receipts(ws)
    assert receipts, "the stop must persist one convergence decision"
    assert receipts[-1]["pending_settlements"] == pending
    assert receipts[-1]["stop_token"], "the receipt carries the stop token"
    turns = [r for r in _klog_rows(ws) if r.get("action") == "decision_turn"]
    assert turns and "worker.completed" in str(turns[-1].get("detail"))


def test_stop_without_parked_input_runs_no_decision(tmp_path) -> None:
    ws = _ws(tmp_path)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9")
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9")

    assert not list((ws / "runs").glob("settlement-input-*.json"))
    assert _decision_receipts(ws) == []


def test_a_new_stop_token_is_not_suppressed_by_an_older_receipt(
        tmp_path) -> None:
    """The dedupe is scoped to ONE stop invocation: a receipt written by
    an earlier stop must not silence a later one while the settlement is
    still pending."""
    ws = _ws(tmp_path)
    _seed_pending_step(ws)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9",
                     stop_token=TOKEN_A)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9",
                     stop_token=TOKEN_B)

    receipts = _decision_receipts(ws)
    assert len(receipts) == 2, (
        "a new stop token must re-surface the still-pending claim")
    assert [r["stop_token"] for r in receipts] == [TOKEN_A, TOKEN_B]
    assert receipts[-1]["pending_settlements"] == [
        {"claim": CLAIM, "path": f"runs/settlement-input-{CLAIM}.json"}]
    turns = [r for r in _klog_rows(ws) if r.get("action") == "decision_turn"]
    assert len(turns) == 2


def test_same_stop_token_twice_does_not_duplicate(tmp_path) -> None:
    """A re-entrant call for the SAME stop (same token) must not
    double-emit."""
    ws = _ws(tmp_path)
    _seed_pending_step(ws)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9",
                     stop_token=TOKEN_A)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9",
                     stop_token=TOKEN_A)

    receipts = _decision_receipts(ws)
    assert len(receipts) == 1
    assert receipts[-1]["stop_token"] == TOKEN_A


def test_second_stop_with_a_fresh_token_resurfaces_the_pending_claim(
        tmp_path) -> None:
    """The run9 shape: two stops inside the SAME parent session (the
    payload's session_id/agent_id are unchanged) are distinct stop
    invocations, so the second one must hand the settler drain out again
    while the settlement is still pending."""
    ws = _ws(tmp_path)
    _seed_pending_step(ws)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9")
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9")

    receipts = _decision_receipts(ws)
    assert len(receipts) == 2, (
        "a fresh stop invocation must re-surface a still-pending "
        "settlement")
    tokens = [r["stop_token"] for r in receipts]
    assert all(tokens) and tokens[0] != tokens[1]
    assert receipts[-1]["pending_settlements"] == [
        {"claim": CLAIM, "path": f"runs/settlement-input-{CLAIM}.json"}]
    turns = [r for r in _klog_rows(ws) if r.get("action") == "decision_turn"]
    assert len(turns) == 2


def test_stop_after_the_settlement_drained_emits_no_decision(
        tmp_path) -> None:
    ws = _ws(tmp_path)
    _seed_pending_step(ws)
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9",
                     stop_token=TOKEN_A)
    # the settler ruled and the drain consumed the parked input
    (ws / "runs" / f"settlement-input-{CLAIM}.json").unlink()
    rc._kernel_faces(ws, session_id="sess-w", agent_id="w9",
                     stop_token=TOKEN_B)

    assert len(_decision_receipts(ws)) == 1


# --------------------------------------------- 2. the R1 refusal affordance

def test_fact_r1_refusal_names_the_redteam_dispatch(tmp_path) -> None:
    import write_gate
    ws = _ws(tmp_path)
    (ws / "facts").mkdir()
    fact = ws / "facts" / "F001.md"
    fact.write_text("---\nid: F001\nstatus: PROVEN\nclaim_id: C-9\n---\n\n"
                    "body\n", encoding="utf-8")

    violations = write_gate._check_fact(ws, fact)
    details = " ".join(v["detail"] for v in violations if v["rule"] == "R1")
    assert "dispatch kunglao-redteam (Agent) with the raw evidence path" \
        in details
    assert "runs/verify-redteam-<target>.md" in details
    assert "CONFIRMED + verifier-identity" in details


# --------------------------------------------- 3. the UNDELIVERED affordance

def _stalled(ws: Path) -> Path:
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "runs").mkdir(exist_ok=True)
    (ws / "evidence").mkdir(exist_ok=True)
    (ws / "task_spec.yaml").write_text(
        "primary_questions:\n  - id: pq1\n    question: recover the keygen\n",
        encoding="utf-8")
    write_claims_register(ws, [
        {"id": "C-004", "status": "OPEN", "answers_question": "pq1"},
    ])
    (ws / "task-oracle.yaml").write_text(
        "task_text: recover the keygen\n", encoding="utf-8")
    write_hook_state(ws, active_hooks=["completion_gate"],
                     expires_at=OPEN_EXPIRED, tier="none", phase="IDLE",
                     user_override={})
    return ws


def _load_completion_gate():
    name = "completion_gate_settlement_cadence"
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            name, ROOT / "hooks" / "completion_gate.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return mod


def _run_shim(shim, payload: dict) -> tuple[int, str]:
    import contextlib
    import io
    out = io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps(payload))
    try:
        with contextlib.redirect_stdout(out):
            code = shim.process_event(payload)
    finally:
        sys.stdin = old
    return code, out.getvalue()


def test_undelivered_reason_names_the_parked_settlement_count(
        tmp_path) -> None:
    shim = _load_completion_gate()
    ws = _stalled(tmp_path / "ws")
    _parked(ws, "C-004")

    code, out = _run_shim(shim, {"cwd": str(ws)})
    assert code == shim.EXIT_UNDELIVERED
    reason = json.loads(out)["reason"]
    assert "C-004" in reason
    assert "1 parked settlement(s) awaiting the settler" in reason
    assert "event_loop.py" in reason and "decide" in reason
    assert "sole authority" in reason
    assert "dispatch " not in reason.lower()


def test_undelivered_reason_is_an_advisory_coordinate_otherwise(
        tmp_path) -> None:
    shim = _load_completion_gate()
    ws = _stalled(tmp_path / "ws")

    code, out = _run_shim(shim, {"cwd": str(ws)})
    assert code == shim.EXIT_UNDELIVERED
    reason = json.loads(out)["reason"]
    assert "0 parked settlement(s) awaiting the settler" in reason
    assert "coordinate only" in reason
    assert "decide" in reason
    assert "kunglao-redteam" not in reason
    assert "dispatch " not in reason.lower()
