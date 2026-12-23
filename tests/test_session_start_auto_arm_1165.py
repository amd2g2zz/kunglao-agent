# -*- coding: utf-8 -*-
"""tests/test_session_start_auto_arm_1165.py — SessionStart auto-arms the
event-loop listener.

Live starvation: claims exist and convergence has work, yet a fresh
session starts with no live listener, so dispatch REJECTs until a human
hand-runs a resident `listen`. The SessionStart hook now spawns a
detached `event_loop.py <ws> listen --session <claude-session-id>` when
the resolved workspace is an analysis workspace (claim register present)
and no live listener is registered; the spawned process self-registers
its pid — process liveness is the credential, no cron.

The matrix tests monkeypatch the spawn seam (no real process). The
real-spawn smoke is opt-in via KUNGLAO_REAL_SPAWN_SMOKE=1.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import event_loop
import session_start as ss
from _factories import write_claims_register, write_hook_state

SESSION = "sess-1165"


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


def _self_register(ws: Path, session: str) -> None:
    """The real child's first act: register its own (live) pid."""
    event_loop.register_listener(ws, session=session)


@pytest.fixture
def spawn(monkeypatch):
    """The spawn seam recorder; state['effect'] simulates the child."""
    calls: list[dict] = []
    state: dict = {"effect": None}

    def fake_spawn(ws: Path, session: str):
        calls.append({"ws": ws, "session": session})
        if state["effect"] is not None:
            state["effect"](ws, session)
        return SimpleNamespace(pid=4242)

    monkeypatch.setattr(ss, "_spawn_listener", fake_spawn)
    monkeypatch.setattr(ss, "LISTENER_ARM_WAIT_S", 0.0)
    return calls, state


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact"])
def test_analysis_session_spawns_one_listener(spawn, tmp_path, capsys, source):
    spawn_calls, state = spawn
    state["effect"] = _self_register
    ws = _ws(tmp_path)

    rc = ss.main_with_payload(_payload(ws, source=source))

    capsys.readouterr()
    assert rc == 0
    assert len(spawn_calls) == 1, spawn_calls
    assert spawn_calls[0]["ws"] == ws
    assert spawn_calls[0]["session"] == SESSION
    assert event_loop.listening(ws) is True


def test_non_analysis_workspace_never_spawns(spawn, tmp_path, capsys):
    spawn_calls, _state = spawn
    ws = tmp_path / "ws"
    ws.mkdir()
    # resolves as a kunglao workspace via .hook_state.json, but there is
    # no claim register -> not an analysis workspace
    write_hook_state(ws, active_hooks=["completion_gate"])

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0
    assert spawn_calls == []


def test_unresolved_payload_never_spawns(spawn, tmp_path, capsys):
    spawn_calls, _state = spawn

    rc = ss.main_with_payload({"cwd": str(tmp_path), "session_id": SESSION})

    capsys.readouterr()
    assert rc == 0
    assert spawn_calls == []


def test_live_listener_is_never_duplicated(spawn, tmp_path, capsys):
    spawn_calls, _state = spawn
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="existing")
    assert event_loop.armed(ws) is True

    rc = ss.main_with_payload(_payload(ws))
    rc_again = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0 and rc_again == 0
    assert spawn_calls == [], "a live listener is the skip condition"
    rows = json.loads(
        (ws / "runs" / ".event-loop.json").read_text(encoding="utf-8")
    )["listeners"]
    assert [r["session"] for r in rows] == ["existing"]


def test_spawn_is_detached_and_logged(monkeypatch, tmp_path, capsys):
    ws = _ws(tmp_path)
    seen: dict = {}

    class FakePopen:
        def __init__(self, argv, **kwargs):
            seen["argv"] = argv
            seen["kwargs"] = kwargs
            self.pid = 4242

    monkeypatch.setattr(ss.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(ss, "_await_listener",
                        lambda ws, timeout_s=None: True)

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0
    argv = seen["argv"]
    assert argv[0] == sys.executable
    assert argv[1] == str(ss._SKILL_ROOT / "scripts" / "event_loop.py")
    assert argv[2] == str(ws)
    assert argv[3:5] == ["listen", "--session"]
    assert argv[5] == SESSION
    kwargs = seen["kwargs"]
    assert kwargs["stdin"] == ss.subprocess.DEVNULL
    assert kwargs["stderr"] == ss.subprocess.STDOUT
    assert kwargs["cwd"] == str(ws)
    assert kwargs["close_fds"] is True
    if os.name == "nt":
        assert kwargs["creationflags"] == \
            ss.subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert kwargs["start_new_session"] is True
    assert (ws / "runs" / "event-loop-listener.log").is_file()


def test_spawn_failure_is_fail_open(monkeypatch, tmp_path, capsys):
    import kunglao_log

    ws = _ws(tmp_path)
    warned: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kunglao_log, "warn",
        lambda op, reason="", **_kw: warned.append((op, reason)))

    def boom(_ws: Path, _session: str):
        raise OSError("spawn denied")

    monkeypatch.setattr(ss, "_spawn_listener", boom)
    monkeypatch.setattr(ss, "LISTENER_ARM_WAIT_S", 0.0)

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0, "SessionStart must never break on a spawn failure"
    assert [op for op, _ in warned] == ["session_start_listener_spawn"]
    assert "spawn denied" in warned[0][1]
    assert event_loop.listening(ws) is False
    assert (ws / ".hook_state.json").is_file(), \
        "the rest of the hook still ran after the spawn failure"


def test_spawn_turns_the_starvation_state_into_an_admitting_gate(
        spawn, tmp_path, capsys):
    """The starvation acceptance: before the hook the workspace is UNARMED
    and the dispatch gate's heartbeat leg REJECTs; after the spawn's
    self-registration both admit."""
    spawn_calls, state = spawn
    state["effect"] = _self_register
    ws = _ws(tmp_path)
    import worker_budget_sinks

    gate = ws / "analysis_state.txt"
    ok_before, _why = worker_budget_sinks.check_heartbeat_alive(gate)
    assert ok_before is False and event_loop.listening(ws) is False

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0
    ok_after, why = worker_budget_sinks.check_heartbeat_alive(gate)
    assert ok_after is True, why
    assert event_loop.armed(ws) is True
    assert len(spawn_calls) == 1


def test_clean_refs_empty_exit_is_not_a_warning(monkeypatch, tmp_path, capsys):
    """A runner that settles cleanly without registering means there was
    nothing to arm (refs-empty) — not a degrade."""
    import kunglao_log

    ws = _ws(tmp_path)
    warned: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kunglao_log, "warn",
        lambda op, reason="", **_kw: warned.append((op, reason)))

    def settled(_ws: Path, _session: str):
        return SimpleNamespace(pid=4242, poll=lambda: 0)

    monkeypatch.setattr(ss, "_spawn_listener", settled)
    monkeypatch.setattr(ss, "_await_listener",
                        lambda ws, timeout_s=None: False)

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0
    assert warned == []


def test_listener_absent_at_deadline_warns(monkeypatch, tmp_path, capsys):
    import kunglao_log

    ws = _ws(tmp_path)
    warned: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kunglao_log, "warn",
        lambda op, reason="", **_kw: warned.append((op, reason)))

    def stuck(_ws: Path, _session: str):
        return SimpleNamespace(pid=4242, poll=lambda: 17)

    monkeypatch.setattr(ss, "_spawn_listener", stuck)
    monkeypatch.setattr(ss, "_await_listener",
                        lambda ws, timeout_s=None: False)

    rc = ss.main_with_payload(_payload(ws))

    capsys.readouterr()
    assert rc == 0
    assert [op for op, _ in warned] == ["session_start_listener_unregistered"]
    assert "exit=17" in warned[0][1]


@pytest.mark.skipif(
    os.environ.get("KUNGLAO_REAL_SPAWN_SMOKE") != "1",
    reason="guarded real-spawn smoke (opt-in: KUNGLAO_REAL_SPAWN_SMOKE=1)")
def test_real_spawn_self_registers(tmp_path, capsys):
    ws = _ws(tmp_path)
    proc = ss._spawn_listener(ws, "real-spawn-smoke")
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not event_loop.listening(ws):
            time.sleep(0.1)
        capsys.readouterr()
        assert event_loop.listening(ws), "the spawned listener self-registers"
        assert event_loop.armed(ws) is True
    finally:
        if os.name == "nt":
            proc.terminate()
        else:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001 — cleanup-only
            proc.kill()
