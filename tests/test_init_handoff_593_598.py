# -*- coding: utf-8 -*-
"""tests/test_init_handoff_593_598.py — #593+#598: init→runtime 机械交接.

RED (adjudicated): init ended with prose-only guidance — the heartbeat prompt
and the activation commands were prose in a print, not machine-actionable
output. Adjudicated fix (b) 保留红线: loop_registered stays false until the
first real tick; hooks stay dormant until orchestrator Phase-0 — but init now
EMITS the exact /loop prompt body + the exact --verify and --set-active
commands (mechanical handoff, no prose-only dead end).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _load_bootstrap():
    """Load kunglao-init.py by path (CLI module; heavy top-level kept lazy)."""
    spec = importlib.util.spec_from_file_location(
        "kunglao_init_uut", ROOT / "scripts" / "kunglao-init.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_handoff_block_prints_loop_prompt_and_verify(tmp_path, capsys):
    """The handoff prints the mechanical next steps: hook arm + the
    event-loop wake registration (a LIVE listener process IS the
    liveness verdict)."""
    mod = _load_bootstrap()
    ws = tmp_path / "ws"; (ws / "runs").mkdir(parents=True)
    rc = mod.emit_activation_handoff(ws)
    assert rc == 0
    out = capsys.readouterr().out
    assert "hook_activation.py" in out, "the hook arm command present"
    assert "event_loop.py" in out, "the event-loop registration command present"
    assert "register" in out, "the registration action present"



def test_handoff_references_real_prompt_builder(tmp_path, monkeypatch):
    """The handoff names the event-loop face (the wake registration
    command points at the real script, never a re-embedded copy)."""
    mod = _load_bootstrap()
    ws = tmp_path / "ws"; (ws / "runs").mkdir(parents=True)
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        mod.emit_activation_handoff(ws)
    assert "event_loop.py" in buf.getvalue()



def test_handoff_preserves_red_lines(tmp_path, capsys):
    """(b) 裁决: init must NOT flip loop_registered nor write .hook_state.json."""
    mod = _load_bootstrap()
    ws = tmp_path / "ws"; (ws / "runs").mkdir(parents=True)
    mod.emit_activation_handoff(ws)
    capsys.readouterr()
    hb_path = ws / "runs" / ".heartbeat.json"
    hb = json.loads(hb_path.read_text(encoding="utf-8")) if hb_path.exists() else {}
    assert hb.get("loop_registered") is not True, "red line: init never fakes registration"
    assert not (ws / ".hook_state.json").exists(), "red line: init never self-activates"
