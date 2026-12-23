#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_dispatch_gate_remedy_1078.py — Issue 1078.

The hypothesis-supply refusal prints a recovery command. A remedy the
operator cannot run turns a guided refusal into a dead end, so the
emitted argv must parse under the target CLI's OWN argparse surface.

This file runs the real gate (production PreToolUse path) on a
hypothesis-less claim, extracts the backticked `--ensure-stub` command
from the emitted guidance, and replays its argv through
scripts/hypothesis_bridge.py's parser. The assertion is on the parsed
namespace (workspace + claim id), never on the literal string.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import yaml

from _factories import write_hook_state

REPO_ROOT = Path(__file__).resolve().parents[1]
BRIDGE_NAME = "hypothesis_bridge.py"


# ---------- fixtures ----------

def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True,
                                   sort_keys=False), encoding="utf-8")


def _mk_ws(root: Path) -> Path:
    ws = root / "malware-analysis-workspace"
    ws.mkdir(parents=True)
    _write_yaml(ws / "claim-register.yaml", {"claims": [{
        "id": "C-1", "status": "OPEN",
        "statement": "recover the header mac",
        "answers_question": "q1"}]})
    _write_yaml(ws / "claim_deps.yaml",
                {"depends_on": {}, "competitor_groups": {}})
    _write_yaml(ws / "task_spec.yaml", {"primary_questions": ["q1"]})
    (ws / "hypotheses").mkdir(exist_ok=True)
    write_hook_state(ws, active_hooks=["dispatch_gate"])
    (ws / "runs").mkdir(exist_ok=True)
    return ws


def _run_gate(root: Path, prompt: str) -> subprocess.CompletedProcess:
    payload = json.dumps({
        "cwd": str(root),
        "tool_input": {"prompt": prompt, "subagent_type": "kunglao-worker"},
    })
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "hooks" / "dispatch_gate.py")],
        input=payload, capture_output=True, text=True, timeout=90,
        cwd=str(REPO_ROOT), errors="replace",
        env={"PYTHONIOENCODING": "utf-8", **os.environ},
    )


# ---------- remedy extraction + parser replay ----------

def _emitted_remedy(stdout: str) -> str:
    """The single backticked --ensure-stub command in the gate's output."""
    contexts: list[str] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        ctx = (row.get("hookSpecificOutput") or {}).get("additionalContext")
        if ctx:
            contexts.append(ctx)
    cmds = re.findall(r"`([^`\n]*--ensure-stub[^`\n]*)`", "\n".join(contexts))
    assert len(cmds) == 1, (
        f"expected exactly one --ensure-stub remedy in the gate output, "
        f"got {cmds!r}")
    return cmds[0]


def _bridge_argv(command: str) -> list[str]:
    """Replay only the arguments, dropping the interpreter/script prefix."""
    tokens = shlex.split(command)
    for i, tok in enumerate(tokens):
        if Path(tok).name == BRIDGE_NAME:
            return tokens[i + 1:]
    raise AssertionError(f"remedy does not invoke {BRIDGE_NAME}: {command!r}")


def test_ensure_stub_remedy_parses_to_workspace_and_claim(
        tmp_path, monkeypatch) -> None:
    root = tmp_path
    ws = _mk_ws(root)
    prompt = json.dumps({"kunglao_dispatch": {
        "version": 1, "claim": "C-1", "tier": 1,
        "tools": ["Read", "Write"], "agent": "kunglao-worker"}})

    proc = _run_gate(root, prompt + "\nprobe the header mac path")

    assert proc.returncode == 2, (
        f"a hypothesis-less claim must be refused: rc={proc.returncode} "
        f"stderr={proc.stderr[-400:]}")
    command = _emitted_remedy(proc.stdout)

    import hypothesis_bridge as hb

    parsed: list = []

    def _capture(a, _ws):
        parsed.append(a)
        return 0

    monkeypatch.setattr(hb, "_cmd_ensure_stub", _capture)

    rc = hb.main(_bridge_argv(command))

    assert rc == 0
    assert len(parsed) == 1, f"remedy did not dispatch: {command!r}"
    assert parsed[0].workspace == ws, (
        f"remedy {command!r} parses workspace={parsed[0].workspace!r} "
        f"(want {ws!r}) — the positional workspace must precede the flag")
    assert parsed[0].ensure_stub == "C-1", (
        f"remedy {command!r} parses ensure_stub={parsed[0].ensure_stub!r} "
        f"(want 'C-1') — --ensure-stub takes exactly one value")
