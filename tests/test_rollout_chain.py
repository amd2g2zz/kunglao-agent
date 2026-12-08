# -*- coding: utf-8 -*-
"""tests/test_rollout_chain.py — the rollout chain registry (Card B).

One subagent session = one rollout chain. The chain id is the display
and drill-down key everywhere: opened at the dispatch ALLOW tail, a
step line appended at SubagentStop, the terminal back-filled at the
settle pass. The chain row is an INDEX over durable rows (the N0
doctrine): step ids and the settled credit are REFERENCED, never
copied.

Fixtures are real rows through public faces only: the dispatch wire
drives the real hook helper, the stop wire drives the real round
closure, the settle wire drives the real settle CLI. No mocks of the
faces under test.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import incremental_reward as ir  # noqa: E402
from rlvr import ledger as rl  # noqa: E402
from rlvr import rollout_chain as rc  # noqa: E402

import claims_store  # noqa: E402
import round_closure  # noqa: E402
import settle_round_credit  # noqa: E402
import worker_budget_sinks  # noqa: E402
from _factories import write_hook_state  # noqa: E402
import _rl_e2e  # noqa: E402


def _envelope_prompt(claim: str, family: str = "static-symbolic",
                     action: str = "dispatch") -> str:
    """A full v1 dispatch envelope (the shape the hooks parse)."""
    payload = {"kunglao_dispatch": {
        "version": 1, "claim": claim, "tier": 1, "tools": ["Bash"],
        "method_family": family, "action_type": action}}
    return ("# dispatch\n\n```json\n"
            + json.dumps({"kunglao_dispatch": payload["kunglao_dispatch"]})
            + "\n```\n")


def _bare_ws(tmp_path: Path) -> Path:
    """The production-shaped workspace (the e2e builder: stamped,
    anchored, ready to dispatch) with ONE OPEN claim."""
    return _rl_e2e.build_workspace(tmp_path, seed=0, n_claims=1)


def _register(ws: Path, claims: list[dict]) -> None:
    with (ws / "claim-register.yaml").open("w", encoding="utf-8") as fh:
        yaml.safe_dump({"claims": claims}, fh, allow_unicode=True)


def _dispatch(ws: Path, claim: str, family: str = "static-symbolic",
              dispatch_id: str | None = None) -> str:
    """The real dispatch transaction (journal + launch stash carrying the
    dispatch id + register flip) and the chain it opens through the real
    hook helper."""
    intent = claims_store.begin_dispatch(
        ws, claim, actor="chain-test", tier=1,
        prompt=_envelope_prompt(claim, family), method_family=family,
        branch_budget={"wall_s": 600, "retries": 1})
    assert intent.ok, intent.rejections if intent.ok else intent.reason
    commit = claims_store.commit_dispatch(ws, claim)
    assert commit.ok, commit.reason
    did = assert_ok_dispatch(ws, claim, family, did=str(commit.journal_id))
    return did


def assert_ok_dispatch(ws, claim, family, did):
    out = worker_budget_sinks._qcell_record_dispatch(
        {"workspace": str(ws)}, _envelope_prompt(claim, family),
        claim, "kunglao-worker", dispatch_id=did)
    assert out is True
    return did


# ------------------------------------------------------- the mint (open)

class TestOpenMints:
    def test_open_mints_monotonic_ids_off_the_ledger_count(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        first = rc.open(ws, claim="C-001", method_family="static-symbolic",
                        action="dispatch", params={"tier": 1},
                        dispatch_id="d-1", agent="kunglao-worker")
        second = rc.open(ws, claim="C-002", method_family="strings-first",
                         action="dispatch", params=None,
                         dispatch_id="d-2", agent="kunglao-worker")

        # Assert
        assert first == {"appended": True, "chain_id": "rl-1",
                         "reason": None}
        assert second == {"appended": True, "chain_id": "rl-2",
                          "reason": None}
        rows = cl.read(ws, "chains")
        assert [r["chain_id"] for r in rows] == ["rl-1", "rl-2"]
        assert all(r["schema"] == "rollout-chain/1" for r in rows)
        assert all(r["status"] == "open" for r in rows)

    def test_open_row_is_the_index_row(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        out = rc.open(ws, claim="C-001", method_family="aes-kdf",
                      action="probe", params={"mode": "byte-exact"},
                      dispatch_id="d-9", agent="kunglao-worker",
                      plan=["probe", "derive", "verify"])

        # Assert
        assert out["appended"] is True
        (row,) = cl.read(ws, "chains")
        assert row["claim"] == "C-001"
        assert row["family"] == "aes-kdf"
        assert row["action"] == "probe"
        assert row["params_effective"] == {"mode": "byte-exact"}
        assert row["dispatch_id"] == "d-9"
        assert row["agent"] == "kunglao-worker"
        assert row["status"] == "open"
        assert row["plan"] == ["probe", "derive", "verify"]
        assert row["ts"].endswith("Z")

    def test_open_refuses_an_empty_required_field(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        out = rc.open(ws, claim="  ", method_family="aes-kdf",
                      action="dispatch", params=None,
                      dispatch_id="d-1", agent="kunglao-worker")

        # Assert
        assert out["appended"] is False
        assert out["chain_id"] is None
        assert cl.read(ws, "chains") == []

    def test_second_open_for_one_dispatch_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")

        # Act
        again = rc.open(ws, claim="C-001", method_family="aes-kdf",
                        action="dispatch", params=None,
                        dispatch_id="d-1", agent="kunglao-worker")

        # Assert
        assert again == {"appended": False, "chain_id": "rl-1",
                         "reason": "duplicate-dispatch"}
        assert len(cl.read(ws, "chains")) == 1

    def test_liveness_reports_the_chain_stamp_on_a_bare_workspace(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        live = cl.liveness(ws)

        # Assert
        assert live["chains:rollout-chain/1"] == 0


# -------------------------------------------------------- the step line

class TestAppendStep:
    def test_append_step_references_the_settled_step_row(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")
        from rlvr import step_ledger as sl
        row = sl.build_step_grain_row(
            session_id="s-1", claim_ref="C-001", step_id="st-1",
            call_ids=["h1", "h2"], first_ts="2026-12-01T00:00:00Z",
            last_ts="2026-12-01T00:01:00Z", duration_ms=60.0,
            ts="2026-12-01T00:02:00Z", agent_id=None)
        assert sl.record_step_grain(ws, row) is not None

        # Act
        ok = rc.append_step(ws, "rl-1", {"step_id": "st-1"})

        # Assert
        assert ok is True
        view = rc.chains(ws)[0]
        assert view["steps"] == ["st-1"]
        lines = [r for r in cl.read(ws, "chains") if r["status"] == "step"]
        (line,) = lines
        assert line["chain_id"] == "rl-1"
        assert line["step_id"] == "st-1"
        assert "conclusion" not in line and "call_ids" not in line, \
            "the step line is a reference, never a content copy"

    def test_append_step_to_an_unknown_chain_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        ok = rc.append_step(ws, "rl-404", {"step_id": "st-1"})

        # Assert
        assert ok is False
        assert cl.read(ws, "chains") == []

    def test_append_step_to_a_closed_chain_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")
        rc.close(ws, "rl-1", "solved")

        # Act
        ok = rc.append_step(ws, "rl-1", {"step_id": "st-late"})

        # assert
        assert ok is False

    def test_a_repeated_step_id_for_one_chain_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True

        # Act
        ok = rc.append_step(ws, "rl-1", {"step_id": "st-1"})

        # Assert
        assert ok is False
        assert rc.chains(ws)[0]["steps"] == ["st-1"]

    def test_append_step_requires_a_step_id(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")

        # Act
        ok = rc.append_step(ws, "rl-1", {"step_id": ""})

        # Assert
        assert ok is False


# ------------------------------------------------------------- the close

class TestClose:
    def _opened_chain(self, ws: Path) -> None:
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")

    def _settle_claim(self, ws: Path, claim: str = "C-001") -> None:
        """A real settled round_credit row (the decomposition the close
        joins)."""
        rid = f"round_credit/{claim}"
        rl.record(ws, kind="round_credit", anchor=claim, signals=[
            {"type": "round_credit_signal", "source": "scalar_settlement",
             "value": {"credited": 0, "demoted": 0, "waste": 0.0},
             "ts": "2026-12-01T00:00:00Z"}])
        rl.settle(ws, rid, {
            "reward": 2.01, "band": "SETTLED_GREEN",
            "rule_id": "ladder-test", "reward_rail": rl.REWARD_RAIL_PROVENANCE,
            "credit_units": 2.01,
            "evidence_refs": [f"creator:{claim}"], "credited": [],
            "demoted": [], "waste": 0.0, "round": 1, "untraced": []})

    def test_close_backfills_the_terminal_with_the_credit_reference(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        self._opened_chain(ws)
        self._settle_claim(ws)

        # Act
        ok = rc.close(ws, "rl-1", "solved")

        # Assert
        assert ok is True
        close_rows = [r for r in cl.read(ws, "chains")
                      if r["status"] == "solved"]
        (crow,) = close_rows
        assert crow["chain_id"] == "rl-1"
        assert crow["credit_ref"] == "round_credit/C-001"
        assert crow["credit_units"] == pytest.approx(2.01)
        assert crow["credit_band"] == "SETTLED_GREEN"
        assert "credited" not in crow, \
            "the decomposition itself stays in the settlement row"

    def test_close_without_a_settled_row_leaves_the_honest_gap(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        self._opened_chain(ws)

        # Act
        ok = rc.close(ws, "rl-1", "solved")

        # Assert
        assert ok is True
        (crow,) = [r for r in cl.read(ws, "chains")
                   if r["status"] == "solved"]
        assert "credit_ref" not in crow
        assert "credit_units" not in crow

    def test_censored_terminal_stays_censored(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        self._opened_chain(ws)
        self._settle_claim(ws)

        # Act
        ok = rc.close(ws, "rl-1", "censored")

        # Assert
        assert ok is True
        statuses = [r["status"] for r in rc.chains(ws)]
        assert statuses == ["censored"]
        assert "solved" not in statuses

    def test_an_unknown_terminal_word_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        self._opened_chain(ws)

        # Act
        ok = rc.close(ws, "rl-1", "SOLVED")

        # Assert
        assert ok is False
        assert rc.chains(ws)[0]["status"] == "open"

    def test_a_second_close_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        self._opened_chain(ws)
        assert rc.close(ws, "rl-1", "solved") is True

        # Act
        ok = rc.close(ws, "rl-1", "failed")

        # Assert
        assert ok is False
        close_rows = [r for r in cl.read(ws, "chains")
                      if r["status"] == "failed"]
        assert close_rows == []

    def test_close_of_an_unknown_chain_is_refused(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        ok = rc.close(ws, "rl-404", "solved")

        # Assert
        assert ok is False


# ---------------------------------------------------------- the read view

class TestChainsView:
    def test_the_view_lists_open_and_closed_chains_with_steps(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")
        rc.append_step(ws, "rl-1", {"step_id": "st-1"})
        rc.append_step(ws, "rl-1", {"step_id": "st-2"})
        rc.open(ws, claim="C-002", method_family="strings-first",
                action="dispatch", params=None, dispatch_id="d-2",
                agent="kunglao-worker")
        rc.close(ws, "rl-2", "failed")

        # Act
        view = rc.chains(ws)

        # Assert
        by_id = {v["chain_id"]: v for v in view}
        assert by_id["rl-1"]["status"] == "open"
        assert by_id["rl-1"]["steps"] == ["st-1", "st-2"]
        assert by_id["rl-2"]["status"] == "failed"
        assert by_id["rl-2"]["steps"] == []

    def test_the_status_filter_selects_open_or_terminal(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id="d-1",
                agent="kunglao-worker")
        rc.open(ws, claim="C-002", method_family="strings-first",
                action="dispatch", params=None, dispatch_id="d-2",
                agent="kunglao-worker")
        rc.close(ws, "rl-2", "censored")

        # Act
        open_only = rc.chains(ws, status="open")
        censored = rc.chains(ws, status="censored")

        # Assert
        assert [v["chain_id"] for v in open_only] == ["rl-1"]
        assert [v["chain_id"] for v in censored] == ["rl-2"]

    def test_an_unreadable_ledger_reads_as_empty(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        (ws / "runs" / "rollout-chains.jsonl").write_text(
            "{broken", encoding="utf-8")

        # Act
        view = rc.chains(ws)

        # Assert
        assert view == []


# ------------------------------------------------- terminal derivation

class TestTerminalFor:
    def test_success_and_ruleout_statuses_map_to_their_words(self):
        # Arrange / Act / Assert
        assert rc.terminal_for("PROVEN", None) == "solved"
        assert rc.terminal_for("VERIFIED", None) == "solved"
        assert rc.terminal_for("NEGATIVE", None) == "failed"
        assert rc.terminal_for("REFUTED", None) == "failed"
        assert rc.terminal_for("DEAD", None) == "failed"

    def test_the_censor_route_outranks_the_status(self):
        # Arrange / Act / Assert
        assert rc.terminal_for("PROVEN", "censored") == "censored"
        assert rc.terminal_for("DEFERRED", "censored") == "censored"

    def test_pending_and_unknown_leave_the_chain_open(self):
        # Arrange / Act / Assert
        assert rc.terminal_for("NEGATIVE", "pending_no_mass") is None
        assert rc.terminal_for("IN_PROGRESS", None) is None
        assert rc.terminal_for("", None) is None


# --------------------------------------------- the dispatch ALLOW wire

class TestDispatchWire:
    def test_a_dispatch_opens_its_chain_at_the_allow_tail(
            self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act
        did = _dispatch(ws, "C-001")

        # Assert
        (view,) = rc.chains(ws)
        assert view["chain_id"] == "rl-1"
        assert view["claim"] == "C-001"
        assert view["family"] == "static-symbolic"
        assert view["dispatch_id"] == did
        assert view["status"] == "open"
        assert view["params_effective"].get("action_type") == "dispatch"

    def test_a_chain_failure_never_breaks_the_observation(
            self, tmp_path, monkeypatch):
        """Fault injection at the wire: a raising chain face degrades to
        its own cage and the observation result keeps its meaning (the
        decision file's consume path never sees a False)."""
        # Arrange
        ws = _bare_ws(tmp_path)

        def _boom(*a, **k):
            raise RuntimeError("chain face down")

        monkeypatch.setattr(rc, "open", _boom)

        # Act
        out = worker_budget_sinks._qcell_record_dispatch(
            {"workspace": str(ws)}, _envelope_prompt("C-001"),
            "C-001", "kunglao-worker", dispatch_id="d-x")

        # Assert
        assert out is True  # the observation landed
        from rlvr import q_cells
        assert len(q_cells.JSONLQStore(ws).observations()) == 1


# --------------------------------------------- the SubagentStop wire

class TestStopWire:
    def _stopped_round(self, tmp_path: Path, *, dispatch_id: str = "d-1"):
        ws = _bare_ws(tmp_path)
        _register(ws, [{"id": "C-001", "status": "OPEN"}])
        rc.open(ws, claim="C-001", method_family="aes-kdf",
                action="dispatch", params=None, dispatch_id=dispatch_id,
                agent="kunglao-worker")
        ir.record_launch(ws, "C-001", "aes-kdf", dispatch_id=dispatch_id)
        from rlvr import step_ledger as sl
        session = "sess-chain"
        for i in range(2):
            row = sl.build_step_row(
                session_id=session, tool="Bash",
                tool_input={"command": f"chain-step-{i}"},
                tool_response={"stdout": "ok"},
                ts="2026-12-01T00:00:00Z")
            sl.record_step(ws, row)
        write_hook_state(ws, active_hooks=["completion_gate"])
        payload = {"cwd": str(ws), "session_id": session,
                   "transcript_path": str(ws / "runs" / "tr.jsonl")}
        rcval = round_closure.main_with_payload(payload)
        return ws, rcval

    def test_the_stop_appends_the_chain_step_line(self, tmp_path):
        # Arrange
        ws, rcval = self._stopped_round(tmp_path)

        # Assert (the arrange ran inside the helper)
        assert rcval == 0
        from rlvr import step_grain
        expected = step_grain.step_id_for("sess-chain", 0)
        (view,) = rc.chains(ws)
        assert view["steps"] == [expected]

    def test_a_stop_without_a_chain_stays_silent(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)
        _register(ws, [{"id": "C-001", "status": "OPEN"}])
        ir.record_launch(ws, "C-001", "aes-kdf")
        from rlvr import step_ledger as sl
        session = "sess-nochain"
        for i in range(2):
            row = sl.build_step_row(
                session_id=session, tool="Bash",
                tool_input={"command": f"nochain-{i}"},
                tool_response={"stdout": "ok"},
                ts="2026-12-01T00:00:00Z")
            sl.record_step(ws, row)
        write_hook_state(ws, active_hooks=["completion_gate"])

        # Act
        rcval = round_closure.main_with_payload(
            {"cwd": str(ws), "session_id": session,
             "transcript_path": str(ws / "runs" / "tr.jsonl")})

        # Assert
        assert rcval == 0
        assert rc.chains(ws) == []


# ------------------------------------------------------ the settle wire

class TestSettleWire:
    def _terminal_ws(self, tmp_path: Path, status: str,
                     fact_status: str | None = None) -> Path:
        ws = _bare_ws(tmp_path)
        _dispatch(ws, "C-001")
        if fact_status is not None:
            from _factories import write_certified_fact
            write_certified_fact(ws, "F-1", "C-001", status=fact_status)
        _register(ws, [{"id": "C-001", "status": status}])
        return ws

    def test_the_settle_pass_backfills_the_terminal(self, tmp_path):
        # Arrange
        ws = self._terminal_ws(tmp_path, "PROVEN")
        (view,) = rc.chains(ws)
        assert view["status"] == "open"

        # Act
        out = settle_round_credit.run(ws)

        # Assert
        assert out["settled"] == 1
        (view,) = rc.chains(ws)
        assert view["status"] == "solved"
        assert view["terminal"]["credit_ref"] == "round_credit/C-001"

    def test_a_deferred_claim_closes_the_chain_censored(self, tmp_path):
        # Arrange
        ws = self._terminal_ws(tmp_path, "DEFERRED")

        # Act
        out = settle_round_credit.run(ws)

        # Assert
        (view,) = rc.chains(ws)
        assert view["status"] == "censored"
        assert out["censored"] == ["C-001"]

    def test_an_unverified_ruleout_keeps_the_chain_open(self, tmp_path):
        # Arrange
        ws = self._terminal_ws(tmp_path, "NEGATIVE",
                               fact_status="NEGATIVE")

        # Act
        out = settle_round_credit.run(ws)

        # Assert
        assert out["pending_no_mass"] == ["C-001"]
        (view,) = rc.chains(ws)
        assert view["status"] == "open"

    def test_a_replay_never_reopens_or_recloses(self, tmp_path):
        # Arrange
        ws = self._terminal_ws(tmp_path, "PROVEN")
        assert settle_round_credit.run(ws)["settled"] == 1
        (view,) = rc.chains(ws)
        assert view["status"] == "solved"

        # Act
        settle_round_credit.run(ws)

        # Assert
        rows = cl.read(ws, "chains")
        assert len([r for r in rows if r["status"] == "open"]) == 1
        assert len([r for r in rows if r["status"] == "solved"]) == 1
        assert rc.chains(ws)[0]["status"] == "solved"

    def test_all_chains_of_one_claim_close_together_at_settle(
            self, tmp_path):
        """The shared-fate close: a claim's chains all carry the claim's
        terminal (a re-dispatch opened a second chain before the claim
        went terminal — both belong to the claim's fate). A foreign
        claim's chain never moves."""
        # Arrange — two open chains for C-001 (two dispatches), one open
        # chain for C-002 (a claim that never went terminal)
        ws = _bare_ws(tmp_path)
        _dispatch(ws, "C-001", family="static-symbolic")
        assert rc.open(ws, claim="C-001", method_family="strings-first",
                       action="dispatch", params=None,
                       dispatch_id="d-second", agent="kunglao-worker")[
            "appended"] is True
        assert rc.open(ws, claim="C-002", method_family="aes-kdf",
                       action="dispatch", params=None,
                       dispatch_id="d-other", agent="kunglao-worker")[
            "appended"] is True
        _register(ws, [{"id": "C-001", "status": "PROVEN"},
                       {"id": "C-002", "status": "OPEN"}])

        # Act
        out = settle_round_credit.run(ws)

        # Assert
        assert out["settled"] == 1
        by_claim = {v["claim"]: v for v in rc.chains(ws)}
        assert by_claim["C-001"]["status"] == "solved"
        assert by_claim["C-002"]["status"] == "open"
        assert by_claim["C-002"]["terminal"] is None
        closed = [r for r in cl.read(ws, "chains")
                  if r["status"] == "solved"]
        assert len(closed) == 2
        for crow in closed:
            assert crow["chain_id"] in ("rl-1", "rl-2")
            assert crow["credit_ref"] == "round_credit/C-001"
            assert crow["claim"] == "C-001"

    def test_a_refused_close_is_not_masked_by_the_shared_fate_loop(
            self, tmp_path, monkeypatch):
        """One refused close makes close_face answer False while the
        OTHER chain of the claim still closes (a refusal never masks
        the rest of the loop)."""
        # Arrange — two open chains for one claim
        ws = _bare_ws(tmp_path)
        _dispatch(ws, "C-001", family="static-symbolic")
        assert rc.open(ws, claim="C-001", method_family="strings-first",
                       action="dispatch", params=None,
                       dispatch_id="d-second", agent="kunglao-worker")[
            "appended"] is True
        real_close = rc.close

        def _flaky_close(ws_, chain_id, terminal, **kw):
            if chain_id == "rl-2":
                return False  # refuse exactly one chain
            return real_close(ws_, chain_id, terminal, **kw)

        monkeypatch.setattr(rc, "close", _flaky_close)

        # Act — close_face takes the claim's REGISTER status (the word
        # terminal_for maps), not the chain terminal
        out = rc.close_face(ws, "C-001", "PROVEN", None)

        # Assert
        assert out is False
        solved = {r["chain_id"] for r in cl.read(ws, "chains")
                  if r["status"] == "solved"}
        assert "rl-1" in solved, "the refusing loop must not mask rl-1"
        assert "rl-2" not in solved


# -------------------------------------------------- fail-open posture

class TestFailOpen:
    def test_the_faces_never_raise_on_garbage(self, tmp_path):
        # Arrange
        ws = _bare_ws(tmp_path)

        # Act / Assert — every face answers, none raises
        assert rc.open(ws, claim=None, method_family="f", action="a",
                       params={"x": object()}, dispatch_id="d",
                       agent="w")["appended"] is False
        assert rc.append_step(ws, None, {"step_id": "s"}) is False
        assert rc.close(ws, "rl-x", None) is False
        assert rc.chains(ws, status=None) == []
        assert rc.chains(None) == []


# ------------------------------------------------------- chain contract

def test_close_face_defers_a_stepless_chain_while_a_worker_runs(tmp_path):
    """The settle pass must not close a chain whose worker is still in
    flight (no step yet): closing now loses the SubagentStop line."""
    ws = _bare_ws(tmp_path)
    rc.open(ws, claim="C-001", method_family="aes-kdf",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    (ws / "runs" / "worker-status-C-001.md").write_text(
        "status: in-progress\n", encoding="utf-8")
    assert rc.close_face(ws, "C-001", "PROVEN", None) is True
    assert rc.chains(ws)[0]["status"] == "open"
    (ws / "runs" / "worker-status-C-001.md").write_text(
        "status: done\n", encoding="utf-8")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    assert rc.close_face(ws, "C-001", "PROVEN", None) is True
    assert rc.chains(ws)[0]["status"] == "solved"


def test_settle_stop_blocks_an_unexecuted_chain_even_when_ineligible(
        tmp_path):
    """The chain requirement fires before the terminal-evidence
    eligibility gate, so a decision without an executed chain blocks."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "kunglao-x.jsonl").write_text(
        '{"action":"chain_decision"}\n', encoding="utf-8")
    out = pt.settle_stop(ws)
    assert out["status"] == "retry"
    assert "CHAIN_UNEXECUTED" in (out.get("reason") or "")


def test_production_terminal_requires_an_executed_chain(tmp_path):
    """The Stop gate blocks completion when a chain decision is recorded
    but no complete rollout chain exists; a complete+settled chain
    clears it."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    pt._require_chain_contract(ws)  # no decision row -> no requirement
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "kunglao-2026-12-05.jsonl").write_text(
        '{"action":"chain_decision","actor":"event_loop","detail":"{}"}\n',
        encoding="utf-8")
    with pytest.raises(pt.SettlementIncomplete):
        pt._require_chain_contract(ws)
    rc.open(ws, claim="C-001", method_family="aes-kdf",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    rl.record(ws, kind="round_credit", anchor="C-001", signals=[
        {"type": "round_credit_signal", "source": "scalar_settlement",
         "value": {"credited": 0, "demoted": 0, "waste": 0.0},
         "ts": "2026-12-01T00:00:00Z"}])
    rl.settle(ws, "round_credit/C-001", {
        "reward": 2.01, "band": "SETTLED_GREEN",
        "rule_id": "ladder-test",
        "reward_rail": rl.REWARD_RAIL_PROVENANCE,
        "credit_units": 2.01,
        "evidence_refs": ["creator:C-001"], "credited": [],
        "demoted": [], "waste": 0.0, "round": 1, "untraced": []})
    assert rc.close(ws, "rl-1", "solved") is True
    pt._require_chain_contract(ws)  # complete chain -> no raise


def test_unsealed_chain_rows_are_not_evidence(tmp_path, monkeypatch):
    """The ledger is agent-writable: with the seal armed, a raw
    hand-appended row is not a chain — only sealed rows read back."""
    from rlvr import learning_seal as seal
    keyfile = tmp_path / "learning.key"
    seal.provision(keyfile)
    monkeypatch.setattr(seal, "KEY_PATH", keyfile)
    monkeypatch.setitem(seal._ANCHOR, "build", None)
    ws = _bare_ws(tmp_path)
    raw = {"schema": "rollout-chain/1", "chain_id": "rl-9",
           "ts": "2026-12-04T00:00:00Z", "status": "open",
           "claim": "C-001", "family": "forged",
           "action": "dispatch"}
    (ws / "runs" / "rollout-chains.jsonl").write_text(
        json.dumps(raw) + "\n", encoding="utf-8")
    assert rc.chains(ws) == []
    rc.open(ws, claim="C-001", method_family="aes-kdf",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    assert [c["chain_id"] for c in rc.chains(ws)] == ["rl-1"]


def test_enforce_chain_contract_leaves_harness_skips_alone(tmp_path):
    """A harness SKIP (sandbox/init refusal) is not a measurement; the
    chain contract must not rewrite it into FAIL."""
    import eval_loop_runner as lr
    ws = _bare_ws(tmp_path)
    res = lr.enforce_chain_contract(
        {"verdict": "SKIP", "failures": [{"code": "TICK_GATE"}]}, ws)
    assert res["verdict"] == "SKIP"
    assert res["failures"] == [{"code": "TICK_GATE"}]


def test_enforce_chain_contract_requires_a_complete_chain(tmp_path):
    """No chain, an open chain, or a stepless/unsettled chain is a FAIL
    even when the deliverable checker passed; a terminal chain with a
    step and settled credit passes."""
    import eval_loop_runner as lr
    ws = _bare_ws(tmp_path)
    res = lr.enforce_chain_contract({"verdict": "PASS", "failures": []}, ws)
    assert res["verdict"] == "FAIL"
    assert res["failures"][-1]["code"] == "CHAIN_CONTRACT"
    rc.open(ws, claim="C-001", method_family="aes-kdf",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    assert lr.enforce_chain_contract(
        {"verdict": "PASS", "failures": []}, ws)["verdict"] == "FAIL"
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    # the chain closes BEFORE the settle row lands: the close row carries
    # no credit reference yet — the guard must read the ledgers, not the
    # close row, and still refuse the unsettled state
    assert rc.close(ws, "rl-1", "solved") is True
    assert lr.enforce_chain_contract(
        {"verdict": "PASS", "failures": []}, ws)["verdict"] == "FAIL"
    rl.record(ws, kind="round_credit", anchor="C-001", signals=[
        {"type": "round_credit_signal", "source": "scalar_settlement",
         "value": {"credited": 0, "demoted": 0, "waste": 0.0},
         "ts": "2026-12-01T00:00:00Z"}])
    rl.settle(ws, "round_credit/C-001", {
        "reward": 2.01, "band": "SETTLED_GREEN",
        "rule_id": "ladder-test",
        "reward_rail": rl.REWARD_RAIL_PROVENANCE,
        "credit_units": 2.01,
        "evidence_refs": ["creator:C-001"], "credited": [],
        "demoted": [], "waste": 0.0, "round": 1, "untraced": []})
    assert lr.enforce_chain_contract(
        {"verdict": "PASS", "failures": []}, ws)["verdict"] == "PASS"


def test_chain_contract_block_is_a_mandatory_prompt_section():
    import eval_loop_runner as lr
    assert "CHAIN_CONTRACT (MANDATORY" in lr.CHAIN_CONTRACT_BLOCK
    assert "chain_decision" in lr.CHAIN_CONTRACT_BLOCK
    task = {"anchors": {"goal_verbatim": "g", "success_criterion": "s",
                        "verification_method": "reproduction"},
            "workspace_scaffold": {"files": [], "candidate_contract": "c"}}
    prompt = lr.build_loop_prompt(
        Path("."), task, "runs/deliverables/x", include_t1_direct=False)
    assert "CHAIN_CONTRACT (MANDATORY" in prompt


# ------------------------------------------------ pending chain decisions

def test_pending_write_is_one_record_per_claim_newest_wins(tmp_path):
    """The pending store keeps ONE record per claim: the second write
    replaces the first atomically, carrying the superseded decision id."""
    ws = _bare_ws(tmp_path)
    first = rc.write_pending(ws, decision_id="dec-1", claim="C-001",
                             family="aes-kdf", prior_chains=[],
                             signature="sig-1")
    assert first["written"] is True and first["superseded"] is None
    second = rc.write_pending(ws, decision_id="dec-2", claim="C-001",
                              family="strings-first", prior_chains=[],
                              signature="sig-2")
    assert second["written"] is True
    assert second["superseded"] == "dec-1"
    path = ws / "runs" / ".chain-decisions" / "pending-C-001.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["schema"] == "chain-decision-pending/1"
    assert doc["decision_id"] == "dec-2"
    assert doc["claim"] == "C-001"
    assert doc["family"] == "strings-first"
    assert doc["signature"] == "sig-2"
    assert doc["supersedes"] == "dec-1"
    assert doc["consumed_by"] is None
    assert rc.read_pending(ws, "C-001")["decision_id"] == "dec-2"


def test_pending_refuses_invalid_input(tmp_path):
    ws = _bare_ws(tmp_path)
    out = rc.write_pending(ws, decision_id="", claim="C-001",
                           family="aes-kdf")
    assert out["written"] is False and out["reason"] == "invalid-input"
    assert rc.read_pending(ws, "C-001") is None


def test_pending_decision_expires_when_claim_not_dispatchable(tmp_path):
    """A claim that left the open set expires its decision: the record is
    marked stale in place and returns None (the dispatch falls through)."""
    ws = _bare_ws(tmp_path)
    rc.write_pending(ws, decision_id="dec-1", claim="C-001",
                     family="aes-kdf", signature="sig-1")
    _register(ws, [{"id": "C-001", "status": "PROVEN"}])
    assert rc.pending_decision(ws, "C-001") is None
    stored = rc.read_pending(ws, "C-001")
    assert stored["stale"] is True
    assert stored["stale_reason"] == "claim-not-dispatchable"
    assert stored["consumed_by"] is None


def test_pending_decision_is_consumed_once(tmp_path):
    """One-shot consumption: after the dispatch marks consumed_by, the
    record is stale for every later dispatch."""
    ws = _bare_ws(tmp_path)
    rc.write_pending(ws, decision_id="dec-1", claim="C-001",
                     family="aes-kdf", signature="sig-1")
    assert rc.pending_decision(ws, "C-001")["decision_id"] == "dec-1"
    assert rc.mark_pending_consumed(ws, "C-001", "d-1") is True
    assert rc.pending_decision(ws, "C-001") is None
    stored = rc.read_pending(ws, "C-001")
    assert stored["consumed_by"] == "d-1"
    assert stored["stale_reason"] == "consumed"
    assert rc.mark_pending_consumed(ws, "C-001", "d-2") is False


def test_pending_decision_expires_when_its_chain_is_terminal(tmp_path):
    """A consumed decision whose chain reached terminal is expired with
    the chain-terminal reason (never re-consumed)."""
    ws = _bare_ws(tmp_path)
    rc.write_pending(ws, decision_id="dec-1", claim="C-001",
                     family="aes-kdf", signature="sig-1")
    assert rc.mark_pending_consumed(ws, "C-001", "d-1") is True
    opened = rc.open(ws, claim="C-001", method_family="aes-kdf",
                     action="dispatch", params=None, dispatch_id="d-1",
                     agent="w")
    assert opened["appended"] is True
    assert rc.close(ws, opened["chain_id"], "censored") is True
    assert rc.pending_decision(ws, "C-001") is None
    stored = rc.read_pending(ws, "C-001")
    assert stored["stale_reason"] == "chain-terminal"


# --------------------------------------------- decision id on chains (s2)

def test_open_row_carries_the_consumed_decision_id(tmp_path):
    """A chain opened by a dispatch that consumed a pending decision
    carries that decision id on its open row and its folded view."""
    ws = _bare_ws(tmp_path)
    out = rc.open(ws, claim="C-001", method_family="aes-kdf",
                  action="dispatch", params=None, dispatch_id="d-1",
                  agent="kunglao-worker", decision_id="cd-1")
    assert out == {"appended": True, "chain_id": "rl-1", "reason": None}
    rows = cl.read(ws, "chains")
    assert rows[0]["decision_id"] == "cd-1"
    (view,) = rc.chains(ws)
    assert view["decision_id"] == "cd-1"


def test_open_row_without_a_decision_carries_no_id(tmp_path):
    """A chain opened without a decision carries NO decision id key —
    the legacy row stays byte-identical (no null, no empty string)."""
    ws = _bare_ws(tmp_path)
    rc.open(ws, claim="C-001", method_family="aes-kdf",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    rows = cl.read(ws, "chains")
    assert "decision_id" not in rows[0]
    (view,) = rc.chains(ws)
    assert "decision_id" not in view


def test_the_dispatch_view_opens_a_chain_carrying_its_decision_id(
        tmp_path):
    """The chain-open face threads the gate view's decision id (the s1
    contract keys) into the chain mint: a dispatch whose view carries
    decision_id opens a chain naming the decision; a view without it
    keeps the chain id-free."""
    ws = _bare_ws(tmp_path)
    out = worker_budget_sinks._qcell_record_dispatch(
        {"workspace": str(ws)}, _envelope_prompt("C-001", "aes-kdf"),
        "C-001", "kunglao-worker", dispatch_id="d-9",
        sampler_view={"actual_method_family": "aes-kdf",
                      "decision_id": "cd-9",
                      "decision_consumed_by": "d-9"})
    assert out is True
    out2 = worker_budget_sinks._qcell_record_dispatch(
        {"workspace": str(ws)}, _envelope_prompt("C-001", "aes-kdf"),
        "C-001", "kunglao-worker", dispatch_id="d-10",
        sampler_view={"actual_method_family": "aes-kdf"})
    assert out2 is True
    views = rc.chains(ws)
    assert [v.get("decision_id") for v in views] == ["cd-9", None]


# -------------------------------------- decision-attributed completion (s2)

def _decision_log_row(ws: Path, claim: str = "C-001",
                      decision_id: str | None = "cd-1") -> None:
    """One unified-log chain_decision row carrying the plan detail the
    loop emits (decision_id=None writes the rc4-era id-less shape)."""
    plan = {"schema": "chain-decision/1", "claim": claim,
            "family": "aes-kdf", "prior_chains": [],
            "signature": "sig-1", "receipt": {}}
    if decision_id is not None:
        plan["decision_id"] = decision_id
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "kunglao-2026-12-09.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"action": "chain_decision",
                             "actor": "event_loop",
                             "detail": json.dumps(plan)}) + "\n")


def _settle_the_round_credit(ws: Path, claim: str = "C-001") -> None:
    rl.record(ws, kind="round_credit", anchor=claim, signals=[
        {"type": "round_credit_signal", "source": "scalar_settlement",
         "value": {"credited": 0, "demoted": 0, "waste": 0.0},
         "ts": "2026-12-01T00:00:00Z"}])
    rl.settle(ws, f"round_credit/{claim}", {
        "reward": 2.01, "band": "SETTLED_GREEN",
        "rule_id": "ladder-test",
        "reward_rail": rl.REWARD_RAIL_PROVENANCE,
        "credit_units": 2.01,
        "evidence_refs": [f"creator:{claim}"], "credited": [],
        "demoted": [], "waste": 0.0, "round": 1, "untraced": []})


def test_a_recorded_decision_without_its_chain_is_refused_as_unexecuted(
        tmp_path):
    """A recorded decision with no chain carrying its decision id is
    refused as unexecuted — even when a complete chain for the claim
    exists, opened by a decision-less dispatch."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _decision_log_row(ws, decision_id="cd-1")
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    _settle_the_round_credit(ws)
    assert rc.close(ws, "rl-1", "solved") is True
    with pytest.raises(pt.SettlementIncomplete) as exc:
        pt._require_chain_contract(ws)
    assert "DECISION_UNEXECUTED" in str(exc.value)
    assert "cd-1" in str(exc.value)


def test_a_complete_chain_does_not_satisfy_a_different_decision(tmp_path):
    """A complete chain carrying decision A satisfies A only: another
    claim's decision, with no chain of its own, is still refused as
    unexecuted."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _register(ws, [{"id": "C-001", "status": "OPEN"},
                   {"id": "C-002", "status": "OPEN"}])
    _decision_log_row(ws, claim="C-001", decision_id="cd-1")
    _decision_log_row(ws, claim="C-002", decision_id="cd-2")
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker",
            decision_id="cd-1")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    _settle_the_round_credit(ws)
    assert rc.close(ws, "rl-1", "solved") is True
    with pytest.raises(pt.SettlementIncomplete) as exc:
        pt._require_chain_contract(ws)
    assert "DECISION_UNEXECUTED" in str(exc.value)
    assert "cd-2" in str(exc.value)


def test_a_censored_decision_chain_satisfies_completion(tmp_path):
    """A censored terminal chain carrying the decision id satisfies the
    decision's completion without settled credit."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _decision_log_row(ws, decision_id="cd-1")
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker",
            decision_id="cd-1")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    assert rc.close(ws, "rl-1", "censored") is True
    pt._require_chain_contract(ws)  # censored + a step = complete


def test_a_dispatched_chain_that_never_settled_is_chain_unsettled(
        tmp_path):
    """The dispatched chain exists but is still open: distinct from an
    unexecuted decision — the refusal names the unsettled chain."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _decision_log_row(ws, decision_id="cd-1")
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker",
            decision_id="cd-1")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    with pytest.raises(pt.SettlementIncomplete) as exc:
        pt._require_chain_contract(ws)
    assert "CHAIN_UNSETTLED" in str(exc.value)


def test_a_terminal_chain_without_settled_credit_is_chain_unsettled(
        tmp_path):
    """Terminal + a step but no settled round_credit: the decision's
    chain is dispatched but unsettled — refused as CHAIN_UNSETTLED."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _decision_log_row(ws, decision_id="cd-1")
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker",
            decision_id="cd-1")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    assert rc.close(ws, "rl-1", "solved") is True
    with pytest.raises(pt.SettlementIncomplete) as exc:
        pt._require_chain_contract(ws)
    assert "CHAIN_UNSETTLED" in str(exc.value)


def test_the_newest_decision_per_claim_is_demanded(tmp_path):
    """Supersession reaches completion: when a newer decision for the
    same claim is recorded, the complete chain of the OLDER decision
    does not satisfy the newest."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _decision_log_row(ws, decision_id="cd-1")
    _decision_log_row(ws, decision_id="cd-2")
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker",
            decision_id="cd-1")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    _settle_the_round_credit(ws)
    assert rc.close(ws, "rl-1", "solved") is True
    with pytest.raises(pt.SettlementIncomplete) as exc:
        pt._require_chain_contract(ws)
    assert "DECISION_UNEXECUTED" in str(exc.value)
    assert "cd-2" in str(exc.value)


def test_a_legacy_decision_row_keeps_the_any_complete_chain_requirement(
        tmp_path):
    """Read-side tolerance: a pre-binding chain_decision row carries no
    decision id — the rc4-era any-complete-chain requirement stands (a
    complete chain satisfies it regardless of chain ids)."""
    from rlvr import production_terminal as pt
    ws = _bare_ws(tmp_path)
    _decision_log_row(ws, decision_id=None)
    rc.open(ws, claim="C-001", method_family="aes-kdf", action="dispatch",
            params=None, dispatch_id="d-1", agent="kunglao-worker")
    assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
    _settle_the_round_credit(ws)
    assert rc.close(ws, "rl-1", "solved") is True
    pt._require_chain_contract(ws)  # any complete chain satisfies rc4 rows
