# -*- coding: utf-8 -*-
"""tests/test_terminal_delivery_1199.py — the production terminal delivery face.

``verdict_scorer.score_workspace`` had zero production callers, the only
completion interlock slept with the hooks, and the loop had no delivery
exit semantics. This module pins the three acceptance scenarios:

  * converging: the decide face's terminal judgment runs the production
    delivery — ``evidence/verdict.json`` (schema v11, source
    ``verdict-scorer``), the completion judge sees it, and the task rollout
    row carries ``oracle_verdict``;
  * stalled: a queue that cannot settle ends in a PARTIAL verdict (per-PQ
    answered/unresolved entries) plus a loud terminal record — never the
    silent "stalled N" exit;
  * completion interlock: a Stop with undelivered work blocks loudly even
    when the hook activation has expired (owner semantics preserved: expiry
    stays loud, no auto-renew), and an explicit pause still passes.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "hooks"
for _p in (ROOT / "scripts", ROOT / "hooks", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _factories import write_claims_register, write_hook_state  # noqa: E402

OPEN_EXPIRED = "2026-01-01T00:00:00Z"
PQ1 = "recover the keygen transform"
PQ2 = "recover the runnable generator"


def _task_spec() -> dict:
    return {"primary_questions": [
        {"id": "pq1", "question": PQ1},
        {"id": "pq2", "question": PQ2},
    ]}


def _write_mission(ws: Path, claims: list[dict], *, facts: bool = False,
                   oracle_status: str | None = None) -> Path:
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "runs").mkdir(exist_ok=True)
    (ws / "evidence").mkdir(exist_ok=True)
    (ws / "task_spec.yaml").write_text(
        yaml.safe_dump(_task_spec(), allow_unicode=True), encoding="utf-8")
    write_claims_register(ws, claims)
    (ws / "task-oracle.yaml").write_text(yaml.safe_dump({
        "task_text": f"{PQ1} and {PQ2}",
        "workspace_path": str(ws),
        "open_items": [],
    }, sort_keys=False), encoding="utf-8")
    if facts:
        (ws / "facts").mkdir(exist_ok=True)
        (ws / "facts" / "_INDEX.md").write_text(
            "F1 | PROVEN | C-1 | keygen transform\n"
            "F2 | PROVEN | C-2 | runnable generator\n", encoding="utf-8")
        for fid in ("F1", "F2"):
            (ws / "facts" / f"{fid}.md").write_text(
                f"---\nid: {fid}\nstatus: PROVEN\n"
                "confidence_band: PROVEN-FULL\n---\n\nbody\n",
                encoding="utf-8")
    if oracle_status is not None:
        (ws / "runs" / "oracle-status.json").write_text(json.dumps({
            "schema": "oracle-status/1",
            "cases": {"case-keygen": {"status": oracle_status}},
            "counts": {"green": int(oracle_status == "pass"),
                       "red": int(oracle_status == "fail"), "pending": 0},
        }), encoding="utf-8")
    return ws


def _converging(ws: Path) -> Path:
    return _write_mission(ws, [
        {"id": "C-1", "status": "PROVEN", "answers_question": "pq1"},
        {"id": "C-2", "status": "PROVEN", "answers_question": "pq2"},
    ], facts=True, oracle_status="pass")


def _stalled(ws: Path) -> Path:
    return _write_mission(ws, [
        {"id": "C-004", "status": "OPEN", "answers_question": "pq1"},
        {"id": "C-005", "status": "OPEN", "answers_question": "pq2"},
    ])


def _load_shim():
    name = "completion_gate_terminal_delivery_1199"
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            name, HOOKS / "completion_gate.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return mod


def _run_hook(module_main, payload: dict) -> tuple[int, str, str]:
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps(payload))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = module_main()
    finally:
        sys.stdin = old
    return rc, out.getvalue(), err.getvalue()


def _klog_text(ws: Path) -> str:
    logs = ws / "runs" / "logs"
    return "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in sorted(logs.glob("kunglao-*.jsonl"))) \
        if logs.is_dir() else ""


# --------------------------------------------------------- the delivery face


def test_converging_terminal_delivery_writes_verdict_judge_and_signal(
        tmp_path: Path) -> None:
    """A converging mission's terminal phase delivers the full verdict.

    A11 mapping: the production caller writes evidence/verdict.json, the
    judge runs on the delivered workspace (rc 0), and the task rollout row
    carries oracle_verdict=pass.
    """
    from rlvr import ledger as rl, reward, terminal_delivery

    ws = _converging(tmp_path / "ws")
    out = terminal_delivery.deliver(ws, trigger="decide:terminal")

    verdict = json.loads(
        (ws / "evidence" / "verdict.json").read_text(encoding="utf-8"))
    analysis = verdict["analysis_verdict"]
    assert verdict["_meta"]["source"] == "verdict-scorer"
    assert verdict["_meta"]["schema_version"] == "v11"
    assert analysis["complete"] is True
    assert analysis["unresolved"] == []
    assert verdict["delivery"]["partial"] is False
    assert out["status"] == "delivered"
    assert out["judge"]["rc"] == 0

    terminal = json.loads(
        (ws / "runs" / "terminal-delivery.json").read_text(encoding="utf-8"))
    assert terminal["schema"] == "terminal-delivery/1"
    assert terminal["status"] == "delivered"
    assert terminal["judge"]["rc"] == 0
    assert terminal["verdict"]["written"] is True

    # the production path settled the task rows (the A11 signal face).
    row = rl.fold(ws, "task/C-1") or {}
    signal = next((s for s in row.get("signals") or []
                   if s.get("type") == "oracle_verdict"), None)
    assert signal is not None and signal.get("value") == "pass"
    assert reward._oracle_verdict(ws) == "pass"


def test_decide_face_terminal_judgment_is_the_production_caller(
        tmp_path: Path) -> None:
    """The decide face's terminal branch runs the delivery (A11 seam)."""
    import decide_face

    ws = _converging(tmp_path / "ws")
    rc = decide_face.decide_once(ws, seed=7)

    assert rc == decide_face.DECIDE_RC_TERMINAL == 20
    assert (ws / "evidence" / "verdict.json").is_file()
    assert (ws / "runs" / "terminal-delivery.json").is_file()


def test_stalled_queue_delivers_a_partial_verdict_loudly(
        tmp_path: Path) -> None:
    """A12 mapping: the stalled queue ends in a partial verdict + loud record.

    Per-PQ entries keep the answered/unresolved split; the terminal record
    and the unified log both name the partial state — never silence.
    """
    from rlvr import terminal_delivery

    ws = _stalled(tmp_path / "ws")
    face = terminal_delivery.undelivered(ws)
    assert face["owed"] is True
    assert set(face["claims"]) == {"C-004", "C-005"}

    out = terminal_delivery.deliver(ws, trigger="stop:undelivered")
    assert out["status"] == "partial"
    assert out["partial"] is True

    verdict = json.loads(
        (ws / "evidence" / "verdict.json").read_text(encoding="utf-8"))
    entries = {e["id"]: e for e in
               verdict["analysis_verdict"]["primary_questions"]}
    assert entries["pq1"]["answered"] is False
    assert entries["pq1"]["gap"]
    assert verdict["analysis_verdict"]["unresolved"] == ["pq1", "pq2"]
    assert verdict["delivery"]["partial"] is True
    assert "partial" in json.dumps(verdict).lower()

    terminal = json.loads(
        (ws / "runs" / "terminal-delivery.json").read_text(encoding="utf-8"))
    assert terminal["status"] == "partial"
    assert terminal["verdict"]["written"] is True

    text = _klog_text(ws).lower()
    assert "partial" in text
    assert "c-004" in text and "c-005" in text


def test_stalled_decide_does_not_pretend_the_mission_is_terminal(
        tmp_path: Path) -> None:
    """The delivery is terminal-conditioned: an open queue is not delivered.

    Only the Stop interlock produces the partial delivery for a stalled
    queue; a decide turn with dispatchable claims keeps deciding.
    """
    import decide_face

    ws = _stalled(tmp_path / "ws")
    rc = decide_face.decide_once(ws, seed=7)
    assert rc != decide_face.DECIDE_RC_TERMINAL
    assert not (ws / "evidence" / "verdict.json").exists()


# ------------------------------------------------- loop-exit delivery


def _all_terminal() -> list[dict]:
    return [
        {"id": "C-1", "status": "PROVEN", "answers_question": "pq1"},
        {"id": "C-2", "status": "PROVEN", "answers_question": "pq2"},
    ]


def _terminal_record(ws: Path) -> dict:
    return json.loads(
        (ws / "runs" / "terminal-delivery.json").read_text(encoding="utf-8"))


def test_decide_turn_refs_empty_exit_delivers(tmp_path: Path) -> None:
    """The decide turn's refs-empty exit runs the terminal delivery.

    An all-terminal mission exiting refs-empty owns a FULL delivery:
    verdict.json plus the terminal record; the exit reason is unchanged.
    """
    import event_loop

    ws = _converging(tmp_path / "ws")
    state = event_loop.LoopState(ws)
    reason = event_loop._decision_step(
        ws, state, event_loop.ThompsonPolicy(seed=1), {})

    assert reason == "refs-empty"
    assert (ws / "evidence" / "verdict.json").is_file()
    assert _terminal_record(ws)["status"] == "delivered"


def test_refs_empty_after_the_chain_step_delivers(tmp_path, monkeypatch):
    """The post-decide_chain refs-empty return delivers too.

    The chain step is the turn that can close the last claim; the exit
    must not skip the delivery the terminal branch performs.
    """
    import event_loop

    ws = _write_mission(tmp_path / "ws", [
        {"id": "C-1", "status": "PROVEN", "answers_question": "pq1"},
        {"id": "C-2", "status": "OPEN", "answers_question": "pq2"},
    ], facts=True)

    def closing_chain(ws_, state_, executors_):
        write_claims_register(ws_, _all_terminal())
        return True

    monkeypatch.setattr(event_loop, "decide_chain", closing_chain)
    state = event_loop.LoopState(ws)
    reason = event_loop._decision_step(
        ws, state, event_loop.ThompsonPolicy(seed=1), {})

    assert reason == "refs-empty"
    assert (ws / "evidence" / "verdict.json").is_file()
    assert _terminal_record(ws)["status"] == "delivered"


def test_refs_empty_after_the_policy_step_delivers(tmp_path, monkeypatch):
    """The post-action refs-empty return delivers as well."""
    import event_loop

    ws = _write_mission(tmp_path / "ws", [
        {"id": "C-1", "status": "PROVEN", "answers_question": "pq1"},
        {"id": "C-2", "status": "OPEN", "answers_question": "pq2"},
    ], facts=True)

    class _ClosingPolicy:
        def sample(self, snapshot):
            return "close-claim"

    def close_claim(ws_, action, state_):
        write_claims_register(ws_, _all_terminal())

    monkeypatch.setattr(event_loop, "decide_chain", lambda *a, **k: False)
    state = event_loop.LoopState(ws)
    reason = event_loop._decision_step(
        ws, state, _ClosingPolicy(), {"close-claim": close_claim})

    assert reason == "refs-empty"
    assert (ws / "evidence" / "verdict.json").is_file()
    assert _terminal_record(ws)["status"] == "delivered"


def test_listener_preloop_exit_delivers(tmp_path: Path) -> None:
    """The listener's empty-set early return delivers the terminal state."""
    import asyncio

    import event_loop

    ws = _converging(tmp_path / "ws")
    event_loop.register_listener(ws, session="orch")
    event_loop.consume(ws)
    reason = asyncio.run(event_loop.run_loop(ws, session="orch"))

    assert reason == "refs-empty"
    assert (ws / "evidence" / "verdict.json").is_file()
    assert _terminal_record(ws)["status"] == "delivered"


def test_listener_poll_beat_exit_delivers(tmp_path, monkeypatch):
    """The poll-beat refs-empty break delivers as well.

    The pre-loop check sees a wake source, the source drains, and the
    next 1s poll beat finds no refs and nothing left to wake the loop.
    """
    import asyncio

    import event_loop

    ws = _converging(tmp_path / "ws")
    event_loop.register_listener(ws, session="orch")
    event_loop.consume(ws)
    calls = {"n": 0}

    def one_pending_source(ws_):
        calls["n"] += 1
        return calls["n"] == 1  # only the pre-loop check sees a source

    monkeypatch.setattr(event_loop, "_pending_sources", one_pending_source)
    reason = asyncio.run(event_loop.run_loop(ws, session="orch"))

    assert calls["n"] >= 2
    assert reason == "refs-empty"
    assert (ws / "evidence" / "verdict.json").is_file()
    assert _terminal_record(ws)["status"] == "delivered"


def test_refs_empty_exit_with_open_claims_does_not_deliver(
        tmp_path, monkeypatch):
    """A refs-empty exit whose register still shows non-terminal claims
    is left unchanged — the Stop interlock owns partial deliveries."""
    import event_loop

    ws = _stalled(tmp_path / "ws")
    state = event_loop.LoopState(ws)
    monkeypatch.setattr(state, "refs_empty", lambda: True)

    reason = event_loop._decision_step(
        ws, state, event_loop.ThompsonPolicy(seed=1), {})

    assert reason == "refs-empty"
    assert not (ws / "evidence" / "verdict.json").exists()
    assert not (ws / "runs" / "terminal-delivery.json").exists()


def test_terminal_delivery_is_idempotent_at_loop_exits(tmp_path: Path) -> None:
    """An already-delivered mission is not re-delivered by a later exit."""
    import event_loop

    ws = _converging(tmp_path / "ws")
    event_loop._decision_step(ws, event_loop.LoopState(ws),
                              event_loop.ThompsonPolicy(seed=1), {})
    verdict_before = (ws / "evidence" / "verdict.json").read_bytes()
    terminal_before = (ws / "runs" / "terminal-delivery.json").read_bytes()

    event_loop._decision_step(ws, event_loop.LoopState(ws),
                              event_loop.ThompsonPolicy(seed=1), {})

    assert (ws / "evidence" / "verdict.json").read_bytes() == verdict_before
    assert (ws / "runs" / "terminal-delivery.json").read_bytes() \
        == terminal_before


# ------------------------------------------------- the completion interlock


def _hook_ws(ws: Path, *, expires_at: str, paused: bool = False) -> Path:
    write_hook_state(
        ws, active_hooks=["completion_gate"],
        paused_hooks=["completion_gate"] if paused else [],
        expires_at=expires_at, tier="none", phase="IDLE",
        user_override={})
    return ws


def test_stop_with_undelivered_work_and_expired_hooks_blocks_loudly(
        tmp_path: Path) -> None:
    """The TTL-independent interlock: expiry cannot silently end delivery.

    The activation-expiry semantics are preserved: the activation bytes are
    untouched (no auto-renew) and the expiry warning stays
    hook_activation's own face.
    """
    shim = _load_shim()
    ws = _hook_ws(_stalled(tmp_path / "ws"), expires_at=OPEN_EXPIRED)
    before = (ws / ".hook_state.json").read_bytes()

    rc, out, err = _run_hook(
        lambda: shim.process_event({"cwd": str(ws)}),
        {"cwd": str(ws), "hook_event_name": "Stop"})

    assert rc == shim.EXIT_UNDELIVERED != 0
    block = json.loads(out)
    assert block["decision"] == "block"
    assert "UNDELIVERED" in block["reason"]
    assert "partial" in block["reason"].lower()
    assert (ws / "evidence" / "verdict.json").is_file()
    assert (ws / "runs" / "terminal-delivery.json").is_file()
    assert "WARNING" in err  # the expiry trace stays alive
    assert (ws / ".hook_state.json").read_bytes() == before  # no auto-renew

    text = _klog_text(ws).lower()
    assert "partial" in text and "c-004" in text


def test_stop_with_undelivered_work_blocks_even_when_hooks_are_active(
        tmp_path: Path) -> None:
    """An active interlock must not pass a Stop with queued work either."""
    shim = _load_shim()
    ws = _hook_ws(_stalled(tmp_path / "ws"), expires_at="2099-12-31T23:59:59Z")

    rc, out, _ = _run_hook(
        lambda: shim.process_event({"cwd": str(ws)}),
        {"cwd": str(ws), "hook_event_name": "Stop"})

    assert rc == shim.EXIT_UNDELIVERED
    assert json.loads(out)["decision"] == "block"
    assert (ws / "evidence" / "verdict.json").is_file()


def test_expired_hooks_pass_a_fully_delivered_mission(tmp_path: Path) -> None:
    """Expiry alone is not a block: a delivered mission keeps passing."""
    from rlvr import terminal_delivery

    shim = _load_shim()
    ws = _hook_ws(_converging(tmp_path / "ws"), expires_at=OPEN_EXPIRED)
    terminal_delivery.deliver(ws, trigger="decide:terminal")

    rc, out, _ = _run_hook(
        lambda: shim.process_event({"cwd": str(ws)}),
        {"cwd": str(ws), "hook_event_name": "Stop"})
    assert rc == 0
    assert out == ""


def test_explicit_pause_still_passes_the_interlock(tmp_path: Path) -> None:
    """A human pause (not expiry) is an explicit opt-out, not a TTL hole."""
    shim = _load_shim()
    ws = _hook_ws(_stalled(tmp_path / "ws"),
                  expires_at="2099-12-31T23:59:59Z", paused=True)

    rc, out, _ = _run_hook(
        lambda: shim.process_event({"cwd": str(ws)}),
        {"cwd": str(ws), "hook_event_name": "Stop"})
    assert rc == 0
    assert out == ""


def test_explicit_pause_outranks_an_expired_window(tmp_path: Path) -> None:
    """An operator pause beats the automatic expiry: paused + expired
    passes and delivers nothing. The expiry warning keeps its one-shot
    face."""
    shim = _load_shim()
    ws = _hook_ws(_stalled(tmp_path / "ws"),
                  expires_at=OPEN_EXPIRED, paused=True)

    rc, out, err = _run_hook(
        lambda: shim.process_event({"cwd": str(ws)}),
        {"cwd": str(ws), "hook_event_name": "Stop"})

    assert rc == 0
    assert out == ""
    assert "WARNING" in err  # expiry stays loud, it just does not block
    assert not (ws / "evidence" / "verdict.json").exists()
    assert not (ws / "runs" / "terminal-delivery.json").exists()


def test_new_exit_code_joins_the_registry() -> None:
    """The shim's loud refusal code is a registered semantic, not a magic 8."""
    from hook_exit_codes import ExitCode, HOOK_EXIT_SEMANTICS

    assert int(ExitCode.UNDELIVERED) == 8
    rule = HOOK_EXIT_SEMANTICS["completion_gate"][ExitCode.UNDELIVERED]
    assert "undelivered" in rule.lower()


def test_unwired_workspace_keeps_the_default_inactive_silence(
        tmp_path: Path) -> None:
    """No hook state = not our session; the TTL-independent block does not
    invent a kunglao workspace out of a bare claim register."""
    shim = _load_shim()
    ws = _stalled(tmp_path / "ws")

    rc, out, _ = _run_hook(
        lambda: shim.process_event({"cwd": str(ws)}),
        {"cwd": str(ws), "hook_event_name": "Stop"})
    assert rc == 0
    assert out == ""
