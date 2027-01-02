# -*- coding: utf-8 -*-
"""tests/test_must_stop_coverage_601.py — #601 must-stop guard coverage (four
items, one theme).

Four gaps, one delivery:

  1. dispatch command grammar +4 pattern families (chmod wide grant /
     recursive delete without the VM keyword / pipe-execute remote script /
     privileged-execute wrapper), each with negative controls;
  2. `_must_stop_dispatch` returns the RULE ID and `_warn_must_stop` emits a
     unified-log trace row whose matched_rule field carries it (additive
     #818-style schema field on kunglao_log.emit);
  3. MCP host-channel face: main-agent direct calls to mcp__ghidra__* /
     mcp__x64dbg__* / mcp__frida__* get REJECTED by orchestrator_tool_guard
     (REJECT + trace row); workers inside .wt-* pass (dispatch-side filters
     untouched);
  4. Bash-face precision: command-POSITION matching (&&/||/;/| segments,
     segment-first word) so the field false positives (cd .../jadx/bin,
     grep floss) vanish; emit carries matched_rule instead of first token.

Mirrors tests/test_orchestrator_tool_guard_608.py (evaluate() shape) and
tests/test_dispatch_protocol.py TestDispatchMustStop (subprocess hook run).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _load_guard():
    spec = importlib.util.spec_from_file_location(
        "orchestrator_tool_guard_601", ROOT / "hooks" / "orchestrator_tool_guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _event_rows(ws: Path, action: str) -> list[dict]:
    """Scan every kunglao day file under ws (rglob: dispatch_gate resolves
    the workspace root from the payload cwd — a nested malware-analysis-
    workspace subdir is a legal root, so a flat glob can miss the rows)."""
    rows = []
    for f in sorted(ws.rglob("kunglao-*.jsonl")):
        rows += [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines()
                 if ln.strip()]
    return [r for r in rows if r.get("action") == action]


# ===========================================================================
# 3) MCP host-channel face (main agent direct calls)
# ===========================================================================

class TestOrchestratorMcpFace:
    GUARD = staticmethod(_load_guard)

    def test_ghidra_direct_call_rejected(self, tmp_path):
        mod = self.GUARD()
        ws = tmp_path / "ws"
        ws.mkdir()
        rc, err, ctx = mod.evaluate({"cwd": str(ws),
                                     "tool_name": "mcp__ghidra__decompile_function",
                                     "tool_input": {}})
        assert rc == 2, f"main-agent ghidra MCP must REJECT; got rc={rc}"
        assert "REJECT" in err
        assert ctx and "worker" in ctx.lower(), "guidance names the dispatch path"

    def test_x64dbg_and_frida_namespaces_rejected(self, tmp_path):
        mod = self.GUARD()
        ws = tmp_path / "ws"
        ws.mkdir()
        for tool in ("mcp__x64dbg__start_session", "mcp__frida__attach",
                     "mcp__x64dbg__read_memory", "mcp__frida__spawn"):
            rc, err, _ctx = mod.evaluate({"cwd": str(ws), "tool_name": tool,
                                          "tool_input": {}})
            assert rc == 2, f"{tool} must REJECT; got rc={rc}"

    def test_worker_worktree_passes(self, tmp_path):
        mod = self.GUARD()
        wt = tmp_path / ".wt-C100"
        wt.mkdir()
        rc, err, ctx = mod.evaluate({"cwd": str(wt),
                                     "tool_name": "mcp__ghidra__decompile_function",
                                     "tool_input": {}})
        assert (rc, err, ctx) == (0, "", None), "workers keep the MCP face"

    def test_mcp_reject_leaves_trace_row_with_matched_rule(self, tmp_path):
        mod = self.GUARD()
        ws = tmp_path / "ws"
        ws.mkdir()
        mod.evaluate({"cwd": str(ws), "tool_name": "mcp__ghidra__decompile_function",
                      "tool_input": {}})
        rows = _event_rows(ws, "orchestrator_mcp_reject")
        assert rows, "the REJECT must be durable"
        row = rows[-1]
        assert row["matched_rule"] == "mcp__ghidra__*"
        assert row["exit"] == 2
        assert row["tool"] == "mcp__ghidra__decompile_function"


# ===========================================================================
# 4) Bash-face precision (command-position matching)
# ===========================================================================

class TestBashFacePrecision:
    GUARD = staticmethod(_load_guard)

    # field false positives (AUDIT_REPORT §11): must vanish entirely
    FIELD_FALSE_POSITIVES = [
        "cd .../jadx/bin",
        "cd .../jadx/bin && ls",
        "grep floss evidence/floss-raw.txt",
        "cat runs/logs/kunglao-20260828.jsonl | head -5",
        "sed -n '1,10p' scripts/event_taxonomy.py",
        "echo \"run jadx from the worker, not here\"",
    ]

    # command-position positives: must still be caught
    COMMAND_POSITIVE = [
        "jadx -d out app.apk",
        "cd /d/tools && jadx -d out app.apk",
        "apktool d app.apk",
        "floss sample.exe",
        "tools/ghidra/support/analyzeHeadless.bat -import sample",
        "FOO=1 PATH=/x:/y jadx -d out app.apk",   # env-assignment prefix skipped
    ]

    def test_field_false_positives_vanish(self, tmp_path):
        mod = self.GUARD()
        ws = tmp_path / "ws"
        ws.mkdir()
        for cmd in self.FIELD_FALSE_POSITIVES:
            rc, err, ctx = mod.evaluate({"cwd": str(ws), "tool_name": "Bash",
                                         "tool_input": {"command": cmd}})
            assert (rc, err, ctx) == (0, "", None), (
                f"field false positive must vanish: {cmd!r} -> ctx={ctx!r}")

    def test_command_position_still_signals(self, tmp_path):
        """#57 gate 2: the face REJECTS now (framework-layer posture, no
        opt-out) — the #601 command-position precision itself is unchanged:
        every command-position analysis binary is still caught, with the
        repair path (dispatch a worker) on both channels."""
        mod = self.GUARD()
        ws = tmp_path / "ws"
        ws.mkdir()
        for cmd in self.COMMAND_POSITIVE:
            rc, err, ctx = mod.evaluate({"cwd": str(ws), "tool_name": "Bash",
                                         "tool_input": {"command": cmd}})
            assert rc == 2 and "REJECT orchestrator_tool_guard" in err, (
                f"command-position analysis binary must REJECT: {cmd!r}")
            assert ctx and "ispatch" in ctx, (
                f"repair path must say: dispatch a worker: {cmd!r}")

    def test_warn_emit_carries_matched_rule(self, tmp_path):
        mod = self.GUARD()
        ws = tmp_path / "ws"
        ws.mkdir()
        mod.evaluate({"cwd": str(ws), "tool_name": "Bash",
                      "tool_input": {"command": "jadx -d out app.apk"}})
        rows = _event_rows(ws, "orchestrator_tool_violation")
        assert rows and rows[-1]["matched_rule"] == "jadx"


# ===========================================================================
# 5) emit schema: matched_rule is an additive null-default field
# ===========================================================================

class TestEmitSchemaMatchedRule:
    def test_matched_rule_lands_in_row(self, tmp_path):
        import kunglao_log
        kunglao_log.emit(tmp_path, "test", "converge", matched_rule="R-1")
        all_rows = []
        for p in sorted((tmp_path / "runs" / "logs").glob("kunglao-*.jsonl")):
            all_rows += [json.loads(ln) for ln in
                         p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        row = all_rows[-1]
        assert row["matched_rule"] == "R-1"

    def test_absent_matched_rule_is_null_key(self, tmp_path):
        import kunglao_log
        kunglao_log.emit(tmp_path, "test", "converge")
        all_rows = []
        for p in sorted((tmp_path / "runs" / "logs").glob("kunglao-*.jsonl")):
            all_rows += [json.loads(ln) for ln in
                         p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert all_rows[-1]["matched_rule"] is None


# ===========================================================================
# 6) wiring: matcher row + registry bookkeeping + vocabulary
# ===========================================================================

class TestMcpFaceWiring:
    def test_deployed_wiring_carries_mcp_row(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import hook_activation
        row = ("PreToolUse", hook_activation.ORCHESTRATOR_MCP_MATCHER,
               "orchestrator_tool_guard.py")
        assert row in hook_activation._DEPLOYED_WIRING
        # the legacy Bash row stays
        assert ("PreToolUse", "Bash", "orchestrator_tool_guard.py") \
            in hook_activation._DEPLOYED_WIRING

    def test_register_hooks_writes_mcp_matcher_entry(self, tmp_path, monkeypatch):
        import pathlib
        sys.path.insert(0, str(ROOT / "scripts"))
        import hook_activation
        fake_home = tmp_path / "fake-home"
        (fake_home / ".claude").mkdir(parents=True)
        monkeypatch.setattr(pathlib.Path, "home", lambda: fake_home)
        ws = tmp_path / "ws"
        ws.mkdir()
        hook_activation.register_hooks(workspace=ws)
        settings = json.loads(
            (ws / ".claude" / "settings.json").read_text(encoding="utf-8"))
        matchers = [e.get("matcher")
                    for e in settings["hooks"]["PreToolUse"]
                    if any("orchestrator_tool_guard.py" in
                           str(h.get("command", "")) for h in e.get("hooks", []))]
        assert "Bash" in matchers, "legacy Bash face stays"
        assert hook_activation.ORCHESTRATOR_MCP_MATCHER in matchers, (
            f"fresh wire-up must add the MCP matcher row; got {matchers}")

    def test_double_registration_sentinel_updated(self):
        import wire_up_settings
        assert wire_up_settings.DOUBLE_REGISTERED_HOOKS == frozenset({
            "worker_budget.py", "orchestrator_tool_guard.py",
            "write_guard.py",  # #516: the Bash register face
            # the RT read barrier (PreToolUse + UserPromptSubmit) and the
            # evidence sha-pin freeze (Write|Edit|MultiEdit + Bash)
            "rt_read_barrier.py", "evidence_pin_guard.py"})

    def test_emit_action_words_registered(self):
        import event_taxonomy
        assert "orchestrator_mcp_reject" in event_taxonomy.EMIT_ACTIONS
        assert "orchestrator_tool_violation" in event_taxonomy.EMIT_ACTIONS
