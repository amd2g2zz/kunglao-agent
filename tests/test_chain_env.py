# -*- coding: utf-8 -*-
"""tests/test_chain_env.py — the synchronous ChainEnvironment (#1303).

One ``run_chain`` call = the whole inner loop: ROLLOUT -> VERIFY ->
SETTLE per step (multi-step chains loop until the claim is terminal or
the step cap), a single reward back (the settled steps' mean), and ONE
q-cell-obs row per step through ``observe_step_reward``. A REFUTED
verification still prices the step (the settle face prices failures
too) and mints the terminal register state through ``claims_store.apply``.

Roles execute through an INJECTED runner — the mock writes the
production contract artifacts (worker artifacts, the redteam verdict
record, the settler ruling through the sanctioned writer) and returns
deterministic session ids; no live LLM anywhere.
"""
from __future__ import annotations

import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import q_cells  # noqa: E402

CHAIN_ENV = SCRIPTS / "rlvr" / "chain_env.py"
GATE = SCRIPTS / "rlvr" / "settlement_gate.py"


def _bare_ws(tmp_path):
    """A production-shaped workspace: stamped, one OPEN claim, loop armed."""
    import _rl_e2e
    return _rl_e2e.build_workspace(tmp_path, seed=0, n_claims=1)


def _register_status(ws, claim):
    doc = yaml.safe_load((ws / "claim-register.yaml").read_text(
        encoding="utf-8")) or {}
    for row in (doc.get("claims") or []):
        if isinstance(row, dict) and str(row.get("id") or "") == claim:
            return str(row.get("status") or "").upper()
    return ""


def _exp_rows(ws):
    """The settled step-reward rows (one per priced step) — dispatch
    observation rows share the schema but carry no step_reward kind."""
    return [r for r in cl.read(ws, "experience")
            if str(r.get("schema") or "") == q_cells.OBS_SCHEMA
            and str(r.get("credit_kind") or "")
            == q_cells.CREDIT_KIND_STEP_REWARD]


def _sha(p):
    return sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------- the runner

class MockRunner:
    """The injected runner: records role order, writes the production
    contract artifacts, returns a deterministic session id."""

    def __init__(self, *, session="sess-1", verdicts=("CONFIRMED",),
                 credit=0.8, cost_tokens=1000.0, cost_seconds=1.0,
                 fail_roles=(), skip_verdict_steps=()):
        self.session = session
        self.verdicts = tuple(verdicts)
        self.skip_verdict_steps = set(skip_verdict_steps)
        self.credit = credit
        self.cost_tokens = cost_tokens
        self.cost_seconds = cost_seconds
        self.fail_roles = tuple(fail_roles)
        self.calls = []

    def run(self, *, prompt=None, role="", claim="", family="",
            workspace=None, step_id="", timeout_s=600):
        del prompt, family, timeout_s
        self.calls.append(role)
        ws = Path(workspace)
        if role in self.fail_roles:
            return {"ok": False, "rc": 1, "session_id": self.session,
                    "result_text": "boom",
                    "cost_tokens": self.cost_tokens,
                    "cost_seconds": self.cost_seconds, "timed_out": False}
        if role == "worker":
            art = ws / "evidence" / f"step-{step_id}.bin"
            art.parent.mkdir(parents=True, exist_ok=True)
            art.write_bytes(f"payload-{step_id}".encode("utf-8"))
            (ws / "runs").mkdir(exist_ok=True)
            (ws / "runs" / f"worker-status-{claim}.md").write_text(
                f"# worker status\n- claim: {claim}\nstatus: done\n",
                encoding="utf-8")
        elif role == "redteam":
            n = len([c for c in self.calls if c == "redteam"]) - 1
            word = self.verdicts[min(n, len(self.verdicts) - 1)]
            (ws / "runs").mkdir(exist_ok=True)
            (ws / "runs" / f"verify-redteam-{claim}.md").write_text(
                f"verdict: {word}\nclaim: {claim}\n", encoding="utf-8")
        elif role == "settler":
            n = len([c for c in self.calls if c == "settler"]) - 1
            if n not in self.skip_verdict_steps:
                self._write_verdict(ws, claim, step_id, n)
        return {"ok": True, "rc": 0, "session_id": self.session,
                "result_text": "done", "cost_tokens": self.cost_tokens,
                "cost_seconds": self.cost_seconds, "timed_out": False}

    def _write_verdict(self, ws, claim, step_id, n=0):
        from rlvr import settlement_gate as gate
        from rlvr import settlement_scorer as scorer
        verdict = {
            "schema": scorer.VERDICT_SCHEMA,
            "identity": f"settler:{self.session}",
            "claim": claim,
            "step_id": step_id,
            "question": "",
            "actions": [
                {"action_id": step_id, "credit": self.credit,
                 "evidence": [f"evidence/step-{step_id}.bin"]}],
            "trajectory_credit": self.credit,
        }
        gate.write_sealed_verdict(ws, step_id, verdict)


def _action(claim="C-001", family="static-symbolic"):
    return {"action": "run_chain", "claim": claim, "family": family,
            "tier": 1}


# ------------------------------------------------- 1. the inner state machine

class TestInnerStateMachine:
    def test_one_run_chain_executes_roles_in_order(self, tmp_path):
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner()
        out = chain_env.ChainEnvironment(ws).run_chain(_action(), runner)
        assert runner.calls == ["worker", "redteam", "settler"], runner.calls
        assert out["terminal"] in ("solved", "failed"), out
        assert out["steps"], out

    def test_multi_step_chain_loops_until_terminal(self, tmp_path):
        # step 1 settles nothing (the settler writes no ruling -> the
        # settle refuses, no mint) -> the loop runs step 2, whose
        # REFUTED verdict mints the terminal through claims_store.apply
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner(verdicts=("REFUTED",),
                            skip_verdict_steps={0})
        out = chain_env.ChainEnvironment(ws, max_steps=3).run_chain(
            _action(), runner)
        assert runner.calls == ["worker", "redteam", "settler"] * 2, \
            runner.calls
        assert out["terminal"] == "failed", out

    def test_state_and_terminal_crash_recovery_faces(self, tmp_path):
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        env = chain_env.ChainEnvironment(ws)
        state = env.state()
        assert isinstance(state, dict)
        assert state["claims"] == ["C-001"]  # the open claim is work
        assert env.terminal(state) is False
        runner = MockRunner()
        out = env.run_chain(_action(), runner)
        assert out["terminal"] in ("solved", "failed")
        state = env.state()
        assert state["claims"] == []  # the mint turned the claim terminal
        assert env.terminal(state) is True  # the chain closed

    def test_open_chain_reads_not_terminal(self, tmp_path):
        # the cap hits before the claim turns terminal: the chain stays
        # OPEN and the crash-recovery face says so
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env as chain_env_mod
        env = chain_env_mod.ChainEnvironment(ws, max_steps=1)
        runner = MockRunner(verdicts=("REFUTED",), skip_verdict_steps={0})
        out = env.run_chain(_action(), runner)
        assert out["terminal"] is None, out
        assert env.terminal(env.state()) is False


# ------------------------------------------------------ 2. the single reward

class TestSingleReward:
    def test_reward_is_the_steps_mean(self, tmp_path):
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner(credit=0.8)
        out = chain_env.ChainEnvironment(ws).run_chain(_action(), runner)
        rs = [s["r_step"] for s in out["steps"]]
        assert rs and abs(out["reward"] - sum(rs) / len(rs)) < 1e-9

    def test_one_q_cell_obs_row_per_priced_step(self, tmp_path):
        # one settled step -> exactly one step-reward row; the loop
        # stops at the terminal the settle minted
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner(verdicts=("REFUTED",))
        out = chain_env.ChainEnvironment(ws, max_steps=2).run_chain(
            _action(), runner)
        rows = _exp_rows(ws)
        assert len(rows) == len(out["steps"]) == 1, (len(rows), out)
        assert all(str(r.get("credit_kind") or "")
                   == q_cells.CREDIT_KIND_STEP_REWARD for r in rows)

    def test_refuted_verdict_still_prices_step_credit(self, tmp_path):
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner(verdicts=("REFUTED",), credit=0.2)
        out = chain_env.ChainEnvironment(ws).run_chain(_action(), runner)
        rows = _exp_rows(ws)
        assert len(rows) == 1, rows
        assert rows[0]["claim"] == "C-001"
        # the register mints the terminal state through claims_store.apply
        assert _register_status(ws, "C-001") == "REFUTED"
        assert out["terminal"] == "failed"


# ------------------------------------------------ 3. the eager policy face

class TestEagerPolicyFace:
    def test_chain_env_imports_the_policy_eagerly(self):
        # the wiring pin: the environment consumes Policy.sample /
        # method_decision through the EAGER module face (the lazy
        # in-function seam entry is retired with this segment)
        src = CHAIN_ENV.read_text(encoding="utf-8")
        assert "from rlvr.policy import Policy, method_decision" in src, src
        allowlist = json.loads((ROOT / "devkit" / "wiring-allowlist.json")
                               .read_text(encoding="utf-8"))
        syms = [e.get("symbol") for e in allowlist.get("entries", ())]
        assert not any("method_decision" in str(s) for s in syms), syms

    def test_draw_receipt_rides_the_dispatch_record(self, tmp_path):
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner()
        out = chain_env.ChainEnvironment(ws).run_chain(_action(), runner)
        # the draw receipt (method_decision projection) rode the chain:
        # the arm key of every settled step carries the chain's family
        assert out["dispatch"]["actual_method_family"] == "static-symbolic"
        for step in out["steps"]:
            assert step["arm_key"].startswith("static-symbolic|"), step


# ---------------------------------------------------- 4. failure containment

class TestFailureContainment:
    def test_worker_failure_prices_the_step_failed(self, tmp_path):
        # a raising runner act is ONE canonical warn inside the cage —
        # never a raise into the host path — and the chain prices failed
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner(fail_roles=("worker",))
        out = chain_env.ChainEnvironment(ws).run_chain(_action(), runner)
        assert out["terminal"] == "failed", out
        assert out["steps"] == [], out

    def test_worker_failure_never_settles(self, tmp_path):
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        runner = MockRunner(fail_roles=("worker",))
        chain_env.ChainEnvironment(ws).run_chain(_action(), runner)
        assert not (Path(ws) / "runs" / "verify-redteam-C-001.md").is_file()
        assert _register_status(ws, "C-001") in ("OPEN", "IN_PROGRESS",
                                                 "")


class TestAbortUnwindsDispatchJournal:
    """A failed role act unwinds the dispatch transaction through the
    reject face (``claims_store.abort_dispatch``) — the journal is
    cleared, so a same-process re-dispatch is never refused as
    ``intent-in-flight``."""

    @pytest.mark.parametrize("role", ["worker", "redteam", "settler"])
    def test_role_failure_clears_journal_and_allows_redispatch(
            self, tmp_path, role):
        import claims_store
        from rlvr import chain_env
        ws = _bare_ws(tmp_path)
        out = chain_env.ChainEnvironment(ws, max_steps=1).run_chain(
            _action(), MockRunner(fail_roles=(role,)))
        assert out["terminal"] == "failed", out
        assert out["steps"] == [], out
        assert claims_store._journal_load(ws) is None
        assert _register_status(ws, "C-001") == "OPEN"
        intent = claims_store.begin_dispatch(
            ws, "C-001", actor="test-redispatch", tier=1,
            prompt="redispatch", method_family="static-symbolic")
        assert intent.ok, intent
        assert intent.reason != "intent-in-flight", intent
        assert claims_store.commit_dispatch(ws, "C-001").ok

    @pytest.mark.parametrize("role", ["worker", "redteam", "settler"])
    def test_abort_then_resume_prices_the_step_once(self, tmp_path, role):
        from rlvr import chain_env
        ws = _bare_ws(tmp_path)
        failed = chain_env.ChainEnvironment(ws, max_steps=1).run_chain(
            _action(), MockRunner(fail_roles=(role,)))
        assert failed["terminal"] == "failed", failed
        assert failed["steps"] == [], failed
        assert _exp_rows(ws) == []
        resumed = chain_env.ChainEnvironment(ws, max_steps=2).run_chain(
            _action(), MockRunner(verdicts=("CONFIRMED",)))
        assert resumed["terminal"] == "solved", resumed
        assert len(resumed["steps"]) == 1, resumed
        assert len(_exp_rows(ws)) == 1, _exp_rows(ws)


# ------------------------------------ 5. the runner protocol + backends

class TestRunnerBackends:
    def test_production_binding_is_the_cc_dispatch_adapter(self):
        """The architecture pin: the PRODUCTION runner binding is the CC
        Agent-tool dispatch adapter (kunglao-worker subagent) — NOT the
        claude -p headless spawn. The spawn class stays as the
        bench/eval backend; ChainEnvironment carries no spawn path."""
        from rlvr.agent_runner import (CCDispatchRunner, RunnerProtocol)
        import inspect
        src = inspect.getsource(CCDispatchRunner)
        assert "claude" not in src, "the CC adapter must not spawn"
        assert "claims_store" in src, "the adapter rides the dispatch txn"
        assert "claude" not in CHAIN_ENV.read_text(encoding="utf-8") or \
            "the eval/bench" in CHAIN_ENV.read_text(encoding="utf-8")
        # both backends satisfy the protocol
        from rlvr.agent_runner import AgentRunner
        assert isinstance(AgentRunner(), RunnerProtocol)
        assert isinstance(CCDispatchRunner(), RunnerProtocol)

    def test_runner_is_injected_not_hardwired(self, tmp_path):
        # run_chain's runner parameter is REQUIRED — no implicit backend
        ws = _bare_ws(tmp_path)
        from rlvr import chain_env
        import pytest
        with pytest.raises(TypeError):
            chain_env.ChainEnvironment(ws).run_chain(_action())


# --------------------------------- 6. the real-scenario integration pin

class TestRealDispatchIntegration:
    """THE whole-RL-holds pin (owner directive): the production binding
    (CCDispatchRunner) drives the REAL dispatch chain — claims_store
    txn + launch stash + the q-cell dispatch observation, the same
    faces worker_budget_sinks drives at the ALLOW tail — then the
    settle face prices the step and the posterior MOVES. The model
    boundary (the kunglao-worker session's own analysis) is the one
    face outside this test; its artifact contract is covered by the
    e2e/llm_faces suite."""

    def test_full_loop_through_the_cc_dispatch_face(self, tmp_path):
        from rlvr.agent_runner import CCDispatchRunner
        from rlvr import chain_env as chain_env_mod
        from rlvr import consolidated_ledger as cl

        ws = _bare_ws(tmp_path)
        sig_before = q_cells.scenario_signature(ws)
        store = q_cells.JSONLQStore(ws)
        fold_before = q_cells.cell_posterior(
            q_cells.fold(store, gamma=1.0), sig_before,
            "static-symbolic", arm_key="static-symbolic"
            "|facts_snapshot|none|1")
        assert fold_before == (1.0, 1.0)  # the day-one prior

        # 1. the environment runs the chain with the PRODUCTION binding
        env = chain_env_mod.ChainEnvironment(ws, max_steps=1)
        runner = CCDispatchRunner()
        out = env.run_chain(_action(), runner)
        # the synchronous pass ends with the handoff pending: the roles
        # are carried by the CC host session (the model boundary), so
        # the chain stays OPEN until the host's artifacts land
        assert out["terminal"] is None, out

        # 2. the REAL dispatch faces fired: register IN_PROGRESS, the
        #    launch stash parked, the q-cell dispatch row appended
        assert _register_status(ws, "C-001") == "IN_PROGRESS"
        assert (ws / "runs" / "dispatch-launch-C-001.json").is_file()
        dispatch_rows = [r for r in cl.read(ws, "experience")
                         if r.get("source") == "dispatch"
                         and str(r.get("claim") or "") == "C-001"]
        assert dispatch_rows, "the envelope-declaration row never landed"

        # 3. the worker session's artifact contract (the model
        #    boundary — what the real worker would have written)
        art = ws / "evidence" / "round-C-001.bin"
        art.write_bytes(b"synthetic bounded evidence")
        gate = __import__("rlvr.settlement_gate", fromlist=["gate"])
        parked = gate.park_input(ws, "C-001", out["chain_id"] + "-s1",
                                 ["evidence/round-C-001.bin"])
        assert parked["parked"], parked
        gate.record_settler_launch(ws, "C-001", "e2e-settler-sess",
                                   step_id=out["chain_id"] + "-s1")
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: CONFIRMED\nclaim: C-001\n", encoding="utf-8")
        gate.write_sealed_verdict(ws, out["chain_id"] + "-s1", {
            "schema": "settlement-verdict/1",
            "identity": "settler:e2e-settler-sess", "claim": "C-001",
            "step_id": out["chain_id"] + "-s1",
            "actions": [{"action_id": out["chain_id"] + "-s1",
                         "credit": 0.8,
                         "evidence": ["evidence/round-C-001.bin"]}],
            "trajectory_credit": 0.8})
        res = gate.settle(ws, "C-001", step_id=out["chain_id"] + "-s1",
                          oracle_verdict="pass",
                          family="static-symbolic", tier=1)
        assert res["settled"] is True, res
        assert res.get("steps") and res["steps"][0]["appended"], res

        # 4. THE POSTERIOR MOVED: one q-cell step-reward row on the
        #    dispatch's arm and the cell mass grew past the day-one prior
        step_rows = [r for r in cl.read(ws, "experience")
                     if str(r.get("credit_kind") or "")
                     == q_cells.CREDIT_KIND_STEP_REWARD]
        assert len(step_rows) == 1, step_rows
        assert step_rows[0]["dispatch_id"] == out["chain_id"] + "-s1"
        fold_after = q_cells.cell_posterior(
            q_cells.fold(q_cells.JSONLQStore(ws), gamma=1.0), sig_before,
            "static-symbolic", arm_key="static-symbolic"
            "|facts_snapshot|none|1")
        total_before = fold_before[0] + fold_before[1]
        total_after = fold_after[0] + fold_after[1]
        assert total_after > total_before, (fold_before, fold_after)

        # 5. the register minted through claims_store (the real edge)
        assert _register_status(ws, "C-001") == "PROVEN"
