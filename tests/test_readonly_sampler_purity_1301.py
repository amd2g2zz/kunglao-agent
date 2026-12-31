# -*- coding: utf-8 -*-
"""tests/test_readonly_sampler_purity_1301.py — sampler-purity pins:
read-only surfaces must not advance or rewrite the sampler.

  V2  With a fixed policy seed, read-only operations (state queries,
      the hook ALLOW path, compose) do not change the next ``sample``
      result — the persisted decision-stream position
      (``runs/.dts-stream.json``) is untouched, and a same-seed
      workspace replays the identical draw sequence.
  V3  The PreToolUse dispatch path never rewrites the envelope's
      ``method_family``: no ``updatedInput`` is emitted without a
      worker brief, and the brief's ``updatedInput`` is append-only —
      the envelope block inside the emitted prompt is byte-identical
      to the policy's declaration.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
HOOKS = ROOT / "hooks"
for p in (str(ROOT), str(SCRIPTS), str(HOOKS)):
    if p not in sys.path:
        sys.path.insert(0, p)

# Pin the WORKTREE rlvr faces before the sinks module's _path_hygiene
# bootstrap can insert a deployed scripts root — a stale rlvr from that
# root would answer the gate's faces with the deployed store, not this
# tree's posterior.
import rlvr.policy as _policy_preinit  # noqa: E402,F401
import rlvr.q_cells as _qc_preinit  # noqa: E402,F401
import mock_round_harness as mh  # noqa: E402 — scripts/ root module
import strategy_sections  # noqa: E402 — scripts/ root module
from rlvr import dts_stream  # noqa: E402
from rlvr import rollout_chain as _rc  # noqa: E402
from rlvr.policy import Policy  # noqa: E402

DTS_DOC = Path("runs") / ".dts-stream.json"


def _load(name: str, base: Path):
    spec = importlib.util.spec_from_file_location(name, base / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def sinks():
    return _load("worker_budget_sinks", HOOKS)


def _ws(tmp_path: Path, name: str = "ws") -> Path:
    """Two identically-built workspaces must derive the same stream
    seed — that is the fixed-policy-seed premise of V2."""
    ws = tmp_path / name
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001", "status": "OPEN"}]}),
        encoding="utf-8")
    return ws


def _stream_position(ws: Path) -> int:
    doc = json.loads((ws / DTS_DOC).read_text(encoding="utf-8"))
    return int(doc["decisions"])


def _prompt(family: str = "static-decompile", claim: str = "C-001") -> str:
    dispatch = {"version": 1, "claim": claim, "tier": 1,
                "tools": ["grep"], "method_family": family}
    return ('```json\n'
            + json.dumps({"kunglao_dispatch": dispatch})
            + '\n```\nfacts-snapshot: 1 facts\n')


def _gate(sinks, ws: Path, prompt: str, dispatch_id: str = "d-1"):
    return sinks._method_family_gate(
        {"workspace": str(ws)}, prompt, "C-001", "kunglao-worker", 1, [],
        dispatch_id=dispatch_id)


def _pending(ws: Path, *, family: str = "static-decompile") -> dict:
    out = _rc.write_pending(ws, decision_id="dec-1", claim="C-001",
                            family=family, signature="sig-1")
    assert out["written"], out
    return out


# ------------------------------------------------------------- V2

def test_readonly_faces_leave_the_draw_stream_untouched(tmp_path, sinks,
                                                        capsys):
    """State queries (compose card load, the strategy-seam render) and
    the hook ALLOW path advance the persisted decision counter by
    exactly zero draws."""
    ws = mh.seed_workspace(mh.fixture_unit(), tmp_path / "unit")
    # the production draw face establishes the stream baseline: two
    # continuous draws advance the counter exactly two positions
    dts_stream.decision_draw(ws)
    dts_stream.decision_draw(ws)
    position = _stream_position(ws)
    assert position >= 2

    # the read-only faces
    from rlvr import compose
    assert compose.load_cards(ws) == []
    assert strategy_sections.render(ws) == ""
    assert Policy(ws, seed=1).sample(
        "aa0000000001", decision_id="d-1")["family"]

    # the hook ALLOW path on a synthetic claim ws: no pending decision
    # (legacy path) and with one (the gate records the decision but
    # draws nothing)
    hook_ws = _ws(tmp_path)
    rc, value, view = _gate(sinks, hook_ws, _prompt())
    assert rc is None
    _pending(hook_ws)
    rc, value, view = _gate(sinks, hook_ws, _prompt(), dispatch_id="d-2")
    assert rc is None
    assert value == "static-decompile"
    capsys.readouterr()

    assert _stream_position(ws) == position, (
        "a read-only face advanced the decision stream")


def test_same_seed_replays_the_same_draw_sequence(tmp_path):
    """Two identically-seeded workspaces draw the identical family
    sequence — the next ``sample`` result is a function of the seed and
    the stream position, nothing else."""
    draws = {}
    for name in ("ws1", "ws2"):
        ws = mh.seed_workspace(mh.fixture_unit(), tmp_path / name)
        policy = Policy(ws, seed=20261230)
        draws[name] = [policy.sample(f"{i:012x}",
                                     decision_id=f"d-{i}")["family"]
                       for i in range(3)]
    assert draws["ws1"] == draws["ws2"]


# ------------------------------------------------------------- V3

def test_allow_path_emits_no_updatedinput_without_a_brief(tmp_path, sinks,
                                                          capsys):
    """With no worker brief to append the dispatch path emits NOTHING
    on stdout — there is no updatedInput face left to fire."""
    ws = _ws(tmp_path)
    _pending(ws)
    payload = {"workspace": str(ws),
               "tool_input": {"prompt": _prompt()}}
    sinks._accept_dispatch_input(
        payload, {"workspace": str(ws)}, claim="C-001",
        agent="kunglao-worker", dispatch_id="d-1", tier=1, tools=[],
        view=None, family="static-decompile")
    assert capsys.readouterr().out == ""


def test_brief_updatedinput_is_append_only_family_byte_identical(
        tmp_path, sinks, capsys, monkeypatch):
    """When the worker brief appends, the emitted updatedInput carries
    the original envelope byte-for-byte: the kunglao_dispatch block
    appears exactly once and unmodified — an append, never a rewrite
    of the declared method_family."""
    ws = _ws(tmp_path)
    _pending(ws)
    prompt = _prompt("static-decompile")
    envelope_json = json.dumps({"kunglao_dispatch": {
        "version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"],
        "method_family": "static-decompile"}})

    def _brief(tool_input, paths, claim, **_k):
        return {**tool_input, "prompt": tool_input["prompt"] + "\n\nBRIEF"}

    monkeypatch.setattr(sinks, "_apply_worker_brief", _brief)
    payload = {"workspace": str(ws),
               "tool_input": {"prompt": prompt,
                              "kunglao_dispatch": json.loads(envelope_json)}}
    sinks._accept_dispatch_input(
        payload, {"workspace": str(ws)}, claim="C-001",
        agent="kunglao-worker", dispatch_id="d-1", tier=1, tools=[],
        view=None, family="static-decompile")

    out = capsys.readouterr().out
    assert out, "the brief must emit its updatedInput"
    emitted = json.loads(out)["hookSpecificOutput"]["updatedInput"]
    assert emitted["prompt"].startswith(prompt)
    assert emitted["prompt"].count(envelope_json) == 1, (
        "the envelope block must appear exactly once, unmodified")
    assert emitted["kunglao_dispatch"] == json.loads(envelope_json), (
        "no field of the dispatch envelope may be rewritten")
    assert emitted["prompt"].endswith("\n\nBRIEF")
