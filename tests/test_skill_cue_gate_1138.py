# -*- coding: utf-8 -*-
"""Tests for hooks/skill_cue_gate.py — the PreToolUse gate on the Skill
tool (#1138 tasks 4.1-4.3, design D3).

Simulated PreToolUse payloads (the s11 probe's exact shape: tool_name
"Skill", tool_input.skill = the invoked skill name, cwd = the workspace
root). Verdicts:

  (a) a cue that passes -> allowed (exit 0, silent)
  (b) a cue that fails -> denied (exit 2) with the skill name and the
      cue in stderr
  (c) an unevaluable cue -> denied (missing/invalid cue is not a pass)
  (d) missing tool_input.skill -> denied (fail-closed)
  (e) a skill outside <ws>/.claude/skills/ -> allowed (out of scope:
      built-in, plugin `plugin:skill` and staged-candidate names)

Plus the D3 ambiguity faces: a declared conflicts_with target that is
active and applicable, and two active skills declaring one scope.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from skill_cue_gate import evaluate  # pytest.ini pythonpath = . hooks scripts ...

REPO = Path(__file__).resolve().parents[1]
SKILL_GATE = REPO / "hooks" / "skill_cue_gate.py"
SKILL = "probe-skill"


# ------------------------------------------------------------------ helpers
def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / ".claude" / "skills").mkdir(parents=True)
    return ws


def _skill_md(name: str = SKILL, cue_check: str | None = "true",
              timeout: float | str = 5,
              extra: list[str] | None = None) -> str:
    lines = ["---", f"name: {name}", "description: probe skill"]
    if cue_check is not None:
        lines += ["cue:", f"  check: {json.dumps(cue_check)}",
                  f"  timeout: {timeout}"]
    if extra:
        lines += extra
    lines += ["---", "", "# probe skill", ""]
    return "\n".join(lines)


def _place(ws: Path, name: str = SKILL, **kw) -> Path:
    d = ws / ".claude" / "skills" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(_skill_md(name, **kw), encoding="utf-8")
    return d


def _payload(ws: Path, skill: str = SKILL, **over) -> dict:
    p = {"hook_event_name": "PreToolUse", "tool_name": "Skill",
         "cwd": str(ws), "tool_input": {"skill": skill}}
    p.update(over)
    return p


# ------------------------------------------------------------ (a) allow
def test_passing_cue_allows(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="true")
    rc, err, ctx = evaluate(_payload(ws))
    assert rc == 0, (rc, err, ctx)
    assert err == ""
    assert ctx is None


def test_cue_runs_in_the_workspace_cwd(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="test -f probe-marker")
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 2, "marker absent: the cue must fail"
    (ws / "probe-marker").write_text("x", encoding="utf-8")
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 0, (rc, err)


# ------------------------------------------------------------- (b) deny
def test_failing_cue_denies_with_skill_and_cue(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="exit 7")
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 2, (rc, err)
    assert SKILL in err, err
    assert "exit 7" in err, "the deny reason must name the failed cue"
    assert str(ws) in err, "the deny reason must name the workspace"
    assert "cue-failed:7" in err, err


# ------------------------------------------------ (c) unevaluable cue
@pytest.mark.parametrize("skill_md,reason", [
    (_skill_md(cue_check=None), "cue-missing"),
    ("no frontmatter at all\n", "no-frontmatter"),
    (_skill_md(timeout="soon"), "cue-timeout-invalid"),
])
def test_unevaluable_cue_is_denied(tmp_path, skill_md, reason):
    ws = _ws(tmp_path)
    d = ws / ".claude" / "skills" / SKILL
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(skill_md, encoding="utf-8")
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 2, (rc, err)
    assert reason in err, err
    assert SKILL in err and str(ws) in err, err


# ------------------------------------------- (d) missing skill identity
@pytest.mark.parametrize("payload", [
    {},
    {"tool_name": "Skill", "cwd": "/tmp"},
    {"tool_name": "Skill", "cwd": "/tmp", "tool_input": {}},
    {"tool_name": "Skill", "cwd": "/tmp", "tool_input": {"skill": ""}},
    {"tool_name": "Skill", "cwd": "/tmp", "tool_input": {"skill": 3}},
    {"tool_name": "Skill", "tool_input": {"skill": "probe-skill"}},
])
def test_missing_skill_or_workspace_denies_closed(payload):
    rc, err, _ = evaluate(payload)
    assert rc == 2, (rc, err)
    assert err, "a fail-closed denial must say why"


# ------------------------------------------------ (e) out of scope
@pytest.mark.parametrize("skill", ["not-in-this-workspace",
                                   "kunglao-agent:init",
                                   "another-plugin:skill"])
def test_skill_outside_the_workspace_skills_dir_allows(tmp_path, skill):
    ws = _ws(tmp_path)
    rc, err, _ = evaluate(_payload(ws, skill=skill))
    assert rc == 0, (rc, err)
    assert err == ""


def test_non_skill_tool_passes_through(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="false")
    rc, err, _ = evaluate(_payload(ws, tool_name="Bash"))
    assert rc == 0 and err == ""


def test_unreadable_stdin_denies_closed():
    run = subprocess.run(
        [sys.executable, str(SKILL_GATE)], input="not json",
        capture_output=True, text=True)
    assert run.returncode == 2, (run.returncode, run.stdout, run.stderr)
    assert "DENY" in run.stderr, run.stderr


def test_subprocess_gate_denies_and_allows_through_real_stdin(tmp_path):
    """The s11 probe shape end to end: exit 2 + stderr denies, exit 0 allows."""
    ws = _ws(tmp_path)
    _place(ws, cue_check="exit 3")
    run = subprocess.run(
        [sys.executable, str(SKILL_GATE)],
        input=json.dumps(_payload(ws)), capture_output=True, text=True)
    assert run.returncode == 2, (run.returncode, run.stdout, run.stderr)
    assert SKILL in run.stderr and "exit 3" in run.stderr, run.stderr
    _place(ws, cue_check="true")
    run = subprocess.run(
        [sys.executable, str(SKILL_GATE)],
        input=json.dumps(_payload(ws)), capture_output=True, text=True)
    assert run.returncode == 0, (run.returncode, run.stdout, run.stderr)
    assert run.stderr == ""


# ------------------------------------------------- (f) D3 conflict faces
def test_conflicting_applicable_skill_denies(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="true", extra=["conflicts_with: [rival]"])
    _place(ws, "rival", cue_check="true")
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 2, (rc, err)
    assert SKILL in err and "rival" in err and str(ws) in err, err


def test_conflicting_but_inapplicable_skill_allows(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="true", extra=["conflicts_with: [rival]"])
    _place(ws, "rival", cue_check="false")
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 0, (rc, err)


def test_ambiguous_scope_denies(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="true", extra=["scope: lane-x"])
    _place(ws, "rival", cue_check="true", extra=["scope: lane-x"])
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 2, (rc, err)
    assert SKILL in err and "rival" in err and "lane-x" in err, err


def test_same_scope_with_failing_rival_allows(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="true", extra=["scope: lane-x"])
    _place(ws, "rival", cue_check="false", extra=["scope: lane-x"])
    rc, err, _ = evaluate(_payload(ws))
    assert rc == 0, (rc, err)


# ------------------------------------- (g) the product package root
def _deployed_package(ws: Path, name: str = "kunglao-agent") -> Path:
    """The deployed product skill package, built from the REAL repo
    files the manifest ships (deploy_manifest._skill_entries maps the
    root SKILL.md + skills/** to <ws>/.claude/skills/kunglao-agent/**)."""
    root = ws / ".claude" / "skills" / name
    (root / "skills").mkdir(parents=True)
    (root / "SKILL.md").write_text(
        (REPO / "SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")
    shutil.copy(REPO / "skills" / "subcommands.yaml",
                root / "skills" / "subcommands.yaml")
    return root


def test_the_deployed_product_package_root_is_exempt(tmp_path):
    """The package root (deploy_manifest.SKILL_PACKAGE_DEST) is product
    placed by deployment, not a learned skill: its router SKILL.md
    carries no cue, and the gate's mis-recall purpose does not apply.
    The bare invocation is ALLOWED (owner ruling 2026-12-09, option 2)."""
    ws = _ws(tmp_path)
    _deployed_package(ws)
    rc, err, _ = evaluate(_payload(ws, skill="kunglao-agent"))
    assert rc == 0, (rc, err)
    assert err == ""


def test_a_same_named_dir_without_the_package_stays_gated(tmp_path):
    """The exemption is structure-keyed, never name-only: a dir named
    kunglao-agent that does not carry the package subtree stays under
    the fail-closed rule (no cue -> deny)."""
    ws = _ws(tmp_path)
    _place(ws, "kunglao-agent", cue_check=None)
    rc, err, _ = evaluate(_payload(ws, skill="kunglao-agent"))
    assert rc == 2, (rc, err)
    assert "cue-missing" in err, err


def test_gate_package_root_constant_pins_the_deploy_manifest():
    """The hook's package-root constant must equal the manifest's
    SKILL_PACKAGE_DEST basename (scripts/deploy_manifest.py:52) — drift
    is caught here, never in a wired workspace."""
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import deploy_manifest  # noqa: PLC0415
    finally:
        sys.path.remove(str(REPO / "scripts"))
    from rlvr import skill_exemption  # noqa: PLC0415
    assert skill_exemption.PRODUCT_PACKAGE_ROOT_NAME == Path(
        deploy_manifest.SKILL_PACKAGE_DEST).name


# ------------------------------------------------------------ registration
def test_skill_gate_is_registered_on_the_skill_matcher():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import wire_up_settings
    finally:
        sys.path.remove(str(REPO / "scripts"))
    assert ("PreToolUse", "Skill", "skill_cue_gate.py") in (
        wire_up_settings.WIRE_UP_HOOK_WIRING)
    assert "skill_cue_gate.py" in wire_up_settings.WIRE_UP_HOOK_FILES
