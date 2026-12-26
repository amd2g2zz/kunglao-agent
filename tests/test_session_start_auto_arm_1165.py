# -*- coding: utf-8 -*-
"""tests/test_session_start_auto_arm_1165.py — SessionStart resident-loop
advisory (no detached spawn).

The resident event loop is ONE process mounted on the Claude Code shell
background (run_in_background); the listener row is an internal component
of that loop. A SessionStart hook cannot host the loop, and a detached
setsid listener is not a supported form — so the hook now prints the
coordinate only when an analysis workspace carries no live listener and
never spawns a process of its own (fail-open: the advisory never breaks
SessionStart).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import event_loop
import session_start as ss
from _factories import write_claims_register, write_hook_state

SESSION = "sess-resident"


def _ws(tmp_path: Path, *, claims: bool = True) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    if claims:
        write_claims_register(ws, [{"id": "C-1", "status": "OPEN"}])
    return ws


def _payload(ws: Path, *, source: str = "startup",
             session: str = SESSION) -> dict:
    return {"cwd": str(ws), "session_id": session,
            "hook_event_name": "SessionStart", "source": source}


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact"])
def test_analysis_session_prints_the_resident_loop_coordinate(
        tmp_path, capsys, source):
    ws = _ws(tmp_path)

    rc = ss.main_with_payload(_payload(ws, source=source))

    out = capsys.readouterr().out
    assert rc == 0
    assert "event loop not listening" in out
    assert "listen" in out and "run_in_background" in out
    assert SESSION in out
    assert event_loop.listening(ws) is False
    assert not (ws / "runs" / ".event-loop.json").exists()


def test_hook_never_spawns_a_detached_listener(tmp_path, capsys):
    """No subprocess, no listener log, no registry row: the hook has no
    mount in the resident loop's lifecycle."""
    ws = _ws(tmp_path)
    assert not hasattr(ss, "_spawn_listener")
    assert not hasattr(ss, "_auto_arm_listener")

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0
    assert not (ws / "runs" / "event-loop-listener.log").exists()
    registry = ws / "runs" / ".event-loop.json"
    doc = (json.loads(registry.read_text(encoding="utf-8"))
           if registry.is_file() else {"listeners": []})
    assert doc["listeners"] == []


def test_non_analysis_workspace_prints_no_advisory(tmp_path, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    # resolves as a kunglao workspace via .hook_state.json, but there is
    # no claim register -> not an analysis workspace
    write_hook_state(ws, active_hooks=["completion_gate"])

    rc = ss.main_with_payload(_payload(ws))

    out = capsys.readouterr().out
    assert rc == 0
    assert "event loop not listening" not in out


def test_unresolved_payload_prints_no_advisory(tmp_path, capsys):
    rc = ss.main_with_payload({"cwd": str(tmp_path), "session_id": SESSION})

    out = capsys.readouterr().out
    assert rc == 0
    assert "event loop not listening" not in out


def test_live_listener_needs_no_advisory(tmp_path, capsys):
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="existing")
    assert event_loop.armed(ws) is True

    rc = ss.main_with_payload(_payload(ws))

    out = capsys.readouterr().out
    assert rc == 0
    assert "event loop not listening" not in out
    rows = json.loads(
        (ws / "runs" / ".event-loop.json").read_text(encoding="utf-8")
    )["listeners"]
    assert [r["session"] for r in rows] == ["existing"]


def test_advisory_probe_failure_is_fail_open(tmp_path, monkeypatch, capsys):
    import kunglao_log

    ws = _ws(tmp_path)
    warned: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kunglao_log, "warn",
        lambda op, reason="", **_kw: warned.append((op, reason)))
    monkeypatch.setattr(
        event_loop, "listening",
        lambda _ws: (_ for _ in ()).throw(RuntimeError("probe broke")))

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0, "SessionStart must never break on an advisory failure"
    assert [op for op, _ in warned] == ["session_start_listener_advisory"]
    assert "probe broke" in warned[0][1]


# ------------------------------------------------- fine-grained contract pins

def test_session_start_direct_notice_without_workspace(tmp_path, capsys):
    ws = tmp_path / "nows"
    ws.mkdir()
    assert ss.session_start(ws) == 0
    out = capsys.readouterr().out
    assert "kunglao hooks are NOT active in this session" in out
    assert str(ws) in out
    assert "/kunglao-agent:init" in out


def test_session_start_direct_arms_and_renews(tmp_path, capsys,
                                             monkeypatch):
    ws = tmp_path / "ws"
    (ws / ".kunglao").mkdir(parents=True)
    monkeypatch.setattr(ss, "always_arm",
                        lambda _p: {"active_hooks": ["completion_gate"]})
    calls = []
    monkeypatch.setattr(ss, "renew", lambda p: calls.append(p))
    assert ss.session_start(ws) == 0
    out = capsys.readouterr().out
    assert "[session_start] always_arm: active=['completion_gate']" in out
    assert "[session_start] renewed TTL" in out
    assert calls == [ws / ".kunglao"]


def test_session_start_direct_error_is_fail_open(tmp_path, monkeypatch,
                                                capsys):
    import kunglao_log
    ws = tmp_path / "ws"
    (ws / ".kunglao").mkdir(parents=True)
    warned = []
    monkeypatch.setattr(kunglao_log, "warn",
                        lambda op, reason="", **_k: warned.append((op, reason)))
    monkeypatch.setattr(ss, "always_arm",
                        lambda _p: (_ for _ in ()).throw(OSError("arm broke")))
    assert ss.session_start(ws) == 0
    assert warned == [("session_start_error", "OSError: arm broke")]


def test_resolve_and_analysis_workspace_predicates(tmp_path):
    ws = _ws(tmp_path)
    assert ss._resolve_ws({"cwd": str(ws)}) == ws.resolve()
    assert ss._resolve_ws({"cwd": str(tmp_path / "nowhere")}) is None
    assert ss._is_analysis_workspace(ws) is True
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ss._is_analysis_workspace(empty) is False


def test_listener_session_labels():
    assert ss._listener_session({"session_id": "sid-1"}) == "sid-1"
    assert ss._listener_session({"session_id": "   "}) == "default"
    assert ss._listener_session({}) == "default"


def test_resident_loop_advisory_edges(tmp_path, capsys):
    ws = _ws(tmp_path)
    ss._resident_loop_advisory(ws, {"session_id": "ss-9"})
    out = capsys.readouterr().out
    assert out == (
        "[session_start] event loop not listening — mount the ONE "
        "resident loop on the Claude Code shell background "
        f"(run_in_background): event_loop.py {ws} listen --session "
        "ss-9\n")
    event_loop.register_listener(ws, session="live-9")
    ss._resident_loop_advisory(ws, {"session_id": "ss-9"})
    assert capsys.readouterr().out == ""
    empty = tmp_path / "empty"
    empty.mkdir()
    ss._resident_loop_advisory(empty, {"session_id": "x"})
    assert capsys.readouterr().out == ""


def test_main_stdin_shape_dispatch(monkeypatch):
    import io
    assert ss.main(io.StringIO("")) == 0
    assert ss.main(io.StringIO("{not json")) == 0
    assert ss.main(io.StringIO("[]")) == 0
    calls = []
    monkeypatch.setattr(ss, "main_with_payload",
                        lambda payload: calls.append(payload) or 7)
    assert ss.main(io.StringIO('{"cwd": "/tmp/x"}')) == 7
    assert calls == [{"cwd": "/tmp/x"}]

    class _Broken:
        def read(self):
            raise OSError("stdin broke")
    assert ss.main(_Broken()) == 0


def test_main_with_payload_body_error_is_loud(tmp_path, monkeypatch,
                                              capsys):
    monkeypatch.setattr(ss, "_resolve_ws",
                        lambda _p: (_ for _ in ()).throw(
                            RuntimeError("boom")))
    assert ss.main_with_payload({"cwd": str(tmp_path)}) == 0
    assert "[session_start] ERROR: boom" in capsys.readouterr().err


def test_main_with_payload_compact_note_strategy_and_record_failures(
        tmp_path, monkeypatch, capsys):
    import compact_continuity
    import kunglao_log
    import strategy_sections
    ws = _ws(tmp_path)
    warned = []
    monkeypatch.setattr(kunglao_log, "warn",
                        lambda op, reason="", **_k: warned.append((op, reason)))
    monkeypatch.setattr(ss, "always_arm", lambda _p: {"active_hooks": []})
    monkeypatch.setattr(ss, "renew", lambda _p: None)
    monkeypatch.setattr(strategy_sections, "render",
                        lambda _ws: "STRATEGY TEXT")
    monkeypatch.setattr(compact_continuity, "consume_stashed_note",
                        lambda _ws: "COMPACT NOTE")
    assert ss.main_with_payload(_payload(ws, source="compact")) == 0
    out = capsys.readouterr().out
    assert "[session_start] always_arm: active=[]" in out
    assert "last round strategy" in out and "STRATEGY TEXT" in out
    assert "COMPACT NOTE" in out

    def bad(*_a, **_k):
        raise ValueError("face broke")
    monkeypatch.setattr(strategy_sections, "render", bad)
    monkeypatch.setattr(compact_continuity, "consume_stashed_note", bad)
    monkeypatch.setattr(kunglao_log, "emit", bad)
    assert ss.main_with_payload(_payload(ws, source="compact")) == 0
    capsys.readouterr()
    ops = [op for op, _ in warned]
    assert "session_start_strategy_seam" in ops
    assert "session_start_compact_note" in ops
    assert "session_start_record" in ops
