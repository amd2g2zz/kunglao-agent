# -*- coding: utf-8 -*-
"""tests/test_qa_dst_ops.py — the op-level unit battery for the DST
harness (the mutation floor): every op face's branches asserted against
synthetic workspaces; the hook seam is monkeypatched so the battery
runs in milliseconds — the real hook faces stay exercised by the e2e
scenario battery.
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from devkit.testsuites.dst_harness import (  # noqa: E402
    DstHarness, HarnessError, StubScript, claims_store_begin,
    claims_store_commit)
from devkit.testsuites.invariants import InvariantSet  # noqa: E402
from devkit.testsuites.liveness import LivenessAudit  # noqa: E402
from devkit.testsuites.scenario import (  # noqa: E402
    ScenarioError, load_scenario)

MINI_YAML = (
    "schema: dst-scenario/1\nid: mini\nkind: fault\nexpect: green\n"
    "properties: []\nops:\n  - {op: advance_clock}\n")


def _harness(tmp_path: Path, yaml_text: str = MINI_YAML):
    p = tmp_path / "mini.yaml"
    p.write_text(yaml_text, encoding="utf-8")
    doc = load_scenario(p)
    h = DstHarness(doc, root=tmp_path / "root")
    h.deploy_hooks()
    return h


def _runner(tmp_path: Path):
    h = _harness(tmp_path)
    return h, h.runner


def _with_faults(h, **faults):
    """A frozen ScenarioDoc with fault overrides (immutable replace)."""
    h.scenario = dataclasses.replace(h.scenario, faults=faults)
    return h


def _reg_doc(ws: Path) -> dict:
    return yaml.safe_load((ws / "claim-register.yaml")
                          .read_text(encoding="utf-8")) or {}


def _monkeypatch_gate(h, rc_gate=0, rc_budget=0, ctx="ok") -> list:
    """Patch the hook seam: run_hook returns fixed rcs (the ops' gate
    branches run without the real hooks)."""
    calls: list = []

    def fake_run_hook(name, payload):
        calls.append(name)
        if name == "dispatch_gate":
            return rc_gate, json.dumps({"hookSpecificOutput": {
                "additionalContext": ctx}}), ""
        return rc_budget, json.dumps({"hookSpecificOutput": {
            "additionalContext": ctx}}), ""
    h.run_hook = fake_run_hook
    return calls


def _seed_claim(h, cid: str = "C-1") -> None:
    h.runner.op_seed_claims({"claims": [{"id": cid, "status": "OPEN"}]})


def _prepared(h, claim: str = "C-1") -> None:
    """Seed + dispatch (gates monkeypatched) + worker artifacts + parked
    blind input (the settle-ready prefix the settlement-side op tests
    need — settle_parked settles over a committed dispatch)."""
    _seed_claim(h, claim)
    h.vars["claim"] = claim
    _monkeypatch_gate(h)
    h.runner.op_dispatch({"claim": claim, "as": "dispatch_id"})
    h.runner.op_worker_run({"claim": claim, "artifacts": [
        {"path": "evidence/x.bin", "body": "abc"}]})
    h.runner.op_park_settlement({"claim": claim,
                                 "artifacts": ["evidence/x.bin"]})


# ---- fixture ops -------------------------------------------------------------


class TestSeedClaims:
    def test_writes_register(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        d = runner.op_seed_claims({"claims": [{"id": "C-1",
                                               "status": "OPEN"}]})
        assert d == {"claims": ["C-1"]}
        assert _reg_doc(h.ws)["claims"][0]["id"] == "C-1"

    def test_merges_without_duplicates(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        runner.op_seed_claims({"claims": [{"id": "C-1"}]})
        d = runner.op_seed_claims({"claims": [{"id": "C-1"},
                                              {"id": "C-2"}]})
        assert d["claims"] == ["C-1", "C-2"]

    def test_repairs_corrupt_register(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        (h.ws / "claim-register.yaml").write_text("[]", encoding="utf-8")
        d = runner.op_seed_claims({"claims": [{"id": "C-1"}]})
        assert d["claims"] == ["C-1"]

    def test_empty_claims_refuses(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        with pytest.raises(HarnessError, match="no claims"):
            runner.op_seed_claims({"claims": []})

    def test_missing_id_refuses(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        with pytest.raises(HarnessError, match="no id"):
            runner.op_seed_claims({"claims": [{"status": "OPEN"}]})


class TestSample:
    def test_dts_draws_and_logs(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        d = runner.op_sample({"as": "claim"})
        assert d["sampler"] == "dts"
        assert d["sampled"] == "C-1"
        assert d["mode"] == "cold-rotation"
        assert h.vars["claim"] == "C-1"
        assert h.sample_log == ["C-1"]

    def test_dts_empty_register(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        d = runner.op_sample({"as": "claim"})
        assert d == {"sampled": "", "sampler": "dts"}
        assert h.vars["claim"] == ""

    def test_ordered_stall_stub(self, tmp_path) -> None:
        h = _with_faults(_runner(tmp_path)[0],
                         sampler="ordered-stall", sampled_claim="C-9")
        d = h.runner.op_sample({"as": "claim"})
        assert d == {"sampled": "C-9", "sampler": "ordered-stall"}
        assert h.sample_log == ["C-9"]

    def test_ordered_stall_needs_claim(self, tmp_path) -> None:
        h = _with_faults(_runner(tmp_path)[0], sampler="ordered-stall")
        with pytest.raises(HarnessError, match="sampled_claim"):
            h.runner.op_sample({"as": "claim"})

    def test_deps_yaml_read(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        (tmp_path / "root" / "ws" / "claim_deps.yaml").write_text(
            "blocked: []\n", encoding="utf-8")
        assert runner._load_deps() == {"blocked": []}


class TestDispatch:
    def test_gate_refuse_recorded(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        calls = _monkeypatch_gate(h, rc_gate=2, ctx="blocked by gate")
        d = runner.op_dispatch({"claim": "{claim}",
                                "as": "dispatch_id"})
        assert calls == ["dispatch_gate"]
        assert d["dispatched"] is False
        assert d["gate"] == "dispatch_gate"
        assert "blocked" in d["reason"]
        assert h.vars["dispatch_id"] == ""

    def test_budget_refuse_recorded(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h, rc_budget=2, ctx="budget said no")
        d = runner.op_dispatch({"claim": "{claim}",
                                "as": "dispatch_id"})
        assert d["dispatched"] is False
        assert d["gate"] == "worker_budget"
        assert "budget" in d["reason"]
        assert h.vars["dispatch_id"] == ""

    def test_transaction_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        _monkeypatch_gate(h)
        import devkit.testsuites.dst_harness as dh
        real = dh.claims_store_begin
        dh.claims_store_begin = lambda *a, **k: {"ok": False,
                                                 "reason": "no",
                                                 "dispatch_id": ""}
        try:
            with pytest.raises(HarnessError, match="transaction refused"):
                runner.op_dispatch({"claim": "C-1"})
        finally:
            dh.claims_store_begin = real

    def test_commit_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        _monkeypatch_gate(h)
        import devkit.testsuites.dst_harness as dh
        real_begin = dh.claims_store_begin
        real_commit = dh.claims_store_commit
        dh.claims_store_begin = lambda *a, **k: {"ok": True,
                                                 "reason": "",
                                                 "dispatch_id": "d9"}
        dh.claims_store_commit = lambda *a, **k: {"ok": False,
                                                  "reason": "no"}
        try:
            with pytest.raises(HarnessError, match="commit refused"):
                runner.op_dispatch({"claim": "C-1"})
        finally:
            dh.claims_store_begin = real_begin
            dh.claims_store_commit = real_commit

    def test_envelope_carries_v2_fields(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        seen = {}

        def capture(name, payload):
            seen["payload"] = payload
            return 2, "", ""
        h.run_hook = capture
        runner.op_dispatch({"claim": "C-1"})
        env = json.loads(seen["payload"]["tool_input"]["prompt"])
        dispatch = env["kunglao_dispatch"]
        for field in ("action_type", "context_recipe",
                      "verification_mode", "control"):
            assert dispatch[field], field


class TestWorkerRun:
    def test_writes_artifacts_and_status(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        d = runner.op_worker_run({
            "claim": "C-1", "status": "done",
            "artifacts": [{"path": "evidence/x.bin", "body": "abc"}]})
        assert d["artifacts"] == ["evidence/x.bin"]
        assert (h.ws / "evidence" / "x.bin").read_text() == "abc"
        status = (h.ws / "runs" / "worker-status-C-1.md").read_text()
        assert "status: done" in status
        assert "identity: w-stub" in status

    def test_missing_path_refuses(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        with pytest.raises(HarnessError, match="no path"):
            runner.op_worker_run({"claim": "C-1", "artifacts": [
                {"body": "x"}]})


class TestRedteam:
    def test_writes_report(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        d = runner.op_redteam({"claim": "C-1", "verdict": "CONFIRMED",
                               "body": "the evidence stands"})
        assert d["verdict"] == "CONFIRMED"
        text = (h.ws / "runs" / "rt-audit-C-1.md").read_text()
        assert "CONFIRMED" in text and "the evidence stands" in text
        assert h.vars["rt_report"] == str(h.ws / "runs"
                                          / "rt-audit-C-1.md")


class TestParkSettlement:
    def test_park_ok(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _prepared(h)
        d = runner.op_park_settlement({"claim": "C-1",
                                       "artifacts": ["evidence/x.bin"]})
        assert d["parked"].endswith("settlement-input-dst-C-1-s1.json")

    def test_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        with pytest.raises(HarnessError, match="park refused"):
            runner.op_park_settlement({"claim": "C-404",
                                       "artifacts": ["evidence/nope"]})


class TestSettlerRule:
    def test_writes_sealed_verdict(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _prepared(h)
        d = runner.op_settler_rule({
            "claim": "C-1", "identity": "settler:dst-settler-session",
            "actions": [{"action_id": "s1", "credit": 0.5,
                         "evidence": ["evidence/x.bin"]}]})
        assert d["identity"] == "settler:dst-settler-session"
        assert d["trajectory_credit"] == 0.5
        assert (h.ws / "runs"
                / "settlement-verdict-dst-C-1-s1.json").is_file()

    def test_trajectory_sums_actions(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _prepared(h)
        d = runner.op_settler_rule({
            "claim": "C-1", "identity": "settler:dst-settler-session",
            "actions": [{"action_id": "s1", "credit": 0.3,
                         "evidence": ["evidence/x.bin"]},
                        {"action_id": "s2", "credit": 0.2,
                         "evidence": ["evidence/x.bin"]}]})
        assert d["trajectory_credit"] == 0.5

    def test_worker_identity_fault_swaps(self, tmp_path) -> None:
        h = _with_faults(_runner(tmp_path)[0],
                         settler_identity="worker")
        _prepared(h)
        d = h.runner.op_settler_rule({"claim": "C-1",
                                      "identity": "settler:dst-settler-session"})
        assert d["identity"] == "w-stub"

    def test_credit_override_fault(self, tmp_path) -> None:
        h = _with_faults(_runner(tmp_path)[0], credit_override=0.9)
        _prepared(h)
        d = h.runner.op_settler_rule({"claim": "C-1",
                                      "identity": "settler:dst-settler-session"})
        assert d["trajectory_credit"] == 0.9
        assert d["actions"][0]["credit"] == 0.9


ACTIONS = [{"action_id": "s1", "credit": 0.5,
            "evidence": ["evidence/x.bin"]}]


def _rule(h, claim: str = "C-1") -> dict:
    return h.runner.op_settler_rule({
        "claim": claim, "identity": "settler:dst-settler-session",
        "actions": [{"action_id": a["action_id"], "credit": a["credit"],
                     "evidence": list(a["evidence"])} for a in ACTIONS]})


class TestSettle:
    def test_settle_records_outcomes(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _prepared(h)
        _rule(h)
        d = runner.op_settle({"claim": "C-1", "oracle_verdict": "pass"})
        assert d["times"] == 1
        assert d["settled"] == [True]

    def test_times_fault_replays(self, tmp_path) -> None:
        h = _with_faults(_runner(tmp_path)[0], settle_times=3)
        _prepared(h)
        _rule(h)
        d = h.runner.op_settle({"claim": "C-1", "oracle_verdict": "pass"})
        assert d["times"] == 3
        assert len(d["settled"]) == 3

    def test_settle_without_park_records_refusal(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        d = runner.op_settle({"claim": "C-1"})
        assert d["settled"] == [False]
        assert "input" in str(d["reasons"][0])


class TestSettleRound:
    def test_the_retired_entrance_settles_nothing(self, tmp_path) -> None:
        # the un-gated entrance is gone; the op reports the honest
        # empty audit (the scenario that fired this fault cannot bank)
        _h, runner = _runner(tmp_path)
        d = runner.op_settle_round({})
        assert d["settled"] == 0 and d["reason"], d


class TestClosure:
    def test_real_stop_face_runs(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        d = runner.op_closure({"claim": "C-1", "session_id": "s-x"})
        assert d["rc"] == 0


class TestChainFaces:
    def test_chain_open_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["dispatch_id"] = ""
        with pytest.raises(HarnessError, match="chain_open refused"):
            runner.op_chain_open({"claim": "C-1",
                                  "action": "operator.observe"})

    def test_chain_close_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        h.vars["chain_id"] = "rl-404"
        with pytest.raises(HarnessError, match="chain_close refused"):
            runner.op_chain_close({"chain_id": "{chain_id}",
                                   "terminal": "solved"})

    def test_chain_compile_mints_typed_plan(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h)
        runner.op_dispatch({"claim": "C-1", "as": "dispatch_id"})
        d = runner.op_chain_compile({"claim": "C-1",
                                     "dispatch_id": "{dispatch_id}",
                                     "family": "static_recovery"})
        import action_space
        assert d["chain_id"] == "rl-1"
        assert d["actions"][0] == "orchestration.dispatch"
        assert d["actions"][-1] == "orchestration.close_loop"
        assert all(a in action_space.ACTIONS for a in d["actions"])
        from rlvr import rollout_chain
        view = rollout_chain.chains(h.ws)[0]
        assert view["action"] == "orchestration.dispatch"
        assert view["plan"] == d["actions"]
        assert h.vars["chain_id"] == "rl-1"

    def test_chain_compile_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        h.vars["dispatch_id"] = ""
        with pytest.raises(HarnessError, match="chain_compile refused"):
            runner.op_chain_compile({"claim": "C-1"})


class TestPosteriorUpdate:
    def test_banks_row(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["dispatch_id"] = "d1"
        d = runner.op_posterior_update({"claim": "C-1", "credit": 0.4,
                                        "status": "settled"})
        assert d["claim"] == "C-1"
        from rlvr import consolidated_ledger
        rows = consolidated_ledger.read(h.ws, "knowledge")
        assert any(r.get("schema") == "posterior-store/1" for r in rows)


class TestTransition:
    def test_refusal_is_loud(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        with pytest.raises(HarnessError, match="refused"):
            runner.op_transition({"claim": "C-1",
                                  "event": "settle_proven"})


class TestResampleAndClock:
    def test_resample_delegates(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        d = runner.op_resample({"as": "r1"})
        assert d["sampled"] == "C-1"
        assert h.sample_log == ["C-1"]

    def test_advance_clock(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        d = runner.op_advance_clock({"minutes": 30})
        assert d["now"] == "2026-12-25T00:30:00Z"


class TestStubScript:
    def test_behaviors_in_order_last_repeats(self) -> None:
        s = StubScript("x", [{"a": 1}, {"a": 2}])
        assert s.call() == {"a": 1}
        assert s.call() == {"a": 2}
        assert s.call() == {"a": 2}  # the last one repeats

    def test_empty_script_refuses(self) -> None:
        with pytest.raises(HarnessError, match="no scripted behavior"):
            StubScript("x", []).call()


class TestClaimsStoreHelpers:
    def test_begin_and_commit(self, tmp_path) -> None:
        h = _harness(tmp_path)
        _seed_claim(h)
        out = claims_store_begin(h.ws, "C-1", "w-stub")
        assert out["ok"] is True
        assert out["dispatch_id"]
        assert claims_store_commit(h.ws, "C-1")["ok"] is True

    def test_unknown_claim_commit_refuses(self, tmp_path) -> None:
        """begin opens the intent unconditionally (the journal face);
        the COMMIT is where an unknown claim refuses."""
        h = _harness(tmp_path)
        out = claims_store_begin(h.ws, "C-404", "w-stub")
        assert out["ok"] is True
        assert claims_store_commit(h.ws, "C-404")["ok"] is False


class TestCliFaces:
    def test_program_ops_helper(self, tmp_path) -> None:
        p = tmp_path / "mini.yaml"
        p.write_text(MINI_YAML, encoding="utf-8")
        from devkit.testsuites.dst_harness import _program_ops
        assert "advance_clock" in _program_ops(load_scenario(p))


# ---- mutation-strengthening battery: exact observable behavior --------------


class TestDispatchExact:
    """Pin op_dispatch's exact observable contract (envelope bytes, the
    detail dicts on every branch, the seam vars)."""

    def test_envelope_dict_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        seen = {}

        def capture(name, payload):
            seen["name"] = name
            seen["payload"] = payload
            return 2, "", ""
        h.run_hook = capture
        runner.op_dispatch({"claim": "{claim}"})
        assert seen["name"] == "dispatch_gate"
        assert seen["payload"]["tool_name"] == "Agent"
        assert seen["payload"]["cwd"] == str(h.ws)
        desc = seen["payload"]["tool_input"]["prompt"]
        assert seen["payload"]["tool_input"]["description"] == desc
        assert seen["payload"]["tool_input"]["name"] == "w-stub"
        assert json.loads(desc) == {"kunglao_dispatch": {
            "v": 1, "claim": "C-1", "agent": "w-stub",
            "method_family": "static_recovery", "tier": 1,
            "action_type": "dispatch",
            "context_recipe": "facts_snapshot",
            "verification_mode": "none", "control": "continue",
            "prompt": "facts-snapshot: 0 facts at "
                      "2026-12-25T00:00:00Z\nwork claim C-1"}}

    def test_gate_refuse_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h, rc_gate=2, ctx="blocked by gate")
        d = runner.op_dispatch({"claim": "{claim}", "as": "dispatch_id",
                                "agent": "w-9"})
        assert d == {"dispatched": False, "claim": "C-1",
                     "gate": "dispatch_gate", "rc": 2,
                     "reason": "blocked by gate"}
        assert h.vars["dispatch_id"] == ""

    def test_budget_refuse_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h, rc_budget=2, ctx="no budget")
        d = runner.op_dispatch({"claim": "{claim}", "as": "dispatch_id"})
        assert d == {"dispatched": False, "claim": "C-1",
                     "gate": "worker_budget", "rc": 2,
                     "reason": "no budget"}
        assert h.vars["dispatch_id"] == ""

    def test_happy_path_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h)
        import devkit.testsuites.dst_harness as dh
        real_begin, real_commit = dh.claims_store_begin, \
            dh.claims_store_commit
        dh.claims_store_begin = lambda *a, **k: {
            "ok": True, "reason": "intent-open", "dispatch_id": "d42"}
        dh.claims_store_commit = lambda *a, **k: {"ok": True,
                                                  "reason": ""}
        try:
            d = runner.op_dispatch({"claim": "{claim}",
                                    "as": "dispatch_id",
                                    "agent": "w-9",
                                    "family": "web",
                                    "tier": 3})
        finally:
            dh.claims_store_begin = real_begin
            dh.claims_store_commit = real_commit
        assert d == {"dispatched": True, "claim": "C-1",
                     "dispatch_id": "d42", "agent": "w-9"}
        assert h.vars["dispatch_id"] == "d42"
        assert h.vars["agent:C-1"] == "w-9"


class TestExactObservables:
    """Pin the exact observable shapes the first battery's neighbors
    leave free (dict keys, messages, output bytes)."""

    def test_deploy_hooks_state_exact(self, tmp_path) -> None:
        h = _harness(tmp_path, MINI_YAML_WITH_HOOKS)
        state = json.loads((h.ws / ".hook_state.json")
                           .read_text(encoding="utf-8"))
        assert state["tier"] == "advisory"
        assert state["phase"] == "DISPATCH"
        assert state["paused_hooks"] == []
        assert state["user_override"] == {}
        assert state["expires_at"] == "2099-12-31T23:59:59Z"
        assert state["active_hooks"] == ["round_closure"]
        assert state["ts"] == "2026-12-25T00:00:00Z"
        text = (h.ws / "CLAUDE.md").read_text(encoding="utf-8")
        assert text.strip()
        assert (h.ws / "analysis_state.txt").read_text(
            encoding="utf-8").startswith("# dst harness fixture")

    def test_worker_run_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        d = runner.op_worker_run({
            "claim": "C-1", "status": "blocked",
            "artifacts": [{"path": "e/a", "body": "x"},
                          {"path": "e/b", "body": "y"}]})
        assert d == {"claim": "C-1", "artifacts": ["e/a", "e/b"],
                     "status": "blocked"}
        assert h.vars["worker_status:C-1"].endswith(
            "runs/worker-status-C-1.md")
        assert h.vars["artifacts:C-1"] == json.dumps(["e/a", "e/b"])
        status = (h.ws / "runs" / "worker-status-C-1.md").read_text()
        assert status == ("status: blocked\nclaim: C-1\n"
                          "identity: w-stub\nartifacts: ['e/a', 'e/b']\n")

    def test_redteam_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        d = runner.op_redteam({"claim": "C-1", "verdict": "REFUTED"})
        assert d == {"claim": "C-1", "verdict": "REFUTED"}
        report = (h.ws / "runs" / "rt-audit-C-1.md").read_text()
        assert report == ("identity: rt-stub\nclaim: C-1\n"
                          "verdict: REFUTED\n\n")

    def test_settle_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _prepared(h)
        _rule(h)
        d = runner.op_settle({"claim": "C-1", "oracle_verdict": "pass",
                              "times": 2,
                              "has_reproducible_evidence": True})
        assert d["times"] == 2
        assert d["settled"] == [True, False]  # the 2nd settles as replay
        assert "duplicate" in d["reasons"][1]
        assert h.vars["settled:C-1"] == "1"

    def test_settle_round_exact(self, tmp_path) -> None:
        _h, runner = _runner(tmp_path)
        d = runner.op_settle_round({})
        assert d == {"settled": 0, "rounds": 0,
                     "reason": "no terminal claim has a committed "
                               "dispatch - nothing to settle"}

    def test_closure_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        d = runner.op_closure({"claim": "C-1", "session_id": "s-q"})
        assert d["rc"] == 0
        assert d["claim"] == "C-1"
        assert isinstance(d["stdout"], str)

    def test_resample_and_clock_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        assert runner.op_resample({"as": "r"}) == {
            "sampled": "C-1", "sampler": "dts", "mode": "cold-rotation"}
        assert runner.op_advance_clock({}) == {
            "now": "2026-12-25T00:01:00Z"}
        assert runner.op_advance_clock({"minutes": 0}) == {
            "now": "2026-12-25T00:02:00Z"}

    def test_var_and_hook_reason(self, tmp_path) -> None:
        out = json.dumps({"hookSpecificOutput": {
            "additionalContext": "line1\nline2"}})
        assert DstHarness.hook_reason(out, "") == "line1 line2"
        assert DstHarness.hook_reason("", "err line\nnext") == "err line"
        assert DstHarness.hook_reason("not json", "") == ""

    def test_cli_list_output(self, tmp_path, capsys) -> None:
        from devkit.testsuites.dst_harness import _cli_list
        assert _cli_list() == 0
        out = capsys.readouterr().out
        assert "scenarios: 11" in out
        assert "kind=green expect=green" in out
        assert "kind=fault expect=red" in out

    def test_arg_parser_flags(self) -> None:
        from devkit.testsuites.dst_harness import _arg_parser
        args = _arg_parser().parse_args(["--list"])
        assert args.list is True and args.run is None
        args = _arg_parser().parse_args(["--run", "fi-04-blind-settler",
                                         "--seed", "3"])
        assert args.run == "fi-04-blind-settler" and args.seed == 3
        args = _arg_parser().parse_args(["--run"])
        assert args.run == ""

    def test_cli_run_unknown_refuses(self, capsys) -> None:
        from devkit.testsuites.dst_harness import _cli_run
        assert _cli_run("no-such-scenario", None, None, False) == 2
        assert "no scenario named" in capsys.readouterr().err

    def test_cli_run_one_scenario(self, tmp_path, capsys) -> None:
        from devkit.testsuites.dst_harness import _cli_run
        code = _cli_run("green-baseline-seven-steps",
                        tmp_path / "root", None, False)
        assert code == 0
        out = capsys.readouterr().out
        assert '"verdict": "green"' in out
        assert '"scenario_id": "green-baseline-seven-steps"' in out


MINI_YAML_WITH_HOOKS = (
    "schema: dst-scenario/1\nid: mini\nkind: fault\nexpect: green\n"
    "hooks: [round_closure]\n"
    "properties: []\nops:\n  - {op: advance_clock}\n")


class TestExactObservables2:
    """Third strengthening pass: the invariant clauses and CLI faces the
    first two batches left unasserted (mutmut survivors by function)."""

    def test_idempotent_amendment_replay(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        row = {"schema": "rollout-ledger/1", "ts": "2026-12-25T00:00:00Z",
               "rollout_id": "round_credit/C-1", "reward": 0.5,
               "settlement": {"reward": 0.5, "band": "TRAJECTORY",
                              "rule_id": "r1", "evidence_refs": []}}
        _append(ws, "settlement", dict(row))
        _append(ws, "settlement", dict(row))
        vs = InvariantSet().check_one(ws, "settlement-idempotent")
        assert vs and "replay through an un-deduped entrance" in vs[0].reason

    def test_idempotent_amendment_distinct_pass(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        base = {"schema": "rollout-ledger/1", "ts": "2026-12-25T00:00:00Z",
                "rollout_id": "round_credit/C-1", "reward": 0.5,
                "settlement": {"reward": 0.5, "band": "TRAJECTORY",
                               "rule_id": "r1", "evidence_refs": []}}
        _append(ws, "settlement", dict(base))
        other = dict(base)
        other["settlement"] = dict(base["settlement"], reward=0.6)
        _append(ws, "settlement", other)
        assert InvariantSet().check_one(ws, "settlement-idempotent") == []

    def test_settled_wire_without_digest_flagged(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", {
            "schema": "settlement-gate/1", "ts": "2026-12-25T00:00:00Z",
            "claim": "C-1", "identity": "settler:dst-settler-session",
            "settled": True})
        vs = InvariantSet().check_one(ws, "settlement-idempotent")
        assert any("no content digest" in v.reason for v in vs)

    def test_decision_receipt_plan_steps(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "chains", {
            "schema": "rollout-chain/1", "ts": "2026-12-25T00:00:00Z",
            "chain_id": "rl-3", "status": "open", "claim": "C-1",
            "family": "static_recovery", "action": "operator.observe",
            "dispatch_id": "d1", "agent": "w-stub",
            "plan": ["operator.observe", "read the packer strings"]})
        vs = InvariantSet().check_one(ws, "decision-receipt-typed")
        assert any("plan step 1" in v.reason and
                   "vocabulary member" in v.reason for v in vs)

    def test_decision_receipt_step_dicts(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "chains", {
            "schema": "rollout-chain/1", "ts": "2026-12-25T00:00:00Z",
            "chain_id": "rl-4", "status": "open", "claim": "C-1",
            "family": "static_recovery", "action": "operator.observe",
            "dispatch_id": "d1", "agent": "w-stub",
            "plan": [{"action": "operator.trace"},
                     {"action": "operator.observe"}]})
        assert InvariantSet().check_one(ws, "decision-receipt-typed") == []

    def test_liveness_main_cli(self, tmp_path, capsys) -> None:
        from devkit.testsuites.liveness import main as liveness_main
        ws = _base_ws(tmp_path)
        assert liveness_main(["--ws", str(ws)]) == 1
        out = capsys.readouterr().out
        doc = json.loads(out)
        assert doc["engine"] == "stdlib-fold"
        assert doc["ok"] is False
        assert any("settled=0" in v for v in doc["violations"])

    def test_liveness_main_usage(self) -> None:
        from devkit.testsuites.liveness import main as liveness_main
        with pytest.raises(SystemExit):
            liveness_main([])

    def test_transition_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h)
        runner.op_dispatch({"claim": "C-1", "as": "dispatch_id"})
        runner.op_redteam({"claim": "C-1", "verdict": "CONFIRMED"})
        d = runner.op_transition({"claim": "C-1",
                                  "event": "settle_proven",
                                  "verification": "{rt_report}"})
        assert d == {"claim": "C-1", "event": "settle_proven"}

    def test_posterior_update_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        h.vars["dispatch_id"] = "d1"
        d = runner.op_posterior_update({"claim": "C-1", "credit": 0.4,
                                        "status": "settled",
                                        "family": "web"})
        assert d["claim"] == "C-1"
        from rlvr import consolidated_ledger
        rows = [r for r in consolidated_ledger.read(h.ws, "knowledge")
                if r.get("schema") == "posterior-store/1"]
        assert rows and rows[-1]["credit"] == 0.4
        assert rows[-1]["method_family"] == "web"
        assert rows[-1]["claim"] == "C-1"

    def test_park_detail_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        runner.op_worker_run({"claim": "C-1", "artifacts": [
            {"path": "evidence/x.bin", "body": "abc"}]})
        d = runner.op_park_settlement({"claim": "C-1",
                                       "artifacts": ["evidence/x.bin"],
                                       "act_outcome": "completed"})
        assert d == {"claim": "C-1",
                     "parked": "runs/settlement-input-dst-C-1-s1.json"}
        assert h.vars["parked:C-1"].endswith("settlement-input-dst-C-1-s1.json")

    def test_chain_open_close_real_faces(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["claim"] = "C-1"
        _monkeypatch_gate(h)
        runner.op_dispatch({"claim": "C-1", "as": "dispatch_id"})
        d_open = runner.op_chain_open({"claim": "C-1",
                                       "dispatch_id": "{dispatch_id}",
                                       "action": "operator.observe"})
        assert d_open["chain_id"] == "rl-1"
        d_close = runner.op_chain_close({"chain_id": "{chain_id}",
                                         "terminal": "solved"})
        assert d_close == {"chain_id": "rl-1", "terminal": "solved"}
        assert h.vars["chain_id"] == "rl-1"

    def test_verdict_without_park_settles_nothing(self, tmp_path) -> None:
        """The sanctioned writer accepts a ruling with no parked
        assignment (the canonical gap) — the SETTLE is where it refuses
        (input missing). Real-face observation, pinned."""
        h, runner = _runner(tmp_path)
        d = runner.op_settler_rule({"claim": "C-404",
                                    "identity": "settler:dst-settler-session"})
        assert d["identity"] == "settler:dst-settler-session"
        d2 = runner.op_settle({"claim": "C-404"})
        assert d2["settled"] == [False]
        assert "missing" in d2["reasons"][0]

    def test_cli_run_mismatch_exits_1(self, tmp_path, capsys) -> None:
        """expect=red on a healthy program = verdict green -> exit 1 (the
        unexpected-verdict face the segment bar reads)."""
        p = tmp_path / "wrong.yaml"
        p.write_text(
            "schema: dst-scenario/1\nid: wrong\nkind: fault\n"
            "expect: red\nproperties: []\n"
            "ops:\n  - {op: advance_clock}\n", encoding="utf-8")
        import devkit.testsuites.dst_harness as dh
        real = dh.list_scenarios
        dh.list_scenarios = lambda directory=None: [load_scenario(p)]
        try:
            code = dh._cli_run(None, tmp_path / "root", None, False)
        finally:
            dh.list_scenarios = real
        assert code == 1
        assert '"verdict_class": "unexpected"' in capsys.readouterr().out

    def test_check_property_registry_exact(self, tmp_path) -> None:
        h = _harness(tmp_path)
        vs = h.check_property("settler-identity-100")
        assert vs == []  # nothing settled -> rate 1.0 by contract
        with pytest.raises(HarnessError, match="unknown property"):
            h.check_property("not-a-property")

    def test_duckdb_degrade_warns(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        warns: list[str] = []
        LivenessAudit(ws, warn_sink=warns.append)._settled_wire_rows()
        assert warns and "duckdb unavailable" in warns[0]
        assert "uv run --with duckdb" in warns[0]


def _base_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        "claims:\n  - {id: C-1, status: OPEN}\n", encoding="utf-8")
    return ws


def _append(ws: Path, family: str, row: dict) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from rlvr import consolidated_ledger
    consolidated_ledger.append(ws, family, row)


def _rule(h, claim: str = "C-1") -> dict:
    return h.runner.op_settler_rule({
        "claim": claim, "identity": "settler:dst-settler-session",
        "actions": [{"action_id": "s1", "credit": 0.5,
                     "evidence": ["evidence/x.bin"]}]})


class TestExactObservables3:
    """Fourth pass: CLI descriptions/defaults and the dispatch-transaction
    helper contract (the arg-parser and begin mutants)."""

    def test_arg_parser_descriptions(self, capsys) -> None:
        from devkit.testsuites.dst_harness import _arg_parser
        with pytest.raises(SystemExit):
            _arg_parser().parse_args(["--help"])
        out = capsys.readouterr().out
        assert "the DST scenario runner" in out
        assert "stub-judged" in out
        assert "replay seed" in out
        assert "keep the workspace" in out

    def test_arg_parser_defaults(self) -> None:
        from devkit.testsuites.dst_harness import _arg_parser
        args = _arg_parser().parse_args([])
        assert args.list is False
        assert args.run is None
        assert args.seed is None
        assert args.root is None
        assert args.keep is False

    def test_liveness_cli_description(self, capsys) -> None:
        from devkit.testsuites.liveness import _build_parser
        with pytest.raises(SystemExit):
            _build_parser().parse_args(["--help"])
        out = capsys.readouterr().out
        assert "post-run liveness audit" in out
        assert "identity 100%" in out

    def test_claims_store_begin_contract(self, tmp_path) -> None:
        h = _harness(tmp_path)
        _seed_claim(h)
        out = claims_store_begin(h.ws, "C-1", "w-stub")
        assert out["reason"] == "intent-open"
        rows = [json.loads(line) for line in
                (h.ws / "runs" / "dispatch-ledger.jsonl")
                .read_text(encoding="utf-8").splitlines() if line.strip()]
        assert rows[-1]["actor"] == "hook:worker_budget"
        assert rows[-1]["claim"] == "C-1"
        assert rows[-1]["state"] == "dispatched"
        assert rows[-1]["dispatch_id"] == out["dispatch_id"]


class TestExactKwargsPassThrough:
    """Fifth pass: each op's argument pass-through to the real face,
    asserted exactly (the kwarg/key mutant class)."""

    def test_closure_payload_exact(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        h.vars["agent:C-1"] = "w-9"
        seen = {}

        def capture(name, payload):
            seen["payload"] = payload
            return 0, "RL: x", ""
        h.run_hook = capture
        d = runner.op_closure({"claim": "C-1", "session_id": "s-fixed"})
        assert seen["payload"] == {
            "session_id": "s-fixed", "agent_id": "w-9",
            "stop_hook_active": False, "cwd": str(h.ws)}
        assert d == {"claim": "C-1", "rc": 0, "stdout": "RL: x"}

    def test_closure_default_session(self, tmp_path) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        seen = {}

        def capture(name, payload):
            seen["payload"] = payload
            return 0, "", ""
        h.run_hook = capture
        runner.op_closure({"claim": "C-1"})
        sid = seen["payload"]["session_id"]
        assert sid.startswith("s-") and len(sid) > 6
        assert seen["payload"]["agent_id"] == ""

    def test_settle_kwargs_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        h.clock.advance(3)
        seen = {}

        def fake_settle(ws, claim, *, step_id, **kw):
            seen["ws"] = str(ws)
            seen["claim"] = claim
            seen["step_id"] = step_id
            seen.update(kw)
            return {"settled": True, "reason": ""}
        import rlvr.settlement_gate as wire
        monkeypatch.setattr(wire, "settle", fake_settle)
        d = runner.op_settle({"claim": "C-1", "oracle_verdict": "pass",
                              "has_reproducible_evidence": True})
        assert seen["claim"] == "C-1"
        assert seen["step_id"] == "dst-C-1-s1"
        assert seen["oracle_verdict"] == "pass"
        assert seen["has_reproducible_evidence"] is True
        assert "now" in seen
        assert d["settled"] == [True]

    def test_park_kwargs_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        runner.op_worker_run({"claim": "C-1", "artifacts": [
            {"path": "evidence/x.bin", "body": "abc"}]})
        seen = {}

        def fake_park(ws, claim, step, artifacts, *, question=None,
                      verification=None, rules_path=None):
            seen["claim"] = claim
            seen["step"] = step
            seen["artifacts"] = artifacts
            return {"parked": True,
                    "path": "runs/settlement-input-dst-C-1-s1.json",
                    "reason": ""}
        import rlvr.settlement_gate as wire
        monkeypatch.setattr(wire, "park_input", fake_park)
        runner.op_park_settlement({"claim": "C-1"})
        assert seen == {"claim": "C-1", "step": "dst-C-1-s1",
                        "artifacts": ["evidence/x.bin"]}

    def test_settler_rule_doc_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        seen = {}

        def fake_load(ws, step):
            return {"review_id": "rv-7"} if step == "dst-C-1-s1" else None

        def fake_write(ws, step, doc):
            seen["claim"] = doc["claim"]
            seen["step"] = step
            seen["doc"] = doc
        import rlvr.settlement_gate as wire
        monkeypatch.setattr(wire, "load_input", fake_load)
        monkeypatch.setattr(wire, "write_sealed_verdict", fake_write)
        h.vars["artifacts:C-1"] = json.dumps(["evidence/a.bin"])
        h.scenario = dataclasses.replace(
            h.scenario, faults={"settler_identity": "worker",
                                "credit_override": 0.7})
        d = runner.op_settler_rule({"claim": "C-1"})
        assert d == {"claim": "C-1", "identity": "w-stub",
                     "trajectory_credit": 0.7, "actions": [
                         {"action_id": "step-1", "credit": 0.7,
                          "evidence": ["evidence/a.bin"]}]}
        assert seen["doc"] == {"schema": "settlement-verdict/1",
                               "claim": "C-1", "step_id": "dst-C-1-s1",
                               "identity": "w-stub",
                               "actions": [
                                   {"action_id": "dst-C-1-s1",
                                    "credit": 0.7,
                                    "evidence": ["evidence/a.bin"]}],
                               "trajectory_credit": 0.7}
        assert h.vars["verdict:C-1"].endswith("settlement-verdict-dst-C-1-s1.json")

    def test_chain_open_kwargs_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        h.vars["claim"] = "C-1"
        h.vars["dispatch_id"] = "d-8"
        h.vars["agent:C-1"] = "w-3"
        seen = {}

        def fake_open(ws, **kw):
            seen.update(kw)
            return {"appended": True, "chain_id": "rl-9", "reason": None}
        import rlvr.rollout_chain as rc
        monkeypatch.setattr(rc, "open", fake_open)
        d = runner.op_chain_open({"claim": "C-1",
                                  "dispatch_id": "{dispatch_id}",
                                  "action": "operator.trace",
                                  "family": "web",
                                  "params": {"k": "v"},
                                  "as": "chain_id"})
        assert seen == {"claim": "C-1", "method_family": "web",
                        "action": "operator.trace", "params": {"k": "v"},
                        "dispatch_id": "d-8", "agent": "w-3",
                        "plan": None, "ts": "2026-12-25T00:00:00Z"}
        assert d == {"chain_id": "rl-9", "claim": "C-1"}
        assert h.vars["chain_id"] == "rl-9"

    def test_chain_close_kwargs_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        h.vars["chain_id"] = "rl-5"
        seen = {}

        def fake_close(ws, cid, terminal, **kw):
            seen.update(cid=cid, terminal=terminal, **kw)
            return True
        import rlvr.rollout_chain as rc
        monkeypatch.setattr(rc, "close", fake_close)
        d = runner.op_chain_close({"chain_id": "{chain_id}",
                                   "terminal": "failed"})
        assert seen == {"cid": "rl-5", "terminal": "failed",
                        "ts": "2026-12-25T00:00:00Z"}
        assert d == {"chain_id": "rl-5", "terminal": "failed"}

    def test_posterior_kwargs_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        h.vars["claim"] = "C-1"
        h.vars["dispatch_id"] = "d-2"
        seen = {}

        def fake_row(self, **kw):
            seen["bank_ws"] = self.ws
            seen.update(kw)
            return {"appended": True, "reason": None, "credit": 0.3}
        import rlvr.posterior_bank as ss
        monkeypatch.setattr(ss.PosteriorBank, "append_store_row", fake_row)
        d = runner.op_posterior_update({"claim": "C-1", "credit": 0.3,
                                        "status": "settled",
                                        "family": "osint"})
        assert seen == {"bank_ws": h.ws, "method_family": "osint",
                        "status": "settled", "credit": 0.3,
                        "claim": "C-1", "dispatch_id": "d-2",
                        "ts": "2026-12-25T00:00:00Z"}
        assert d == {"claim": "C-1", "credit": 0.3}

    def test_transition_kwargs_exact(self, tmp_path,
                                     monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        h.vars["claim"] = "C-1"
        seen = {}
        res = type("R", (), {"ok": True, "reason": ""})()

        def fake_apply(ws, claim, event, actor, **kw):
            seen.update(ws=str(ws), claim=claim, event=event,
                        actor=actor, **kw)
            return res
        import claims_store
        monkeypatch.setattr(claims_store, "apply", fake_apply)
        d = runner.op_transition({"claim": "C-1", "event": "settle_refuted",
                                  "evidence": "e1",
                                  "verification": "runs/rt.md"})
        assert seen == {"ws": str(h.ws), "claim": "C-1",
                        "event": "settle_refuted", "actor": "harness:dst",
                        "evidence": "e1", "verification": "runs/rt.md",
                        "verification_ts": None}
        assert d == {"claim": "C-1", "event": "settle_refuted"}

    def test_sample_dts_call_exact(self, tmp_path, monkeypatch) -> None:
        h, runner = _runner(tmp_path)
        _seed_claim(h)
        seen = {}

        def fake_select(ws, anchor, family):
            seen.update(ws=ws, anchor=anchor, family=family)
            return {"chosen": "C-1",
                    "sampler": {"mode": "cold-rotation"}}
        from rlvr import dispatch_selection as ds
        monkeypatch.setattr(ds, "select_claims", fake_select)
        d = runner.op_sample({"as": "claim"})
        assert seen["ws"] == h.ws
        assert isinstance(seen["anchor"], str) and seen["anchor"]
        assert seen["family"] == "static_recovery"
        assert d == {"sampled": "C-1", "sampler": "dts",
                     "mode": "cold-rotation"}
        assert h.sample_log == ["C-1"]

    def test_liveness_cli_warns_via_canonical_face(self, tmp_path,
                                                   capsys) -> None:
        """The CLI degradation warn rides the canonical kunglao_log
        face — no raw stderr prints)."""
        import devkit.testsuites.liveness as lv
        from devkit.testsuites.liveness import main as lm
        ws = _base_ws(tmp_path)
        assert lm(['--ws', str(ws)]) == 1
        # the 406 contract pinned at the source level: the CLI warns
        # via kunglao_log, never a raw stderr print
        source = Path(lv.__file__).read_text(encoding="utf-8")
        assert "file=sys.stderr" not in source


class TestExactObservables4:
    """Sixth pass: artifact_paths contract, the begin helper's family
    stamp, and the promotion invariant's id resolution."""

    def test_artifact_paths_var_and_fallback(self, tmp_path) -> None:
        h = _harness(tmp_path)
        h.vars["artifacts:C-1"] = json.dumps(["a", "b"])
        assert h.artifact_paths("C-1") == ["a", "b"]
        h.vars["artifacts:C-2"] = "not-json{"
        assert h.artifact_paths("C-2") == []
        assert h.artifact_paths("C-none") == []

    def test_artifact_paths_trace_fallback(self, tmp_path) -> None:
        h = _harness(tmp_path)
        h.trace.append(type("T", (), {
            "op": "worker_run", "ok": True,
            "detail": {"claim": "C-9", "artifacts": ["e/z"]}})())
        assert h.artifact_paths("C-9") == ["e/z"]

    def test_begin_journal_records_agent(self, tmp_path) -> None:
        h = _harness(tmp_path)
        _seed_claim(h)
        out = claims_store_begin(h.ws, "C-1", "w-7")
        assert out["ok"] is True
        assert out["dispatch_id"]
        ledger = [json.loads(x) for x in
                  (h.ws / "runs" / "dispatch-ledger.jsonl")
                  .read_text(encoding="utf-8").splitlines() if x.strip()]
        assert ledger[-1]["dispatch_id"] == out["dispatch_id"]
        assert ledger[-1]["state"] == "dispatched"

    def test_promotion_invariant_ignores_non_pass(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        (ws / "claim-register.yaml").write_text(
            "claims:\n"
            "  - {id: C-1, status: NEGATIVE}\n"
            "  - {id: C-2, status: PROVEN}\n", encoding="utf-8")
        vs = InvariantSet().check_one(ws, "promotion-traceable")
        assert len(vs) == 1
        assert vs[0].subject == "claim:C-2"

    def test_promotion_reads_claim_id_frontmatter(self, tmp_path) -> None:
        ws = _base_ws(tmp_path)
        (ws / "claim-register.yaml").write_text(
            "claims:\n  - {id: C-1, status: VERIFIED}\n",
            encoding="utf-8")
        facts = ws / "facts"
        facts.mkdir()
        (facts / "F009.md").write_text(
            "---\nid: F009-fact\nclaim_id: C-1\nstatus: VERIFIED\n---\n",
            encoding="utf-8")
        assert InvariantSet().check_one(ws, "promotion-traceable") == []
        (facts / "broken.md").write_text("not frontmatter",
                                         encoding="utf-8")
        assert InvariantSet().check_one(ws, "promotion-traceable") == []


class TestLivenessPreamble:
    """The liveness module's canonical-warn preamble (the 406 face):
    scripts/ on sys.path + the warn face IS kunglao_log.warn."""

    def test_warn_is_kunglao_log_warn(self) -> None:
        import kunglao_log
        import devkit.testsuites.liveness as lv
        assert lv.warn is kunglao_log.warn

    def test_scripts_on_path_for_warn_face(self) -> None:
        import devkit.testsuites.liveness as lv
        assert lv.warn("devkit.testsuites.liveness", "probe") in (None, True)

    def test_no_raw_stderr_print_in_module(self, tmp_path) -> None:
        import devkit.testsuites.liveness as lv
        source = Path(lv.__file__).read_text(encoding="utf-8")
        assert "file=sys.stderr" not in source
        assert "print(f" not in source


class TestExactObservables5:
    """Seventh pass: equivalence-class pins for the surviving mutant
    families (settled_ts exclusion, the type-key fallback, the beta
    branch, the ops-shape refusal)."""

    def test_idempotent_differs_only_in_settled_ts(self, tmp_path) -> None:
        """Two amendment blocks differing ONLY in settled_ts are the SAME
        settlement replayed (the core compare excludes settled_ts)."""
        ws = _base_ws(tmp_path)
        row = {"schema": "rollout-ledger/1", "ts": "2026-12-25T00:00:00Z",
               "rollout_id": "round_credit/C-1", "reward": 0.5,
               "settlement": {"reward": 0.5, "band": "TRAJECTORY",
                              "rule_id": "r1", "evidence_refs": [],
                              "settled_ts": "2026-12-25T00:00:00Z"}}
        _append(ws, "settlement", dict(row))
        later = dict(row)
        later["settlement"] = dict(base := row["settlement"],
                                   settled_ts="2026-12-26T00:00:00Z")
        _append(ws, "settlement", later)
        vs = InvariantSet().check_one(ws, "settlement-idempotent")
        assert vs and "replay through an un-deduped entrance" in vs[0].reason

    def test_decision_receipt_type_key_fallback(self, tmp_path) -> None:
        """A plan step carrying `type` (not `action`) resolves through
        the fallback key."""
        ws = _base_ws(tmp_path)
        _append(ws, "chains", {
            "schema": "rollout-chain/1", "ts": "2026-12-25T00:00:00Z",
            "chain_id": "rl-7", "status": "open", "claim": "C-1",
            "family": "static_recovery", "action": "operator.observe",
            "dispatch_id": "d1", "agent": "w-stub",
            "plan": [{"type": "operator.trace"}]})
        assert InvariantSet().check_one(ws, "decision-receipt-typed") == []

    def test_alpha_beta_direction_pinned(self, tmp_path) -> None:
        """Beta must equal 1 + failed observations (the beta branch of
        the reconciliation, not just alpha)."""
        ws = _base_ws(tmp_path)
        (ws / "runs" / "posteriors.yaml").write_text(
            "cases:\n  case-4:\n    alpha: 1.0\n    beta: 4.0\n",
            encoding="utf-8")
        _append(ws, "experience", {
            "schema": "case-observation/1", "ts": "2026-12-25T00:00:00Z",
            "case_id": "case-4", "claim_id": "C-1", "passed": False})
        vs = InvariantSet().check_one(ws, "posterior-monotone")
        assert any("beta 4.0 != 1 + 1 failed" in v.reason for v in vs)

    def test_scenario_ops_shape_refusals(self, tmp_path) -> None:
        """Loader refusals: ops not a list / empty program."""
        p = tmp_path / "s.yaml"
        p.write_text(
            "schema: dst-scenario/1\nid: x\nkind: fault\nexpect: red\n"
            "ops: notalist\n", encoding="utf-8")
        with pytest.raises(ScenarioError):
            load_scenario(p)
        p.write_text(
            "schema: dst-scenario/1\nid: x\nkind: fault\nexpect: red\n"
            "ops: []\n", encoding="utf-8")
        with pytest.raises(ScenarioError, match="empty op program"):
            load_scenario(p)

    def test_scenario_missing_file_refuses(self, tmp_path) -> None:
        with pytest.raises(ScenarioError, match="unreadable"):
            load_scenario(tmp_path / "nope.yaml")
