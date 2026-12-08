# -*- coding: utf-8 -*-
"""tests/test_rollout_relay.py — the rollout relay
(chain-decision-execution-binding 7.1-7.4).

The chain's continuation record: ONE relay per rollout id (the chain id)
at ``runs/rollouts/<rollout-id>.json`` (schema ``rollout-relay/1``),
opened when the chain opens, holding the chain's segment handoffs. The
loop consults ``relay_plan`` FIRST — an open chain yields a relay step
(continue / verify / settle) instead of a second decision; settlement
marks the relay settled after the close face. The relay is the ONLY
continuation path — no orchestrator channel carries the handoff.

Fixtures are real rows through public faces only (the chain mints through
the real ``rollout_chain.open``, the settle pass is the real
``settle_round_credit.run``). No mocks of the faces under test.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import rollout_chain as rc  # noqa: E402
from rlvr import rollout_relay  # noqa: E402

import settle_round_credit  # noqa: E402
import _rl_e2e  # noqa: E402


def _bare_ws(tmp_path: Path) -> Path:
    """The production-shaped workspace (the e2e builder) with ONE OPEN
    claim (C-001) — a live claim-register.yaml + runs/."""
    return _rl_e2e.build_workspace(tmp_path, seed=0, n_claims=1)


def _register(ws: Path, claims: list[dict]) -> None:
    with (ws / "claim-register.yaml").open("w", encoding="utf-8") as fh:
        yaml.safe_dump({"claims": claims}, fh, allow_unicode=True)


def _worker_status(ws: Path, claim: str, word: str) -> None:
    """One worker-status file naming the claim (the face close_face and
    the relay plan read through the hooks lib's iter_worker_states)."""
    (ws / "runs" / f"worker-status-{claim}.md").write_text(
        f"# worker\n\nstatus: {word}\n", encoding="utf-8")


def _open_chain(ws: Path, claim: str = "C-001", family: str = "aes-kdf",
                dispatch_id: str = "d-1",
                decision_id: str | None = None) -> str:
    """Mint one chain through the real open face (which opens its
    relay). Returns the chain id — the rollout id."""
    out = rc.open(ws, claim=claim, method_family=family,
                  action="dispatch", params=None, dispatch_id=dispatch_id,
                  agent="kunglao-worker", decision_id=decision_id)
    assert out["appended"] is True, out
    return str(out["chain_id"])


# ---------------------------------------------------------- the relay record

def test_opening_a_chain_opens_its_relay(tmp_path):
    """A chain mint opens exactly one relay record for its rollout id:
    ``runs/rollouts/<chain id>.json`` (schema rollout-relay/1) naming the
    claim and the family — and the decision id when the chain carries
    one."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws, decision_id="cd-1")
    p = ws / "runs" / "rollouts" / f"{rid}.json"
    assert p.is_file(), "the chain open must open its relay record"
    rec = json.loads(p.read_text(encoding="utf-8"))
    assert rec["schema"] == "rollout-relay/1"
    assert rec["rollout_id"] == rid
    assert rec["claim"] == "C-001"
    assert rec["family"] == "aes-kdf"
    assert rec["decision_id"] == "cd-1"
    assert rec["settled"] is False
    assert rollout_relay.read_relay(ws, rid)["rollout_id"] == rid


def test_a_chain_without_a_decision_opens_an_id_free_relay(tmp_path):
    """A decision-less chain's relay carries NO decision id key — the
    record stays shape-identical to the decision's own tolerance."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    rec = rollout_relay.read_relay(ws, rid)
    assert "decision_id" not in rec


def test_one_relay_per_rollout_id(tmp_path):
    """A second open for the same rollout id is refused and the EXISTING
    record is returned (the relay never re-owns a rollout)."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    first = rollout_relay.read_relay(ws, rid)
    again = rollout_relay.open_relay(ws, rid, claim="C-001",
                                      family="aes-kdf")
    assert again["opened"] is False
    assert again["reason"] == "duplicate-rollout"
    assert again["record"] == first
    assert rollout_relay.read_relay(ws, rid) == first  # untouched


def test_garbage_input_refuses_the_relay_open(tmp_path):
    """Refuse garbage with the reason naming the field — fail-open
    posture, never a raise into the chain mint."""
    ws = _bare_ws(tmp_path)
    out = rollout_relay.open_relay(ws, "  ", claim="", family="f")
    assert out["opened"] is False
    assert out["reason"] == "invalid-input"


# --------------------------------------------------------- segment handoffs

def test_the_segment_handoff_is_written_and_read_by_rollout_id(tmp_path):
    """The relay holds the chain's segment handoffs: one entry per write
    (append-only), the LATEST entry is what the next segment reads."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    assert rollout_relay.read_handoff(ws, rid) is None  # none yet
    w1 = rollout_relay.write_handoff(ws, rid, {"note": "resume F001",
                                                "claim": "C-001"})
    assert w1["written"] is True
    w2 = rollout_relay.write_handoff(ws, rid, {"note": "verify F002",
                                                "claim": "C-001"})
    assert w2["written"] is True
    rec = rollout_relay.read_relay(ws, rid)
    assert len(rec["handoffs"]) == 2  # append-only: both kept
    assert rollout_relay.read_handoff(ws, rid) == {
        **w2["record"]["handoffs"][-1]}


def test_a_settled_relay_refuses_further_handoffs(tmp_path):
    """A settled relay no longer hands off — the loop no longer emits a
    relay step for it either (relay_plan None)."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    assert rollout_relay.mark_settled(ws, rid)["marked"] is True
    out = rollout_relay.write_handoff(ws, rid, {"note": "late"})
    assert out["written"] is False
    assert out["reason"] == "settled"


# ------------------------------------------------------------ the relay plan

def test_relay_plan_continues_while_the_worker_is_in_flight(tmp_path):
    """Scenario: an open chain's latest worker segment ends without a
    terminal → the relay names continue and the handoff the next
    segment must read."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    _worker_status(ws, "C-001", "in-progress")
    assert rc.append_step(ws, rid, {"step_id": "st-1"}) is True
    rollout_relay.write_handoff(ws, rid, {"note": "resume F001"})
    plan = rollout_relay.relay_plan(ws)
    assert plan is not None
    assert plan["rollout_id"] == rid
    assert plan["step"] == "continue"
    assert plan["handoff"]["note"] == "resume F001"


def test_relay_plan_verifies_when_the_work_ended_unverified(tmp_path):
    """Scenario: the chain's work is complete and unverified (the
    worker session ended, the claim never went terminal) → verify."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    assert rc.append_step(ws, rid, {"step_id": "st-1"}) is True
    _worker_status(ws, "C-001", "done")
    plan = rollout_relay.relay_plan(ws)
    assert plan is not None
    assert plan["step"] == "verify"


def test_relay_plan_settles_once_verification_is_recorded(tmp_path):
    """Scenario: once verification is recorded (the claim terminal) the
    relay step is settle."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    assert rc.append_step(ws, rid, {"step_id": "st-1"}) is True
    _worker_status(ws, "C-001", "done")
    _register(ws, [{"id": "C-001", "status": "PROVEN"}])
    plan = rollout_relay.relay_plan(ws)
    assert plan is not None
    assert plan["step"] == "settle"


def test_relay_plan_returns_none_without_an_open_chain(tmp_path):
    """No open chain = no relay step (the loop may decide a new chain)."""
    ws = _bare_ws(tmp_path)
    assert rollout_relay.relay_plan(ws) is None


def test_a_settled_relay_yields_no_relay_step(tmp_path):
    """Settlement reaches the done state: the loop no longer emits a
    relay step for it (relay_plan None even while the chain reads)."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)
    assert rollout_relay.mark_settled(ws, rid)["marked"] is True
    assert rollout_relay.relay_plan(ws) is None


# ------------------------------------------------------- the settle marking

def _dispatch(ws: Path, claim: str, family: str = "static-symbolic") -> str:
    """The real dispatch transaction (journal + launch stash + register
    flip) and the chain it opens through the real hook helper — the
    settle pass settles only claims with a committed dispatch."""
    import claims_store
    import worker_budget_sinks
    payload = {"kunglao_dispatch": {
        "version": 1, "claim": claim, "tier": 1, "tools": ["Bash"],
        "method_family": family, "action_type": "dispatch"}}
    prompt = ("# dispatch\n\n```json\n"
              + json.dumps({"kunglao_dispatch": payload["kunglao_dispatch"]})
              + "\n```\n")
    intent = claims_store.begin_dispatch(
        ws, claim, actor="relay-test", tier=1, prompt=prompt,
        method_family=family, branch_budget={"wall_s": 600, "retries": 1})
    assert intent.ok, intent.reason
    commit = claims_store.commit_dispatch(ws, claim)
    assert commit.ok, commit.reason
    did = str(commit.journal_id)
    recorded = worker_budget_sinks._qcell_record_dispatch(
        {"workspace": str(ws)}, prompt, claim, "kunglao-worker",
        dispatch_id=did)
    assert recorded is True
    return did


class TestSettleMarking:
    def _terminal_ws(self, tmp_path: Path, status: str,
                     fact_status: str | None = None) -> Path:
        ws = _bare_ws(tmp_path)
        _dispatch(ws, "C-001")
        _worker_status(ws, "C-001", "done")
        if fact_status is not None:
            from _factories import write_certified_fact
            write_certified_fact(ws, "F-1", "C-001", status=fact_status)
        _register(ws, [{"id": "C-001", "status": status}])
        return ws

    def test_the_settle_pass_marks_the_relay_settled(self, tmp_path):
        """Scenario: the chain's round credit settles → the relay reaches
        its done state (settled + settled_ts) after the close face — and
        no relay step follows."""
        ws = self._terminal_ws(tmp_path, "PROVEN")
        rid = rc.chains(ws)[0]["chain_id"]
        assert rollout_relay.relay_plan(ws)["step"] == "settle"
        out = settle_round_credit.run(ws)
        assert out["settled"] == 1
        rec = rollout_relay.read_relay(ws, rid)
        assert rec["settled"] is True
        assert rec["settled_ts"]
        assert rollout_relay.relay_plan(ws) is None  # done — no relay step

    def test_the_settle_marking_is_idempotent(self, tmp_path):
        """A re-run pass re-marks nothing loudly: the settled record is
        untouched (same settled_ts, no churn)."""
        ws = self._terminal_ws(tmp_path, "PROVEN")
        rid = rc.chains(ws)[0]["chain_id"]
        settle_round_credit.run(ws)
        first = rollout_relay.read_relay(ws, rid)
        out = rollout_relay.mark_settled(ws, rid)
        assert out["marked"] is True
        assert out["reason"] == "already-settled"
        assert rollout_relay.read_relay(ws, rid) == first

    def test_an_open_chain_of_an_unsettled_claim_stays_relaying(
            self, tmp_path):
        """A pending rule-out route leaves the chain open — its relay
        stays live (the loop keeps emitting its step)."""
        ws = self._terminal_ws(tmp_path, "NEGATIVE", fact_status="NEGATIVE")
        out = settle_round_credit.run(ws)
        assert out["pending_no_mass"] == ["C-001"]
        rid = rc.chains(ws)[0]["chain_id"]
        assert rollout_relay.read_relay(ws, rid)["settled"] is False
        assert rollout_relay.relay_plan(ws) is not None  # still relaying


def test_mark_settled_is_fail_open_and_never_silent(tmp_path,
                                                    monkeypatch, capsys):
    """Persistence failure on the settle mark: ONE canonical warn and a
    failed receipt — never a raise into the settle pass, never a silent
    drop."""
    ws = _bare_ws(tmp_path)
    rid = _open_chain(ws)

    def broken_write(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(rollout_relay, "_atomic_write_json", broken_write)
    out = rollout_relay.mark_settled(ws, rid)
    assert out["marked"] is False
    assert "error:" in str(out.get("reason"))
    err = capsys.readouterr().err
    assert "rollout_relay.mark_settled" in err  # the canonical warn fired
    # the record on disk is untouched (no half-written settled state)
    assert rollout_relay.read_relay(ws, rid)["settled"] is False


def test_mark_settled_on_an_absent_relay_is_an_honest_no_op(tmp_path):
    """A chain with no relay record (a pre-relay mint) marks nothing —
    reason names the gap, no warn spam."""
    ws = _bare_ws(tmp_path)
    out = rollout_relay.mark_settled(ws, "rl-404")
    assert out["marked"] is False
    assert out["reason"] == "no-relay"