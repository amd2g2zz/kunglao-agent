# -*- coding: utf-8 -*-
"""tests/test_worker_budget_sinks_decision.py — the pending chain
decision binds the dispatch family face (chain-decision-execution-binding
task 2).

Spec: openspec/changes/chain-decision-execution-binding/specs/
chain-decision-execution/spec.md — "The pending decision's family SHALL
be the authoritative declared family" and "A pending decision SHALL have
a bounded lifecycle".

The face under test is the real ``worker_budget_sinks._method_family_gate``
(the pre_check chokepoint); only the sampler reconciliation is stubbed so
the dispatch-time draw is deterministic. Fixtures are synthetic.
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

# Pin the WORKTREE rlvr.strategy_store into sys.modules before the sinks
# module's _path_hygiene bootstrap can insert a deployed scripts root.
import rlvr.strategy_store as _ss_preinit  # noqa: E402,F401


def _load(name: str, base: Path):
    spec = importlib.util.spec_from_file_location(name, base / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def sinks():
    return _load("worker_budget_sinks", HOOKS)


def _ws(tmp_path: Path, status: str = "OPEN") -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001", "status": status}]}),
        encoding="utf-8")
    return ws


def _pending(ws: Path, *, family: str = "static-decompile",
             decision_id: str = "dec-1", claim: str = "C-001") -> dict:
    from rlvr import rollout_chain as rc
    out = rc.write_pending(ws, decision_id=decision_id, claim=claim,
                           family=family, prior_chains=[],
                           signature="sig-1")
    assert out["written"], out
    return out


def _prompt(family: str | None = None, claim: str = "C-001") -> str:
    dispatch = {"version": 1, "claim": claim, "tier": 1, "tools": ["grep"]}
    if family:
        dispatch["method_family"] = family
    return ('```json\n'
            + json.dumps({"kunglao_dispatch": dispatch})
            + '\n```\nfacts-snapshot: 1 facts\n')


class _Sampler:
    """The dispatch-time draw stand-in — ``reconcile_declaration``'s
    contract shape (actual = declared or sampled, deviates recorded)."""

    def __init__(self, sampled: str = "dynamic-trace", propensity: float = 0.6):
        self.sampled = sampled
        self.propensity = propensity
        self.calls: list[str | None] = []

    def __call__(self, ws, declared, arm_meta=None):
        self.calls.append(declared)
        deviates = bool(declared and declared != self.sampled)
        return {"sampled_family": self.sampled, "propensity": self.propensity,
                "prior_source": "store", "deviates": deviates,
                "actual_method_family": declared or self.sampled,
                "method_source": ("override" if deviates
                                  else "declared" if declared
                                  else "sampled-adoption")}


def _gate(sinks, ws: Path, prompt: str, dispatch_id: str = "d-1"):
    return sinks._method_family_gate(
        {"workspace": str(ws)}, prompt, "C-001", "kunglao-worker", 1, [],
        dispatch_id=dispatch_id)


# ---------- the planned family executes --------------------------------

def test_pending_decision_family_is_the_authoritative_declared(
        sinks, tmp_path, monkeypatch, capsys):
    """The decision names static-decompile, the sampler draws
    dynamic-trace: the executed family is the decision's, the deviation
    is recorded with both values, and the record is consumed once."""
    ws = _ws(tmp_path)
    _pending(ws, family="static-decompile")
    sampler = _Sampler(sampled="dynamic-trace")
    monkeypatch.setattr(sinks, "_sample_reconciliation", sampler)
    rc, value, view = _gate(sinks, ws, _prompt())
    assert rc is None
    assert value == "static-decompile"
    assert sampler.calls == ["static-decompile"], (
        "the decision's family must be the declared input the sampler "
        "reconciles against")
    assert view["actual_method_family"] == "static-decompile"
    assert view["sampled_family"] == "dynamic-trace"
    assert view["deviates"] is True
    err = capsys.readouterr().err
    assert "SAMPLE-DEV: declared static-decompile != sampled dynamic-trace" in err
    from rlvr import rollout_chain as rc_mod
    stored = rc_mod.read_pending(ws, "C-001")
    assert stored["consumed_by"] == "d-1"
    assert stored["decision_id"] == "dec-1"


def test_envelope_conflict_resolves_to_the_pending_decision(
        sinks, tmp_path, monkeypatch):
    """The envelope declares a different family: it is recorded as a
    conflict and the decision's family executes."""
    ws = _ws(tmp_path)
    _pending(ws, family="static-decompile")
    sampler = _Sampler(sampled="static-decompile", propensity=0.5)
    monkeypatch.setattr(sinks, "_sample_reconciliation", sampler)
    rc, value, view = _gate(sinks, ws, _prompt("dynamic-trace"))
    assert rc is None
    assert value == "static-decompile"
    assert sampler.calls == ["static-decompile"]
    assert view["decision_id"] == "dec-1"
    assert view["decision_conflict"] == "dynamic-trace"


def test_no_pending_decision_keeps_the_legacy_path(
        sinks, tmp_path, monkeypatch):
    """Absence of a pending record leaves the legacy declared/sampled
    resolution byte-identical (no pending directory is created)."""
    ws = _ws(tmp_path)
    sampler = _Sampler(sampled="static-decompile")
    monkeypatch.setattr(sinks, "_sample_reconciliation", sampler)
    rc, value, view = _gate(sinks, ws, _prompt("dynamic-trace"))
    assert rc is None
    assert value == "dynamic-trace"
    assert sampler.calls == ["dynamic-trace"]
    assert "decision_id" not in view
    assert not (ws / "runs" / ".chain-decisions").exists()


# ---------- the bounded lifecycle --------------------------------------

def test_pending_decision_for_a_non_dispatchable_claim_expires(
        sinks, tmp_path, monkeypatch):
    """The claim left the dispatchable set: the record is marked stale
    and the dispatch falls through to the legacy path (never rejected)."""
    ws = _ws(tmp_path, status="PROVEN")
    _pending(ws, family="static-decompile")
    sampler = _Sampler(sampled="static-decompile")
    monkeypatch.setattr(sinks, "_sample_reconciliation", sampler)
    rc, value, _view = _gate(sinks, ws, _prompt("dynamic-trace"))
    assert rc is None
    assert value == "dynamic-trace"
    assert sampler.calls == ["dynamic-trace"]
    from rlvr import rollout_chain as rc_mod
    stored = rc_mod.read_pending(ws, "C-001")
    assert stored["stale"] is True
    assert stored["stale_reason"] == "claim-not-dispatchable"
    assert stored["consumed_by"] is None


def test_consumed_pending_decision_is_not_reused(
        sinks, tmp_path, monkeypatch):
    """One-shot consumption: a second dispatch of the same claim does
    not reuse the decision."""
    ws = _ws(tmp_path)
    _pending(ws, family="static-decompile")
    from rlvr import rollout_chain as rc_mod
    assert rc_mod.pending_decision(ws, "C-001") is not None
    assert rc_mod.mark_pending_consumed(ws, "C-001", "d-1")
    sampler = _Sampler(sampled="static-decompile")
    monkeypatch.setattr(sinks, "_sample_reconciliation", sampler)
    rc, value, _view = _gate(sinks, ws, _prompt("dynamic-trace"),
                             dispatch_id="d-2")
    assert rc is None
    assert value == "dynamic-trace"
    assert sampler.calls == ["dynamic-trace"]
    stored = rc_mod.read_pending(ws, "C-001")
    assert stored["consumed_by"] == "d-1"
    assert stored["stale_reason"] == "consumed"


def test_newer_pending_decision_supersedes_the_older(
        sinks, tmp_path, monkeypatch):
    """One record per claim, newest wins: the superseded decision is
    marked on the new record and only the newest family executes."""
    ws = _ws(tmp_path)
    _pending(ws, family="static-decompile", decision_id="dec-1")
    out = _pending(ws, family="dynamic-trace", decision_id="dec-2")
    assert out["superseded"] == "dec-1"
    sampler = _Sampler(sampled="static-decompile")
    monkeypatch.setattr(sinks, "_sample_reconciliation", sampler)
    rc, value, _view = _gate(sinks, ws, _prompt())
    assert rc is None
    assert value == "dynamic-trace"
    assert sampler.calls == ["dynamic-trace"]
    from rlvr import rollout_chain as rc_mod
    stored = rc_mod.read_pending(ws, "C-001")
    assert stored["decision_id"] == "dec-2"
    assert stored["supersedes"] == "dec-1"
    assert stored["consumed_by"] == "d-1"
