# -*- coding: utf-8 -*-
"""tests/test_rc6_f5_bookkeeping.py — rc6 fix wave F5 (K25/K26/K29).

Pins:
  K25 — update_index imports cleanly (no swallowed module-level NameError),
        the stop face indexes late facts/*.md missing from facts/_INDEX.md
        (idempotent; existing rows untouched), and a malformed fact fails
        open with a WARN (no crash);
  K26 — chain decisions are idempotent when the decision state is unchanged
        and a live pending record exists (same decision_id, no supersede);
        changed state / changed seed / consumed or cleared pending mint a
        new decision;
  K29 — the eval loop session launches under the explicit restricted
        permission boundary (default permission mode, restricted
        --allowedTools, empty MCP config, no WebSearch/WebFetch, no
        bypassPermissions / dangerously-skip).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
HOOKS = ROOT / "hooks"
for p in (str(ROOT), str(SCRIPTS), str(HOOKS), str(ROOT / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import event_loop  # noqa: E402
import eval_loop_runner as lr  # noqa: E402
import round_closure  # noqa: E402
from rlvr import rollout_chain as rc  # noqa: E402


# --------------------------------------------------------------- helpers

def _ws(tmp_path: Path, claims: list[dict] | None = None) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims or [
            {"id": "C-002", "status": "OPEN"}]}),
        encoding="utf-8")
    return ws


def _fact(ws: Path, fid: str, *, status: str = "VERIFIED",
          claim_id: str = "C-002", title: str = "late fact",
          malformed: bool = False) -> Path:
    d = ws / "facts"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{fid}.md"
    if malformed:
        path.write_text("no frontmatter here\n", encoding="utf-8")
        return path
    path.write_text(
        "---\n"
        f"id: {fid}\n"
        "type: fact\n"
        f"title: {title}\n"
        "status: " + status + "\n"
        f"claim_id: {claim_id}\n"
        "---\n\nbody\n", encoding="utf-8")
    return path


def _decision_ws(tmp_path: Path) -> Path:
    """A workspace whose decision faces are live (same shape as
    tests/test_event_loop.py::_decision_ws)."""
    ws = tmp_path / "wsd"
    (ws / "runs").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(
        "family: native-signature\nlane: binary\n"
        "verification_method: replay-evidence\n"
        "constraints:\n  dynamic_re: allowed\n"
        "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
        "    candidates: [static-decompile, dynamic-trace]\n",
        encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-001", "status": "PROVEN"},
            {"id": "C-002", "status": "OPEN", "answers_question": "PQ1"},
        ]}), encoding="utf-8")
    from rlvr import priors
    assert priors.seed_intake_prior(
        ws, families=["static-decompile", "dynamic-trace"])
    return ws


def _decide(ws: Path, seed: int = 1) -> dict:
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    seen: dict = {}

    def executor(w, action, s):
        seen["plan"] = dict(s.chain_plan or {})

    assert event_loop.decide_chain(ws, st, {"run_chain": executor},
                                   seed=seed) is True
    return seen["plan"]


def _pending_doc(ws: Path) -> dict:
    return json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
        .read_text(encoding="utf-8"))


def _chain_decision_rows(ws: Path) -> list[dict]:
    rows: list[dict] = []
    for p in (ws / "runs" / "logs").glob("kunglao-*.jsonl"):
        rows += [json.loads(ln) for ln in p.read_text(encoding="utf-8")
                 .splitlines() if '"chain_decision"' in ln]
    return rows


# ================================================================== K25

def test_update_index_import_is_not_degraded():
    """The module-level emit read an undefined name and swallowed the
    NameError into _IMPORT_DEGRADED — a fresh import must be clean."""
    spec = importlib.util.spec_from_file_location(
        "update_index_f5_fresh", SCRIPTS / "update_index.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert getattr(mod, "_IMPORT_DEGRADED", []) == []


def test_update_index_cli_emits_a_real_event(tmp_path):
    """The observability emit is live on the real upsert face and lands
    a row in the target workspace's log ledger."""
    import update_index
    ws = _ws(tmp_path)
    idx = ws / "facts" / "_INDEX.md"
    idx.write_text("# _INDEX\n", encoding="utf-8")
    assert update_index.main([
        "update_index.py", "upsert", str(idx),
        "F001", "OPEN", "C-002", "first fact"]) == 0
    logs = list((ws / "runs" / "logs").glob("kunglao-*.jsonl"))
    assert logs, "upsert produced no log row"
    text = "\n".join(p.read_text(encoding="utf-8") for p in logs)
    assert '"actor": "update_index"' in text or '"actor":"update_index"' in text


def test_stop_face_indexes_late_fact_and_leaves_rows_untouched(tmp_path):
    ws = _ws(tmp_path)
    idx = ws / "facts" / "_INDEX.md"
    idx.write_text("# _INDEX\nF001 | PROVEN | C-001 | old row\n",
                   encoding="utf-8")
    _fact(ws, "F050-late", status="VERIFIED", claim_id="C-002",
          title="late conclusion")
    assert round_closure.process_event({"cwd": str(ws)}) == 0
    lines = idx.read_text(encoding="utf-8").splitlines()
    assert "F001 | PROVEN | C-001 | old row" in lines
    assert "F050-late | VERIFIED | C-002 | late conclusion" in lines
    before = idx.read_text(encoding="utf-8")
    assert round_closure.process_event({"cwd": str(ws)}) == 0
    assert idx.read_text(encoding="utf-8") == before


def test_stop_face_flush_fails_open_on_malformed_fact(tmp_path, capsys):
    ws = _ws(tmp_path)
    idx = ws / "facts" / "_INDEX.md"
    idx.write_text("# _INDEX\n", encoding="utf-8")
    _fact(ws, "F060-bad", malformed=True)
    _fact(ws, "F061-good", status="INFERRED", claim_id="C-002",
          title="good conclusion")
    assert round_closure.process_event({"cwd": str(ws)}) == 0
    text = idx.read_text(encoding="utf-8")
    assert "F060-bad |" not in text
    assert "F061-good | INFERRED | C-002 | good conclusion" in text
    err = capsys.readouterr().err
    assert "F060-bad" in err and "WARN" in err


# ================================================================== K26

def test_two_decides_unchanged_state_reuse_decision_id(tmp_path):
    ws = _decision_ws(tmp_path)
    first = _decide(ws, seed=1)
    doc1 = _pending_doc(ws)
    second = _decide(ws, seed=1)
    doc2 = _pending_doc(ws)
    assert first["decision_id"] == second["decision_id"]
    assert doc2["decision_id"] == doc1["decision_id"]
    assert "supersedes" not in doc2
    assert len(_chain_decision_rows(ws)) == 1


def test_changed_state_mints_new_decision_superseding_old(tmp_path):
    ws = _decision_ws(tmp_path)
    first = _decide(ws, seed=1)
    _fact(ws, "F100-new", status="PROVEN", claim_id="C-002",
          title="new evidence")
    second = _decide(ws, seed=1)
    doc = _pending_doc(ws)
    assert second["decision_id"] != first["decision_id"]
    assert doc["decision_id"] == second["decision_id"]
    assert doc["supersedes"] == first["decision_id"]


def test_changed_seed_mints_new_decision(tmp_path):
    ws = _decision_ws(tmp_path)
    first = _decide(ws, seed=1)
    second = _decide(ws, seed=2)
    assert second["decision_id"] != first["decision_id"]


def test_consumed_pending_mints_new_decision(tmp_path):
    ws = _decision_ws(tmp_path)
    first = _decide(ws, seed=1)
    assert rc.mark_pending_consumed(ws, "C-002", "d-1") is True
    second = _decide(ws, seed=1)
    doc = _pending_doc(ws)
    assert second["decision_id"] != first["decision_id"]
    assert doc["decision_id"] == second["decision_id"]
    assert doc["consumed_by"] is None


def test_cleared_pending_mints_new_decision(tmp_path):
    ws = _decision_ws(tmp_path)
    first = _decide(ws, seed=1)
    (ws / "runs" / ".chain-decisions" / "pending-C-002.json").unlink()
    second = _decide(ws, seed=1)
    doc = _pending_doc(ws)
    assert second["decision_id"] != first["decision_id"]
    assert doc["decision_id"] == second["decision_id"]
    assert "supersedes" not in doc


# ================================================================== K29

def _tag_values(argv: list[str], flag: str) -> list[str]:
    out: list[str] = []
    i = argv.index(flag) + 1
    while i < len(argv) and not argv[i].startswith("--"):
        out.append(argv[i])
        i += 1
    return out


def test_eval_loop_runner_claude_argv_uses_restricted_boundary(tmp_path):
    mcp = tmp_path / "empty-mcp.json"
    argv = lr.build_claude_argv(
        "PROMPT", plugin_dir=Path("/repo"), budget_usd=2.5, mcp_config=mcp)
    assert argv[0] == "claude"
    assert argv[argv.index("-p") + 1] == "PROMPT"
    assert argv[argv.index("--plugin-dir") + 1] == "/repo"
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert "bypassPermissions" not in argv
    assert not any("dangerously-skip-permissions" in a for a in argv)
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--mcp-config") + 1] == str(mcp)
    disallowed = _tag_values(argv, "--disallowedTools")
    assert "WebSearch" in disallowed and "WebFetch" in disallowed
    allowed = _tag_values(argv, "--allowedTools")
    assert {"Read", "Write", "Edit", "Bash"} <= set(allowed)
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--max-budget-usd") + 1] == "2.5"


def test_eval_loop_runner_cc_default_argv_uses_restricted_boundary(tmp_path):
    mcp = tmp_path / "empty-mcp.json"
    argv = lr.build_cc_default_argv("PROMPT", 7.5, mcp_config=mcp)
    assert argv[:3] == ["claude", "-p", "PROMPT"]
    assert "--plugin-dir" not in argv
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert "bypassPermissions" not in argv
    disallowed = _tag_values(argv, "--disallowedTools")
    assert "WebSearch" in disallowed and "WebFetch" in disallowed
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--mcp-config") + 1] == str(mcp)
    assert "Bash" in _tag_values(argv, "--allowedTools")
    assert argv[argv.index("--max-budget-usd") + 1] == "7.5"


def test_launch_session_writes_empty_mcp_config_for_the_restricted_argv(
        tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    captured: dict = {}

    class _Proc:
        returncode = 0
        pid = 12345

        def communicate(self, timeout=None):
            return (json.dumps({"type": "result", "total_cost_usd": 0.0,
                                "usage": {}}), "")

    def _fake_popen(argv, **kwargs):
        captured["argv"] = list(argv)
        mcp = Path(argv[argv.index("--mcp-config") + 1])
        captured["mcp_exists"] = mcp.is_file()
        captured["mcp_text"] = mcp.read_text(encoding="utf-8") if mcp.is_file() else ""
        return _Proc()

    monkeypatch.setattr(lr.subprocess, "Popen", _fake_popen)
    rec = lr.launch_session(ws, "PROMPT", budget_usd=1.0, wall_cap_s=5,
                            plugin_dir=Path("/repo"))
    assert rec["argv"] == captured["argv"]
    assert captured["mcp_exists"], "the empty MCP config must exist at launch"
    assert json.loads(captured["mcp_text"]) == {"mcpServers": {}}
    assert captured["argv"][captured["argv"].index("--permission-mode") + 1] \
        == "default"
    assert "bypassPermissions" not in captured["argv"]
