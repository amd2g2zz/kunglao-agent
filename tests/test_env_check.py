# -*- coding: utf-8 -*-
"""Tests for scripts/env_check.py — environment-init mechanical gate (#233).

Three scenarios (mirroring the incident-driven acceptance criteria):
  1. AGENT_TEAMS flag set (process scope) -> check ① FAIL, overall FAIL, exit 1
     (the 2026-08-12 polluted-session shape)
  2. VM unreachable (socket refused/timed out) -> vm check FAIL, exit 1
     (dynamic analysis blocked; static may proceed — recoverable FAIL)
  3. all five checks PASS -> exit 0 + runs/.env-check.json snapshot says PASS

The check functions take explicit paths / module state so tests can monkeypatch
deterministically: flag via os.environ, VM via socket.create_connection,
Ghidra via GHIDRA_DEFAULT, hooks via BOTH project-level targets
(<ws>/.claude/settings.json — the wire_up_settings --wire-up target, #258/#269;
<ws-parent>/.claude/settings.json — the external_kicker D2 read/write target,
#410. The user-global file is NOT a deployment target), venv probe via the
uv dispatch (`uv run --project <skill_root>`, issue 207) with shutil.which /
subprocess.run pinned — never the real machine's uv.

#410 (2026-08-17): the hooks check is TRI-STATE — PASS (all registry hooks in
either target), WARN (no target wired — per-workspace optional, static analysis
proceeds), FAIL (partial deployment — some registry hooks dropped, the
#258/#372 silent-drop class).
"""
import json
import subprocess
from pathlib import Path

import pytest

import decompiler_supply  # pytest.ini pythonpath = . hooks scripts tools
import platform_paths  # pytest.ini pythonpath = . hooks scripts tools
import wire_up_settings  # pytest.ini pythonpath = . hooks scripts tools

from env_check import (  # pytest.ini pythonpath = . hooks scripts tools
    FLAG_NAME,
    run,
)


def _kunglao_ws(tmp_path: Path) -> Path:
    """Minimal workspace: runs/ + FULLY initialized state (#304: [initialized]
    marker in claim-register.yaml + project_type in analysis_state.txt) so the
    snapshot write succeeds and init_complete passes. #536: carries the
    template version stamp (a fully-initialized workspace has one).
    #757: pins a vmr channel record so checklist shaping never hits the
    runtime derivation probe path (tests control sockets explicitly)."""
    import template_version
    stamp = template_version.stamp_line(template_version.read_skill_version())
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "runs" / ".init-report.json").write_text(
        json.dumps({"channel": {"selected": "vmr"}}), encoding="utf-8")
    (ws / "facts").mkdir()
    (ws / "facts" / "_INDEX.md").write_text(stamp + "\n# _INDEX\n", encoding="utf-8")
    (ws / "CLAUDE.md").write_text(stamp + "\n# workspace\n", encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        stamp + "\n"
        "# [initialized] state_hash=abc seeds=3\n"
        "claims:\n- id: C-001\n  status: OPEN\n", encoding="utf-8")
    (ws / "analysis_state.txt").write_text(
        "agent_teams_flag=0\nproject_type=windows\n", encoding="utf-8")
    from init_state import write_init_marker
    write_init_marker(ws, state_hash="abc", project_type="windows",
                      seed_count=3)
    return ws


def _write_settings(target_root: Path) -> Path:
    """Deploy a settings.json carrying all wire-up hooks under target_root —
    makes check ④ PASS. target_root=ws -> PROJECT level (the #258/#269
    deployment target); target_root=isolated_home -> user-global (used by the
    negative regression test); target_root=parent (ws.parent) -> the
    workspace-parent target the external_kicker reads/writes (#410). #372:
    derives from the registry (all files, recall_inject under Pre/Agent,
    completion_gate under Stop). #532: write_guard rides the
    Edit|Write|MultiEdit matcher — a Pre/Agent-only fixture can never satisfy
    the full-registry scan."""
    settings = target_root / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    pre_agent = ["worker_budget.py", "dispatch_gate.py", "env_check_gate.py",
                 "recall_inject.py"]
    pre = [{"matcher": "Agent", "hooks": [
        {"type": "command", "command": f"python hooks/{h}"}]}
        for h in pre_agent]
    post = [{"matcher": "Agent", "hooks": [
        {"type": "command", "command": f"python hooks/{h}"}]}
        for h in ("worker_budget.py", "worker_pulse.py", "state_anchor.py")]
    post.append({"matcher": "Bash", "hooks": [
        {"type": "command", "command": "python hooks/violation_capture.py"},
        {"type": "command", "command": "python hooks/bash_fact_guard.py"}]})
    # #683: the substrate pair rides its own PostToolUse matcher rows
    # (matchers mirror WIRE_UP_HOOK_WIRING; the #675 guard below counts
    # FILES, but the fixture stays honest to the real wiring).
    post.append({"matcher": "Edit|Write|MultiEdit|Agent", "hooks": [
        {"type": "command", "command": "python hooks/cost_input_capture.py"}]})
    post.append({"matcher": "Bash|Read|Glob|Grep|Edit|Write|MultiEdit|mcp__",
                 "hooks": [
                     {"type": "command",
                      "command": "python hooks/step_record_capture.py"}]})
    pre.append({"matcher": "Bash", "hooks": [
        {"type": "command", "command": "python hooks/heartbeat_touch.py"},
        {"type": "command", "command": "python hooks/orchestrator_tool_guard.py"},
        {"type": "command", "command": "python hooks/evidence_pin_guard.py"}]})
    pre.append({"matcher": "Edit|Write|MultiEdit", "hooks": [
        {"type": "command", "command": "python hooks/write_guard.py"},
        {"type": "command", "command": "python hooks/evidence_pin_guard.py"}]})
    # the RT read barrier rides one PreToolUse matcher row
    # (read/search/bash faces + the Agent re-delegation face).
    pre.append({"matcher": "Read|Glob|Grep|Bash|Agent", "hooks": [
        {"type": "command", "command": "python hooks/rt_read_barrier.py"}]})
    # #1138: the Skill cue gate rides the Skill matcher row.
    pre.append({"matcher": "Skill", "hooks": [
        {"type": "command", "command": "python hooks/skill_cue_gate.py"}]})
    stop = [{"hooks": [
        {"type": "command", "command": "python hooks/completion_gate.py"},
        {"type": "command",
         "command": "python hooks/workguard_gate.py"}]}]
    # issue 434 (event-wakeup topology): the matcher-less event buckets.
    plain_events = {
        "SubagentStop": "python hooks/round_closure.py",
        "SessionStart": "python hooks/session_start.py",
        "PreCompact": "python hooks/compact_continuity.py",
        "UserPromptSubmit": "python hooks/user_signal_capture.py",
    }
    doc = {"PreToolUse": pre, "PostToolUse": post, "Stop": stop}
    for event, command in plain_events.items():
        doc[event] = [{"hooks": [
            {"type": "command", "command": command}]}]
    # rt_read_barrier's second registration — the UserPromptSubmit
    # arming face (bare-name dedupe: a second entry under the same event).
    doc["UserPromptSubmit"].append({"hooks": [
        {"type": "command", "command": "python hooks/rt_read_barrier.py"}]})
    settings.write_text(json.dumps({"hooks": doc}),
                        encoding="utf-8")
    # #675: the per-matcher grouping above mirrors register_hooks — the
    # grouping lives only in its imperative _ensure sequence, so this
    # guard (not derivation) is the loud-fail: registry growth without a
    # fixture update fails HERE at construction with the symmetric
    # difference, never as a downstream env-check mystery (#608 class).
    covered = {
        h["command"][len("python hooks/"):]
        for group in (pre, post, stop)
        for entry in group
        for h in entry["hooks"]
    } | {
        command[len("python hooks/"):]
        for command in plain_events.values()
    }
    registry = set(wire_up_settings.WIRE_UP_HOOK_FILES)
    if covered != registry:
        raise AssertionError(
            "_write_settings drifted from wire_up_settings.WIRE_UP_HOOK_FILES"
            f" (symmetric difference: {sorted(covered ^ registry)}) —"
            " update the per-matcher groups to cover the registry (#675)")
    return settings


def _write_partial_settings(target_root: Path) -> Path:
    """Deploy a settings.json carrying SOME registry hooks (all except
    completion_gate.py under Stop) — the #372 blind-spot shape. A partial
    deployment must FAIL the #410 tri-state check (a dropped hook is a
    silent-drop class defect, not 'unwired')."""
    settings = target_root / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    pre_agent = ["worker_budget.py", "dispatch_gate.py", "env_check_gate.py",
                 "recall_inject.py"]
    pre = [{"matcher": "Agent", "hooks": [
        {"type": "command", "command": f"python hooks/{h}"}]}
        for h in pre_agent]
    pre.append({"matcher": "Bash", "hooks": [
        {"type": "command", "command": "python hooks/heartbeat_touch.py"}]})
    post = [{"matcher": "Agent", "hooks": [
        {"type": "command", "command": f"python hooks/{h}"}]}
        for h in ("worker_budget.py", "worker_pulse.py", "state_anchor.py")]
    settings.write_text(json.dumps({"hooks": {"PreToolUse": pre,
                                              "PostToolUse": post}}),
                        encoding="utf-8")
    return settings


def _stub_non_hook_checks(monkeypatch):
    """Isolate the hooks check: every non-hook check is forced to PASS so the
    #410 tri-state tests observe ONLY the hooks decision (VM/Ghidra/venv would
    otherwise FAIL on a bare tmp workspace and mask the hooks status)."""
    import env_check
    monkeypatch.setattr(env_check, "check_vm", lambda: ("PASS", "stubbed VM"))
    monkeypatch.setattr(env_check, "check_ghidra", lambda: ("PASS", "stubbed Ghidra"))
    monkeypatch.setattr(env_check, "check_venv_sample",
                        lambda ws, sha: ("PASS", "stubbed venv"))
    return env_check


@pytest.fixture(autouse=True)
def _isolated_claude_json(tmp_path, monkeypatch):
    """The env-supply fix reads the user-scope ~/.claude.json MCP surface
    again: isolate HOME so the real machine registry never leaks into the
    suite, and keep the legacy KUNGLAO_CLAUDE_JSON override as a POISON
    path the probe must never read (the sanctioned workspace .mcp.json
    seed is written by _kunglao_ws, the initialized-workspace
    constructor)."""
    home = tmp_path / "isolated-home"
    home.mkdir(exist_ok=True)
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {}}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Windows Path.home()
    poison = tmp_path / "poison.claude.json"
    poison.write_text(json.dumps({"mcpServers": {"ghidra": {"command": "b"}}}),
                      encoding="utf-8")
    monkeypatch.setenv("KUNGLAO_CLAUDE_JSON", str(poison))


def test_flag_set_fails_exit_1(monkeypatch, tmp_path):
    """Scenario 1: the 2026-08-12 polluted-session shape — flag set -> FAIL + exit 1."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.setenv(FLAG_NAME, "1")
    rc = run(ws)
    assert rc == 1
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["overall"] == "FAIL"
    assert snap["checks"]["agent_teams_flag"]["status"] == "FAIL"
    assert FLAG_NAME in snap["checks"]["agent_teams_flag"]["detail"]


def test_vm_unreachable_fails(monkeypatch, tmp_path):
    """Scenario 2: VM sockets refused/timed out -> the vm_reachability ROW
    FAILs. Per the #757 T3 grading that row is DEGRADED (static analysis may
    proceed), so the overall stays PASS / exit 0 — the FAIL lives in the row.
    Blocking rows are pinned (the issue 207 uv probe included) so the
    assertion reads the VM decision, never this machine's environment."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)

    def _boom(*args, **kwargs):
        raise OSError("mock: connection timed out")

    import env_check
    # #228: no default VM host — set one so this test exercises the socket path
    monkeypatch.setattr(env_check, "VM_HOST", "127.0.0.1")
    monkeypatch.setattr(env_check.socket, "create_connection", _boom)
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    _uv_ok(monkeypatch, env_check, tmp_path / "skill-root")

    rc = run(ws)
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    vm = snap["checks"]["vm_reachability"]
    assert vm["status"] == "FAIL"
    assert vm["blocking"] is False and vm["detail"].startswith("T3-restricted:")
    assert "VM 127.0.0.1 unreachable" in vm["detail"]
    assert rc == 0, "a degraded vm FAIL must not exit nonzero (#757)"


def test_all_pass_exit_0(monkeypatch, tmp_path):
    """Scenario 3: flag unset + VM up + Ghidra present + hooks deployed at the
    PROJECT level + venv deps importable -> overall PASS, exit 0, snapshot
    written."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)

    import env_check
    # VM: pretend both ports accept connections (socket() is a context manager;
    # __enter__ does not connect — pure local, no network). #228: no default
    # VM host — set one so the check reaches the socket probe.
    monkeypatch.setattr(env_check, "VM_HOST", "127.0.0.1")
    monkeypatch.setattr(env_check.socket, "create_connection",
                        lambda *a, **k: env_check.socket.socket())
    # Ghidra: pretend analyzeHeadless exists at the module-resolved path
    fake_ghidra = tmp_path / platform_paths.analyze_headless_name()
    fake_ghidra.write_text("", encoding="utf-8")
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", fake_ghidra)
    # hooks: PROJECT-level <ws>/.claude/settings.json (#258/#269)
    _write_settings(ws)
    # #408: the mcp_registered row's deterministic WARN-unverified branch —
    # ghidra registered in the workspace .mcp.json (the sanctioned surface)
    # + the workspace approval flag merged into the project settings.
    (ws / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"ghidra": {"command": "b"}}}),
        encoding="utf-8")
    settings = ws / ".claude" / "settings.json"
    merged = json.loads(settings.read_text(encoding="utf-8"))
    merged["enableAllProjectMcpServers"] = True
    settings.write_text(json.dumps(merged), encoding="utf-8")
    # venv: the probe dispatches through uv (issue 207 —
    # `uv run --project <skill_root> python -c "import yaml"`); a fake uv on
    # PATH + a rc=0 run is the whole fixture. No venv binary path is read.
    monkeypatch.setattr(env_check, "SKILL_DIR", tmp_path / "skill-root")
    monkeypatch.setattr(env_check.shutil, "which",
                        lambda name: "/fake/bin/uv" if name == "uv" else None)
    monkeypatch.setattr(
        env_check.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "", ""),
    )

    rc = run(ws)
    assert rc == 0
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["overall"] == "PASS"
    # #757: the mcp_registered row is intentionally WARN-unverified here
    # (fixture registers ghidra; a registry read can never claim capability).
    assert snap["checks"]["mcp_registered"]["status"] == "WARN"
    others = {k: v for k, v in snap["checks"].items() if k != "mcp_registered"}
    assert all(c["status"] == "PASS" for c in others.values())


def test_snapshot_written_on_fail(monkeypatch, tmp_path):
    """The snapshot must exist even when checks FAIL (gates read it)."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.setenv(FLAG_NAME, "1")
    assert run(ws) == 1
    snap_path = ws / "runs" / ".env-check.json"
    assert snap_path.exists()
    assert "ts" in json.loads(snap_path.read_text(encoding="utf-8"))


def test_user_level_settings_alone_does_not_satisfy_hooks(monkeypatch, tmp_path, isolated_home):
    """#269 regression: the hooks check must read the PROJECT-level targets
    (<ws>/.claude/settings.json — #258 deployment target — AND the
    workspace-parent <ws-parent>/.claude/settings.json, #410) — NOT the
    user-global ~/.claude/settings.json. A user-global-only deployment (the
    pre-#258 shape, 0 hooks in any project target) must be reported WARN, not
    misreported as deployed."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    _write_settings(isolated_home)  # user-global only — must NOT satisfy check ④
    # #408 note: _kunglao_ws seeds the MCP approval flag in the project
    # settings; this hooks-target regression needs the project file ABSENT,
    # so drop it (the mcp row is degraded-class and unasserted here).
    (ws / ".claude" / "settings.json").unlink(missing_ok=True)
    assert not (ws / ".claude" / "settings.json").exists(), \
        "test setup: project-level settings must be absent"
    assert not (ws.parent / ".claude" / "settings.json").exists(), \
        "test setup: workspace-parent settings must be absent"

    _stub_non_hook_checks(monkeypatch)

    assert run(ws) == 0
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["checks"]["hooks_deployed"]["status"] == "WARN", \
        "user-global-only deployment must NOT be reported PASS (deployed) — #269"
    assert snap["checks"]["hooks_deployed"]["status"] != "PASS"


# ---------- #410: workspace-parent settings.json is a valid deployment target ----------

def test_hooks_pass_from_workspace_parent_settings(monkeypatch, tmp_path):
    """#410: hooks deployed ONLY in the workspace-parent <ws-parent>/.claude/
    settings.json (the external_kicker D2 read/write target) must PASS — the
    deployment target and the check location must agree."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    _write_settings(ws.parent)  # workspace-parent target (#410)
    assert not (ws / ".claude" / "settings.json").exists(), \
        "test setup: ws-level settings must be absent"

    _stub_non_hook_checks(monkeypatch)

    rc = run(ws)
    assert rc == 0
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    hooks = snap["checks"]["hooks_deployed"]
    assert hooks["status"] == "PASS", (
        f"parent-target deployment must be reported PASS (#410): {hooks['detail']}")


def test_hooks_pass_from_workspace_level_settings(monkeypatch, tmp_path):
    """#410: hooks deployed ONLY at <ws>/.claude/settings.json (the #258
    --wire-up target) must still PASS — the original target remains valid."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    _write_settings(ws)

    _stub_non_hook_checks(monkeypatch)

    rc = run(ws)
    assert rc == 0
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["checks"]["hooks_deployed"]["status"] == "PASS"


def test_hooks_fail_on_partial_deployment(monkeypatch, tmp_path):
    """#410: a PARTIAL deployment (some registry hooks, completion_gate.py
    dropped — the #372 blind-spot shape) must FAIL even though a target file
    exists. Missing-from-a-deployed-set is a silent-drop defect, not 'unwired':
    the tri-state WARN covers only NO-target-wired, not dropped hooks."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    _write_partial_settings(ws)

    _stub_non_hook_checks(monkeypatch)

    rc = run(ws)
    assert rc == 1, "partial deployment must fail the hooks check (#410)"
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    hooks = snap["checks"]["hooks_deployed"]
    assert hooks["status"] == "FAIL"
    assert "completion_gate.py" in hooks["detail"]
    assert "settings.json" in hooks["detail"]


def test_hooks_warn_when_no_settings_anywhere(monkeypatch, tmp_path):
    """#410: no hooks target at all (neither <ws>/.claude/settings.json nor
    <ws-parent>/.claude/settings.json) -> hooks_deployed WARN, NOT FAIL. Hooks
    are per-workspace optional — an unwired workspace must not block static
    analysis, and the guidance names --wire-up. overall stays PASS when every
    other check passes (exit 0)."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)

    _stub_non_hook_checks(monkeypatch)

    rc = run(ws)
    assert rc == 0, "unwired hooks must not block env_check (#410)"
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    hooks = snap["checks"]["hooks_deployed"]
    assert hooks["status"] == "WARN", f"unwired must be WARN, got {hooks['status']}"
    assert "--wire-up" in hooks["detail"]
    assert snap["overall"] == "PASS", (
        "WARN must not fail overall — hooks are optional (#410): "
        f"{snap['checks']}")


# ---------- #276: default-disabled flag semantics (truthy = FAIL, 0/false/off = PASS) ----------

def test_flag_zero_is_pass(tmp_path, monkeypatch):
    """#276: flag=0 -> agent_teams_flag PASS, detail shows 'disabled (0)'."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.setenv(FLAG_NAME, "0")

    import env_check
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    monkeypatch.setattr(env_check, "VM_HOST", "")

    rc = run(ws)
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["checks"]["agent_teams_flag"]["status"] == "PASS", snap
    assert "disabled (0)" in snap["checks"]["agent_teams_flag"]["detail"]
    assert rc in (0, 1), "flag check itself must not FAIL"


def test_flag_false_and_off_are_pass(tmp_path, monkeypatch):
    """#276: 'false'/'off' (non-truthy) -> PASS."""
    for i, value in enumerate(("false", "off")):
        ws = tmp_path / f"ws-nontruthy-{i}"
        (ws / "runs").mkdir(parents=True)
        monkeypatch.setenv(FLAG_NAME, value)
        import env_check
        monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
        monkeypatch.setattr(env_check, "VM_HOST", "")
        run(ws)
        snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
        assert snap["checks"]["agent_teams_flag"]["status"] == "PASS", \
            f"{value}: {snap['checks']['agent_teams_flag']}"


def test_flag_true_fails(tmp_path, monkeypatch):
    """#276: 'true' (truthy) -> agent_teams_flag FAIL, detail names the value."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.setenv(FLAG_NAME, "true")
    rc = run(ws)
    assert rc == 1
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["checks"]["agent_teams_flag"]["status"] == "FAIL"
    assert "true" in snap["checks"]["agent_teams_flag"]["detail"]


def test_flag_truthy_case_insensitive_fails(tmp_path, monkeypatch):
    """#276: 'TRUE'/'Yes'/'ON' (case-insensitive truthy) -> FAIL."""
    for i, value in enumerate(("TRUE", "Yes", "ON")):
        ws = tmp_path / f"ws-truthy-{i}"
        (ws / "runs").mkdir(parents=True)
        monkeypatch.setenv(FLAG_NAME, value)
        rc = run(ws)
        assert rc == 1
        snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
        assert snap["checks"]["agent_teams_flag"]["status"] == "FAIL", \
            f"{value}: {snap['checks']['agent_teams_flag']}"


def test_flag_empty_string_is_pass(tmp_path, monkeypatch):
    """#276: empty-string flag ('' ) -> PASS (default disabled)."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.setenv(FLAG_NAME, "")
    import env_check
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    monkeypatch.setattr(env_check, "VM_HOST", "")
    run(ws)
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert snap["checks"]["agent_teams_flag"]["status"] == "PASS", \
        snap["checks"]["agent_teams_flag"]


# ---------- #409: platform de-hardcoding (analyzeHeadless + venv by sys.platform) ----------

def test_ghidra_check_uses_platform_analyze_headless_name(monkeypatch, tmp_path):
    """#409: the Ghidra check resolves support/analyzeHeadless(.bat) by
    sys.platform — .bat on Windows, NO extension on POSIX. GHIDRA_HOME set to
    a real install whose support/ holds ONLY the platform-correct name ->
    the module-computed GHIDRA_DEFAULT points there and check_ghidra() PASSes
    (macOS/Linux no longer search for a .bat that never exists)."""
    import importlib
    import env_check
    ghidra_home = tmp_path / "ghidra"
    support = ghidra_home / "support"
    support.mkdir(parents=True)
    headless = support / platform_paths.analyze_headless_name()
    headless.write_text("", encoding="utf-8")
    saved_default = env_check.GHIDRA_DEFAULT
    monkeypatch.setenv("GHIDRA_HOME", str(ghidra_home))
    try:
        importlib.reload(env_check)  # recompute module-level GHIDRA_DEFAULT from env

        assert env_check.GHIDRA_DEFAULT == headless, \
            f"GHIDRA_DEFAULT must use the platform analyzeHeadless name: {env_check.GHIDRA_DEFAULT}"
        ok, detail = env_check.check_ghidra()
        assert ok is True, detail
        assert platform_paths.analyze_headless_name() in detail
    finally:
        # monkeypatch restores the env, not module globals: put the shared
        # module back or the tmp fixture leaks into later same-process checks.
        env_check.GHIDRA_DEFAULT = saved_default


def test_ghidra_home_probe_restores_module_default(monkeypatch, tmp_path):
    """The GHIDRA_HOME probe recomputes the module-level GHIDRA_DEFAULT by
    reloading env_check. monkeypatch restores the ENV at teardown but not
    module globals, so an unrestored reload leaves the probe's tmp fixture
    installed for every later same-process check — a registered-MCP supply
    check then resolves the fake analyzeHeadless instead of the registry.
    Replay the probe, then assert the module default survived it."""
    import env_check
    before = env_check.GHIDRA_DEFAULT

    with monkeypatch.context() as scoped:
        test_ghidra_check_uses_platform_analyze_headless_name(scoped, tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".mcp.json").write_text(json.dumps(
        {"mcpServers": {"ida-pro-mcp": {
            "type": "http", "url": "http://127.0.0.1:8745/mcp"}}}),
        encoding="utf-8")
    # the inner reload restored the env-supply IDA roots to their module
    # defaults — pin the ladder absent HERE: this assertion pins the MCP
    # supply face, and a real machine IDA bundle must not pre-empt it.
    monkeypatch.setattr(decompiler_supply, "_IDA_APP_DIRS", ())
    monkeypatch.setattr(decompiler_supply, "_IDA_DIR_ROOTS", ())
    monkeypatch.setattr(decompiler_supply, "_IDA_WINDOWS_ROOTS", ())
    monkeypatch.delenv("IDA_HOME", raising=False)
    status, msg = env_check.check_ghidra_typed(ws, "linux")

    assert env_check.GHIDRA_DEFAULT == before, (
        "GHIDRA_HOME probe leaked into env_check.GHIDRA_DEFAULT: "
        f"{env_check.GHIDRA_DEFAULT!r} != {before!r}")
    assert status == "PASS", (status, msg)
    assert "ida-pro-mcp" in msg, msg


def test_venv_probe_dispatches_through_uv_project(monkeypatch, tmp_path):
    """issue 207: the probe runs the REAL runtime invocation — `uv run
    --project <SKILL_DIR> python -c "import yaml"` — never a venv binary with
    a hand-written dep list. The workspace has NO .venv: uv owns the env."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    skill_root = tmp_path / "skill-root"
    monkeypatch.setattr(env_check, "SKILL_DIR", skill_root)
    seen: list[list[str]] = []
    monkeypatch.setattr(env_check.shutil, "which",
                        lambda name: "/fake/bin/uv" if name == "uv" else None)

    def _capture(argv, **kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(env_check.subprocess, "run", _capture)

    ok, detail = env_check.check_venv_sample(ws, None)
    assert ok is True, detail
    assert detail == "uv env OK (yaml)"
    assert seen == [["/fake/bin/uv", "run", "--locked", "--project",
                     str(skill_root), "python", "-c", "import yaml"]], seen


def test_venv_probe_uses_the_workspace_env_when_deployed(monkeypatch, tmp_path):
    """a deployed workspace is served by <ws>/.claude, not the skill
    root — and the generated env ships no lock, so --locked is omitted."""
    ws = _kunglao_ws(tmp_path)
    (ws / ".claude").mkdir(parents=True, exist_ok=True)
    (ws / ".claude" / "pyproject.toml").write_text(
        "[project]\nname = \"kunglao-workspace-env\"\nversion = \"0.0.0\"\n",
        encoding="utf-8")
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    monkeypatch.setattr(env_check.shutil, "which",
                        lambda name: "/fake/bin/uv" if name == "uv" else None)
    seen: list[list[str]] = []

    def _capture(argv, **kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(env_check.subprocess, "run", _capture)
    ok, detail = env_check.check_venv_sample(ws, None)
    assert ok is True, detail
    assert seen == [["/fake/bin/uv", "run", "--project",
                     str(ws / ".claude"), "python", "-c", "import yaml"]], seen


def test_venv_probe_pins_the_lock_so_a_probe_never_relocks(
        monkeypatch, tmp_path):
    """Finding 10 (issue 225): `uv run` WITHOUT --locked re-locks the
    project — it rewrites <skill_root>/uv.lock + .venv and PASSes drift
    that `uv sync --locked` rejects. The probe must run `uv run --locked`
    (the env still syncs from the lock; the lock is never mutated)."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    skill_root = tmp_path / "skill-root"
    monkeypatch.setattr(env_check, "SKILL_DIR", skill_root)
    seen: list[list[str]] = []
    monkeypatch.setattr(env_check.shutil, "which",
                        lambda name: "/fake/bin/uv" if name == "uv" else None)

    def _capture(argv, **kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(env_check.subprocess, "run", _capture)

    ok, detail = env_check.check_venv_sample(ws, None)
    assert ok is True, detail
    assert seen, "the probe must run"
    assert "--locked" in seen[0], seen
    assert seen[0][:3] == ["/fake/bin/uv", "run", "--locked"], seen


def test_venv_probe_uv_missing_fails_naming_uv_layer(monkeypatch, tmp_path):
    """issue 207 + the issue 213 state ladder: no uv on PATH is a UV-LAYER
    failure carrying the install command — not a generic 'venv broken', and
    no env probe runs at all."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    monkeypatch.setattr(env_check, "SKILL_DIR", tmp_path / "skill-root")
    monkeypatch.setattr(env_check.shutil, "which", lambda name: None)

    def _must_not_run(*args, **kwargs):
        raise AssertionError("no env probe may run without uv")

    monkeypatch.setattr(env_check.subprocess, "run", _must_not_run)

    ok, detail = env_check.check_venv_sample(ws, None)
    assert ok is False
    assert "uv layer missing" in detail
    assert "uv run --project" in detail
    assert "astral.sh/uv/install.sh" in detail


def test_venv_probe_broken_env_fails_with_sync_repair(monkeypatch, tmp_path):
    """issue 207: a non-zero `uv run` is an ENV-LAYER failure carrying the
    `uv sync --locked --project <skill_root>` repair and the stderr head."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    skill_root = tmp_path / "skill-root"
    monkeypatch.setattr(env_check, "SKILL_DIR", skill_root)
    monkeypatch.setattr(env_check.shutil, "which",
                        lambda name: "/fake/bin/uv" if name == "uv" else None)
    monkeypatch.setattr(
        env_check.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(
            a[0], 1, "", "ModuleNotFoundError: No module named 'yaml'"))

    ok, detail = env_check.check_venv_sample(ws, None)
    assert ok is False
    assert "env layer broken" in detail
    assert f"uv sync --locked --project {skill_root}" in detail
    assert "No module named 'yaml'" in detail


def _uv_ok(monkeypatch, env_check, skill_root):
    """Pin a present uv + a rc=0 `uv run` (the lock-faithful success path)."""
    monkeypatch.setattr(env_check, "SKILL_DIR", skill_root)
    monkeypatch.setattr(env_check.shutil, "which",
                        lambda name: "/fake/bin/uv" if name == "uv" else None)
    monkeypatch.setattr(
        env_check.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "", ""))


def test_venv_probe_lock_faithful_env_passes(monkeypatch, tmp_path):
    """issue 207 acceptance: a lock-faithful env (yaml present, cryptography
    absent from uv.lock) PASSes — the probe imports exactly what the lock
    ships, so a cryptography-only failure can no longer refuse Phase 0."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    _uv_ok(monkeypatch, env_check, tmp_path / "skill-root")

    ok, detail = env_check.check_venv_sample(ws, None)
    assert ok is True, detail
    assert detail == "uv env OK (yaml)"


def test_venv_probe_sample_sha_logic_unchanged(monkeypatch, tmp_path):
    """issue 207 keeps the sample-sha256 verdict logic byte-for-byte: match
    -> PASS suffix; mismatch -> FAIL; empty bins/ -> FAIL."""
    import hashlib
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    _uv_ok(monkeypatch, env_check, tmp_path / "skill-root")
    payload = b"MZ" + b"\x00" * 16
    (ws / "bins").mkdir()
    (ws / "bins" / "sample.exe").write_bytes(payload)
    good = hashlib.sha256(payload).hexdigest()

    ok, detail = env_check.check_venv_sample(ws, good)
    assert ok is True and detail == "uv env OK (yaml); sample sha256 OK", detail

    ok, detail = env_check.check_venv_sample(ws, "0" * 64)
    assert ok is False and "sha256 mismatch" in detail, detail

    (ws / "bins" / "sample.exe").unlink()
    ok, detail = env_check.check_venv_sample(ws, good)
    assert ok is False and "no sample under bins/" in detail, detail


# ---------- the env-supply fix: local-IDA probe + the Phase-0 choice ----------

def _no_local_ida(monkeypatch, tmp_path):
    """Pin "no local IDA anywhere": the ladder's roots are emptied (the
    running machine's real /Applications bundle must never answer the probe)
    and IDA_HOME is unset — a typed-row test observes only its own fixture."""
    monkeypatch.delenv("IDA_HOME", raising=False)
    monkeypatch.setattr(decompiler_supply, "_IDA_APP_DIRS", ())
    monkeypatch.setattr(decompiler_supply, "_IDA_DIR_ROOTS", ())
    monkeypatch.setattr(decompiler_supply, "_IDA_WINDOWS_ROOTS", ())
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


def test_typed_row_macos_ida_bundle_satisfies_without_ghidra(
        monkeypatch, tmp_path):
    """the env-supply fix acceptance: a macOS .app bundle install
    (`IDA X.app/Contents/MacOS/idat64` — where the CLI actually lives)
    satisfies the typed decompiler row with NO GHIDRA_HOME. The pre-fix
    PATH-only probe was the measured false negative: the machine HAD IDA
    installed and the row still FAILed."""
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    apps = tmp_path / "Applications"
    bundle_cli = apps / "IDA X.app" / "Contents" / "MacOS"
    bundle_cli.mkdir(parents=True)
    idat64 = bundle_cli / "idat64"
    idat64.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    idat64.chmod(0o755)
    monkeypatch.setattr(decompiler_supply, "_IDA_APP_DIRS", (apps,))
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    ws = tmp_path / "ws"
    ws.mkdir()

    status, detail = env_check.check_ghidra_typed(ws, "windows")

    assert status == "PASS", detail
    assert str(idat64) in detail, detail


def test_typed_row_ida_home_dir_satisfies_without_ghidra(monkeypatch, tmp_path):
    """the env-supply fix acceptance: IDA_HOME pointing at a plain install
    dir carrying idat64 satisfies the typed decompiler row (no GHIDRA_HOME,
    no MCP)."""
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    ida_root = tmp_path / "ida-root"
    ida_root.mkdir()
    idat64 = ida_root / "idat64"
    idat64.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    idat64.chmod(0o755)
    monkeypatch.setenv("IDA_HOME", str(ida_root))
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    ws = tmp_path / "ws"
    ws.mkdir()

    status, detail = env_check.check_ghidra_typed(ws, "linux")

    assert status == "PASS", detail
    assert str(idat64) in detail, detail


def test_typed_row_ida_home_is_bundle_aware(monkeypatch, tmp_path):
    """IDA_HOME accepts a .app BUNDLE ROOT — the probe resolves through
    Contents/MacOS/idat64 instead of demanding the literal bin dir."""
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    bundle = tmp_path / "IDA Professional 9.1.app"
    macos = bundle / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    idat64 = macos / "idat64"
    idat64.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    idat64.chmod(0o755)
    monkeypatch.setenv("IDA_HOME", str(bundle))
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    ws = tmp_path / "ws"
    ws.mkdir()

    status, detail = env_check.check_ghidra_typed(ws, "macos")

    assert status == "PASS", detail
    assert str(idat64) in detail, detail


def test_typed_row_path_ida_name_satisfies(monkeypatch, tmp_path):
    """The PATH rung keeps the legacy android-branch behavior for all four
    CLI names — `idat` (not just idat64) on PATH satisfies the row."""
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    bin_dir = tmp_path / "ida-bin"
    bin_dir.mkdir()
    idat = bin_dir / "idat"
    idat.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    idat.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    ws = tmp_path / "ws"
    ws.mkdir()

    status, detail = env_check.check_ghidra_typed(ws, "windows")

    assert status == "PASS", detail
    assert str(idat) in detail, detail


def test_ida_home_via_workspace_dotenv_satisfies_row(monkeypatch, tmp_path):
    """the env-supply fix: IDA_HOME rides the <ws>/.env fallback (env first,
    .env fills gaps — the same precedence as the GHIDRA_HOME binding): the
    provide-ida-path answer is recorded there and the Phase 0 re-run picks
    it up."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    ida_root = tmp_path / "ida-dotenv-root"
    ida_root.mkdir()
    idat64 = ida_root / "idat64"
    idat64.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    idat64.chmod(0o755)
    (ws / ".env").write_text(f"IDA_HOME={ida_root}\n", encoding="utf-8")
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    monkeypatch.setattr(env_check, "check_venv_sample",
                        lambda w, sha: (True, "stubbed venv"))

    rc = run(ws)

    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert rc == 0, "the IDA supply keeps the degraded class non-blocking"
    assert snap["checks"]["ghidra"]["status"] == "PASS", snap["checks"]["ghidra"]
    assert str(idat64) in snap["checks"]["ghidra"]["detail"]


def test_unsatisfied_decompiler_family_emits_structured_choice(
        monkeypatch, tmp_path, capsys):
    """the env-supply fix acceptance: an unsatisfied decompiler family (no
    Ghidra, no local IDA, no decompiler MCP) carries the machine-readable
    install CHOICE — decision_pending machinery, exact option keys — in
    runs/.env-check.json under `pending_decisions` AND on a parseable stdout
    line, while the row stays T3-restricted non-blocking (the degradation
    policy is untouched)."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    # the MCP face carries no decompiler supply: isolated HOME (no
    # ~/.claude.json user scope) and no workspace .mcp.json
    home = tmp_path / "isolated-home"
    home.mkdir(exist_ok=True)  # the suite fixture pre-creates the empty HOME
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(env_check, "check_venv_sample",
                        lambda w, sha: (True, "stubbed venv"))

    rc = run(ws)

    out = capsys.readouterr().out
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert rc == 0, "the CHOICE must not flip the exit code (T3 policy)"
    assert snap["checks"]["ghidra"]["status"] == "FAIL"
    assert snap["checks"]["ghidra"]["detail"].startswith("T3-restricted:")
    decision = snap["pending_decisions"]["decisions"][0]
    assert decision["decision_id"] == "decompiler_supply"
    assert decision["kind"] == "choice"
    assert decision["default"] is None
    assert decision["options"] == [
        "install-ghidra", "register-ida-pro-mcp",
        "provide-ida-path", "static-only"]
    # the agent-do commands ride the decision context, extracted from the
    # ONE toolchain decompiler NextAction text (not a second platform table)
    import sys as _sys
    expected_ghidra = {
        "darwin": "brew install --cask ghidra",
        "win32": "choco install ghidra -y",
    }.get(_sys.platform, "apt-get install -y ghidra")
    assert decision["context"]["install_ghidra_command"] == expected_ghidra
    assert decision["context"]["mcp_register_command"] == (
        "claude mcp add --transport http ida-pro-mcp <ida-mcp-url>")
    line = next(l for l in out.splitlines()
                if l.startswith("PENDING_DECISIONS:"))
    doc = json.loads(line[len("PENDING_DECISIONS:"):])
    assert doc["flow"] == "env_check"
    assert doc["decisions"][0]["options"] == [
        "install-ghidra", "register-ida-pro-mcp",
        "provide-ida-path", "static-only"]


def test_no_pending_choice_when_decompiler_supply_present(
        monkeypatch, tmp_path, capsys):
    """The CHOICE arms ONLY on an unsatisfied family: a present Ghidra (the
    legacy GHIDRA_HOME face) writes no pending_decisions key and no stdout
    line — a satisfied family is never asked."""
    ws = _kunglao_ws(tmp_path)
    monkeypatch.delenv(FLAG_NAME, raising=False)
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    fake_headless = tmp_path / platform_paths.analyze_headless_name()
    fake_headless.write_text("", encoding="utf-8")
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", fake_headless)
    monkeypatch.setattr(env_check, "check_venv_sample",
                        lambda w, sha: (True, "stubbed venv"))

    rc = run(ws)

    out = capsys.readouterr().out
    snap = json.loads((ws / "runs" / ".env-check.json").read_text(encoding="utf-8"))
    assert rc == 0
    assert "pending_decisions" not in snap
    assert not any(l.startswith("PENDING_DECISIONS:")
                   for l in out.splitlines())


def test_android_native_so_row_satisfied_by_bundle_ida(monkeypatch, tmp_path):
    """the env-supply fix: the android branch rides the SAME local-IDA ladder
    (it was PATH-only shutil.which — the asymmetry the measured machine
    exposed): a native-.so sample + a bundle IDA NOT on PATH -> the native
    decompiler requirement is satisfied and the row PASSes naming the path."""
    import zipfile
    import env_check
    _no_local_ida(monkeypatch, tmp_path)
    apps = tmp_path / "Applications"
    macos = apps / "IDA Professional 9.1.app" / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    idat64 = macos / "idat64"
    idat64.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    idat64.chmod(0o755)
    monkeypatch.setattr(decompiler_supply, "_IDA_APP_DIRS", (apps,))
    monkeypatch.setattr(env_check, "GHIDRA_DEFAULT", None)
    fake_bin = tmp_path / "bin-android"
    fake_bin.mkdir()
    for n in ("jadx", "baksmali"):
        p = fake_bin / n
        p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        p.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_bin))
    ws = tmp_path / "ws"
    (ws / "bins").mkdir(parents=True)
    with zipfile.ZipFile(ws / "bins" / "sample.apk", "w") as zf:
        zf.writestr("classes.dex", b"dex\n" + b"\x00" * 32)
        zf.writestr("lib/arm64-v8a/libnative.so", b"\x7fELF" + b"\x00" * 16)

    status, detail = env_check.check_ghidra_typed(ws, "android")

    assert status == "PASS", detail
    assert str(idat64) in detail, detail
