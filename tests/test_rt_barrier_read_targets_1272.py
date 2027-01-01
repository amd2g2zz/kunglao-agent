# -*- coding: utf-8 -*-
"""tests/test_rt_barrier_read_targets_1272.py — the blind read-target
authorization face.

The dispatch envelope's ``read_targets`` are the barrier's EXEMPT set for
the act they dispatch: a blind act may Read exactly the paths its own
envelope declared (the barrier blocks UNDECLARED producer narrative, not
the attack targets the envelope authorizes). Three invariants ride the
same face:

  - the exemption is per-act and exact-path: an undeclared face still
    denies, and declaring one facts file does not open the directory;
  - the policy learning faces (runs/experience.jsonl, q-cell-log,
    method-family-log) are NEVER exemptable — no envelope can open them
    (the blind-settlement wall survives any envelope);
  - a blind-class dispatch declaring a MALFORMED read_targets block is
    rejected at the gate, before budget burn — the gate does not silently
    admit what the barrier would kill in-act. A non-blind dispatch keeps
    the advisory posture at the same version.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

# hooks/ rides pytest.ini's pythonpath (a top-level hooks insert reorders
# shared-name module resolution — the syspath-hygiene pin)

import lib_kunglao  # noqa: E402
from worker_budget import pre_check  # noqa: E402


def _load_hook():
    spec = importlib.util.spec_from_file_location(
        "rt_read_barrier_uut_auth", ROOT / "hooks" / "rt_read_barrier.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ws(tmp_path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text("claims: []\n", encoding="utf-8")
    (ws / "facts").mkdir()
    (ws / "facts" / "F001.md").write_text(
        "---\nid: F001\n---\n", encoding="utf-8")
    (ws / "facts" / "F002.md").write_text(
        "---\nid: F002\n---\n", encoding="utf-8")
    (ws / "facts" / "_INDEX.md").write_text(
        "F001 — conclusion: md5\n", encoding="utf-8")
    (ws / "notes").mkdir()
    (ws / "notes" / "n.md").write_text("maker note\n", encoding="utf-8")
    (ws / "runs").mkdir()
    (ws / "runs" / "verification-C-1.md").write_text(
        "verdict: verified\n", encoding="utf-8")
    (ws / "runs" / "worker-status-w1.md").write_text(
        "status: in-progress\n", encoding="utf-8")
    (ws / "runs" / "method-family-log.jsonl").write_text(
        '{"sentinel": "LEARN_POISON_FAMILY"}\n', encoding="utf-8")
    (ws / "runs" / "q-cell-log.jsonl").write_text(
        '{"sentinel": "LEARN_POISON_QCELL"}\n', encoding="utf-8")
    (ws / "runs" / "experience.jsonl").write_text(
        '{"sentinel": "LEARN_POISON_EXPERIENCE"}\n', encoding="utf-8")
    (ws / "evidence").mkdir()
    (ws / "evidence" / "replay-C-1.json").write_text(
        '{"claim_id": "C-1"}', encoding="utf-8")
    (ws / "evidence" / "verdict.json").write_text(
        '{"verdict": "PASS"}', encoding="utf-8")
    return ws


def _envelope(**fields) -> dict:
    """A blind-class v1 envelope meta declaring one facts read target."""
    meta = {"version": 1, "claim": "C-1", "tier": 1,
            "agent": "kunglao-redteam", "method_family": "static-decompile",
            "read_targets": [{"path": "facts/F001.md", "lines": [1, 2]}],
            "read_fallback": "symbol-first"}
    meta.update(fields)
    return meta


def _prompt(meta: dict) -> str:
    # the facts-snapshot marker keeps the gate battery's snapshot face
    # quiet so the tests observe the read_targets face directly
    return json.dumps({"kunglao_dispatch": meta}) + "\nfacts-snapshot: 2 facts"


def _dispatch_payload(ws: Path, meta: dict, *,
                      agent_id: str | None = None) -> dict:
    """The orchestrator's Agent tool call dispatching the blind act."""
    ti = {"subagent_type": str(meta.get("agent") or "kunglao-redteam"),
          "prompt": _prompt(meta)}
    p = {"cwd": str(ws), "tool_name": "Agent", "tool_input": ti}
    if agent_id:
        p["agent_id"] = agent_id
    return p


def _read_payload(ws: Path, rel: str, *, agent_type: str,
                  agent_id: str | None = None,
                  session: str | None = None) -> dict:
    p = {"cwd": str(ws), "tool_name": "Read",
         "tool_input": {"file_path": str(ws / rel)}}
    if agent_type:
        p["agent_type"] = agent_type
    if agent_id:
        p["agent_id"] = agent_id
    if session:
        p["session_id"] = session
    return p


def _ledger_actions(ws: Path) -> list[dict]:
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return []
    return [json.loads(ln)
            for p in sorted(logs.glob("kunglao-*.jsonl"))
            for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


# ---------- pin: a blind act reads its declared read_target ----------

def test_blind_act_reads_declared_read_target_subagent_face(tmp_path):
    """The subagent path: the dispatch face records the envelope's
    authorization; the act's Read of the declared path passes."""
    mod = _load_hook()
    ws = _ws(tmp_path)
    meta = _envelope()
    rc, err, _ctx = mod.evaluate(_dispatch_payload(ws, meta))
    assert rc == 0, err
    rc, err, _ctx = mod.evaluate(
        _read_payload(ws, "facts/F001.md", agent_type="kunglao-redteam"))
    assert rc == 0, f"the declared target must pass: {err}"
    rc, _e, _c = mod.evaluate(
        _read_payload(ws, "facts/F001.md", agent_type="kunglao-redteam",
                      agent_id="a1b2c3"))
    assert rc == 0, "the declared target passes with an agent_id too"


def test_blind_act_reads_declared_read_target_armed_session(tmp_path):
    """The armed-session path: arming records the envelope's read_targets;
    the act's Read of the declared path passes."""
    mod = _load_hook()
    ws = _ws(tmp_path)
    rc = mod.main_face_user_prompt({"cwd": str(ws), "session_id": "sess-rt",
                                    "prompt": _prompt(_envelope())})
    assert rc == 0
    rc, err, _ctx = mod.evaluate(
        _read_payload(ws, "facts/F001.md", agent_type="", session="sess-rt"))
    assert rc == 0, f"the declared target must pass in the armed session: {err}"


# ---------- pin: undeclared faces still deny ----------

def test_undeclared_faces_still_denied(tmp_path):
    mod = _load_hook()
    ws = _ws(tmp_path)
    meta = _envelope(read_targets=[
        {"path": "facts/F001.md", "lines": [1, 2]},
        {"path": "notes/n.md", "symbol": "note"}],
        read_fallback="symbol-first")
    rc, _e, _c = mod.evaluate(_dispatch_payload(ws, meta))
    assert rc == 0
    # n.md IS declared here — it passes (the envelope is the authority)
    rc, _e, _c = mod.evaluate(
        _read_payload(ws, "notes/n.md", agent_type="kunglao-redteam"))
    assert rc == 0, "a DECLARED notes face passes — the envelope is the authority"
    # everything undeclared keeps the wall
    for rel in ("notes/other.md", "facts/F002.md", "facts/_INDEX.md",
                "runs/verification-C-1.md", "runs/worker-status-w1.md",
                "runs/C-1-verify-note.md", "evidence/verdict.json"):
        (ws / "notes" / "other.md").write_text("x\n", encoding="utf-8")
        rc, err, _ctx = mod.evaluate(
            _read_payload(ws, rel, agent_type="kunglao-redteam"))
        assert rc == 2, f"undeclared {rel} must still deny"
        assert "REJECT rt_read_barrier" in err


def test_declaring_one_fact_does_not_open_the_directory(tmp_path):
    mod = _load_hook()
    ws = _ws(tmp_path)
    rc, _e, _c = mod.evaluate(_dispatch_payload(ws, _envelope()))
    assert rc == 0
    rc, err, _ctx = mod.evaluate(
        _read_payload(ws, "facts/F002.md", agent_type="kunglao-redteam"))
    assert rc == 2, "the exemption is exact-path, not the facts/ directory"
    assert "REJECT rt_read_barrier" in err


# ---------- pin: the learning faces are never exemptable ----------

def test_settler_with_declared_facts_still_denies_learning_faces(tmp_path):
    mod = _load_hook()
    ws = _ws(tmp_path)
    meta = _envelope(agent="kunglao-settler")
    rc, _e, _c = mod.evaluate(_dispatch_payload(ws, meta))
    assert rc == 0
    rc, _e, _c = mod.evaluate(
        _read_payload(ws, "facts/F001.md", agent_type="kunglao-settler"))
    assert rc == 0, "the settler's declared fact target passes"
    for rel in ("runs/method-family-log.jsonl", "runs/q-cell-log.jsonl",
                "runs/experience.jsonl"):
        rc, err, _ctx = mod.evaluate(
            _read_payload(ws, rel, agent_type="kunglao-settler"))
        assert rc == 2, f"the learning face {rel} is never exemptable"
        assert "REJECT rt_read_barrier" in err


def test_declaring_a_learning_face_in_read_targets_still_denies(tmp_path):
    """Even when the envelope names a learning face in read_targets, the
    read denies — the never-exempt set outranks the envelope."""
    mod = _load_hook()
    ws = _ws(tmp_path)
    meta = _envelope(agent="kunglao-settler", read_targets=[
        {"path": "runs/experience.jsonl", "lines": [1, 1]},
        {"path": "runs/q-cell-log.jsonl", "lines": [1, 1]}])
    rc, _e, _c = mod.evaluate(_dispatch_payload(ws, meta))
    assert rc == 0
    for rel in ("runs/experience.jsonl", "runs/q-cell-log.jsonl"):
        rc, err, _ctx = mod.evaluate(
            _read_payload(ws, rel, agent_type="kunglao-settler"))
        assert rc == 2, f"declaring {rel} must not open it"
        assert "REJECT rt_read_barrier" in err


# ---------- pin: malformed read_targets rejects at the gate ----------

def _min_paths(ws: Path) -> dict:
    import event_loop
    event_loop.register_listener(ws, session="rta-1272")
    return {"workspace": str(ws), "state": ws / "analysis_state.txt",
            "register": ws / "claim-register.yaml",
            "deps": ws / "claim_deps.yaml",
            "task_spec": ws / "task_spec.yaml"}


def test_blind_dispatch_with_malformed_read_targets_rejected(tmp_path):
    """A blind-class dispatch with a broken read_targets block is
    rejected at the dispatch gate — before the act burns its budget
    fighting the barrier — regardless of the envelope version."""
    ws = _ws(tmp_path)
    meta = _envelope(read_targets=[{"path": "facts/F001.md"}])  # no symbol/lines
    rc = pre_check({"tool_input": {"name": "kunglao-redteam",
                                   "prompt": _prompt(meta)}},
                   _min_paths(ws))
    assert rc == 2, "a malformed blind read_targets block must reject"


def test_worker_malformed_read_targets_stays_advisory(tmp_path):
    """The contrast face: the same malformed block on a NON-blind dispatch
    keeps the advisory posture (the gate tightening is blind-scoped)."""
    ws = _ws(tmp_path)
    meta = _envelope(agent="w-test", method_family="static-decompile",
                     read_targets=[{"path": "facts/F001.md"}])
    rc = pre_check({"tool_input": {"name": "w-test",
                                   "prompt": _prompt(meta)}},
                   _min_paths(ws))
    assert rc == 0, "a non-blind dispatch keeps the advisory posture"


# ---------- the pure-blind declaration and the recorded authorization ----

def test_pure_blind_scope_declares_no_exemption(tmp_path):
    """`blind_scope: raw-evidence-only` is the explicit pure-blind
    declaration: the declared read_targets do NOT exempt."""
    mod = _load_hook()
    ws = _ws(tmp_path)
    meta = _envelope(blind_scope="raw-evidence-only")
    rc, _e, _c = mod.evaluate(_dispatch_payload(ws, meta))
    assert rc == 0
    rc, err, _ctx = mod.evaluate(
        _read_payload(ws, "facts/F001.md", agent_type="kunglao-redteam"))
    assert rc == 2, "the pure-blind declaration keeps the wall shut"
    assert "REJECT rt_read_barrier" in err


def test_opt_out_read_targets_keeps_barrier_shut(tmp_path):
    mod = _load_hook()
    ws = _ws(tmp_path)
    meta = _envelope(read_targets="none (reasoning: raw evidence only)")
    rc, _e, _c = mod.evaluate(_dispatch_payload(ws, meta))
    assert rc == 0
    rc, _e, _c = mod.evaluate(
        _read_payload(ws, "facts/F001.md", agent_type="kunglao-redteam"))
    assert rc == 2, "the opt-out declares no exemption"


def test_gate_records_the_blind_authorization_row(tmp_path):
    """The gate's recording face: the read_targets row carries the blind
    authorization (the exempt set it admitted)."""
    ws = _ws(tmp_path)
    rc = pre_check({"tool_input": {"name": "kunglao-redteam",
                                   "prompt": _prompt(_envelope())}},
                   _min_paths(ws))
    assert rc == 0, "a well-formed blind read_targets dispatch passes"
    rows = [r for r in _ledger_actions(ws)
            if r.get("action") == "read_targets_advisory"]
    assert rows, "the authorization row must be durable"
    detail = json.loads(rows[-1]["detail"])
    assert detail.get("blind") is True
    assert detail.get("exempt") == ["facts/f001.md"]


def test_lib_builder_and_blind_class_predicate():
    """The lib single source: the exempt-path builder and the blind-class
    predicate the gate and the barrier share."""
    lib = lib_kunglao
    paths = lib.read_target_paths(dict(
        read_targets=[{"path": "facts/F001.md", "lines": [1, 2]},
                      {"path": "../escape.md", "symbol": "x"},
                      "not-a-dict"],
        blind_scope=None))
    assert paths == ("facts/f001.md",), \
        "malformed items and workspace-escaping paths are dropped"
    assert lib.read_target_paths(
        {"blind_scope": "raw-evidence-only",
         "read_targets": [{"path": "facts/F001.md", "lines": [1, 2]}]}) == ()
    assert lib.read_target_paths(
        {"read_targets": "none (reasoning: pure blind)"}) == ()
    assert lib.read_target_paths(None) == ()
    assert lib.is_blind_class_agent("kunglao-redteam")
    assert lib.is_blind_class_agent("kunglao-settler")
    assert not lib.is_blind_class_agent("kunglao-worker")
    assert not lib.is_blind_class_agent("verdict-scorer")
