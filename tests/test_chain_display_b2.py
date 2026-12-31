# -*- coding: utf-8 -*-
"""tests/test_chain_display_b2.py — Card B2's display contract (Python faces).

The HUD producer (policy_state projection) + the TUI chain narrative
(rl_digest chain-granular faces + the <=16-line settle snapshot).

Fixtures are real rows through public faces only: the dispatch
transaction opens the chain (begin_dispatch + commit + the ALLOW-tail
observation), the step join and terminal back-fill ride the real
rollout_chain faces, the credit series rides the real strategy-store
credit face, the rejects ride the real dispatch-reject ledger. No mocks
of the faces under test.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest  # noqa: F401 — the suite's runner import

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import dispatch_reject  # noqa: E402
from rlvr import launch_stash  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import rollout_chain as rc  # noqa: E402
from rlvr import step_ledger as sl  # noqa: E402

import claims_store  # noqa: E402
import worker_budget_sinks  # noqa: E402
from _factories import write_claims_register  # noqa: E402
import _rl_e2e  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")


def _bare_ws(tmp_path: Path,
             statement: str | None = "找到 AES SBOX 的位置") -> Path:
    """The production-shaped workspace with TWO OPEN claims; C-001's
    register row carries the plain-language statement the chain-open
    line joins (statement=None -> the row omits it, the honest-gap
    variant)."""
    ws = _rl_e2e.build_workspace(tmp_path, seed=0, n_claims=1)
    row_c1 = {"id": "C-001", "status": "OPEN", "answers_question": "pq1"}
    if statement is not None:
        row_c1["statement"] = statement
    claims = [row_c1,
              {"id": "C-002", "status": "OPEN", "answers_question": "pq1"}]
    write_claims_register(ws, claims)
    return ws


def _envelope_prompt(claim: str, family: str = "aes-kdf",
                     action: str = "dispatch") -> str:
    payload = {"kunglao_dispatch": {
        "version": 1, "claim": claim, "tier": 1, "tools": ["Bash"],
        "method_family": family, "action_type": action}}
    return ("# dispatch\n\n```json\n"
            + json.dumps({"kunglao_dispatch": payload["kunglao_dispatch"]})
            + "\n```\n")


def _dispatch(ws: Path, claim: str = "C-001", family: str = "aes-kdf",
              action: str = "dispatch") -> str:
    """The real dispatch transaction + the chain it opens (the ALLOW-tail
    observation face opens the chain)."""
    intent = claims_store.begin_dispatch(
        ws, claim, actor="b2-test", tier=1,
        prompt=_envelope_prompt(claim, family, action),
        method_family=family,
        branch_budget={"wall_s": 3600, "retries": 1})
    assert intent.ok, intent.reason
    commit = claims_store.commit_dispatch(ws, claim)
    assert commit.ok, commit.reason
    out = worker_budget_sinks._qcell_record_dispatch(
        {"workspace": str(ws)}, _envelope_prompt(claim, family, action),
        claim, "kunglao-worker", dispatch_id=str(commit.journal_id))
    assert out is True
    return str(commit.journal_id)


def _step_row(ws: Path, step_id: str, claim: str = "C-001") -> None:
    sl.record_step_grain(ws, {
        "schema": "step-record/2", "ts": "2026-12-01T00:01:00Z",
        "session_id": "sess-b2", "step_id": step_id, "claim_ref": claim,
        "tool_calls": 2, "call_ids": ["h1", "h2"],
        "first_ts": "2026-12-01T00:00:00Z",
        "last_ts": "2026-12-01T00:01:00Z", "duration_ms": 60000.0,
        "agent_id": None})


def _receipt(ws: Path, claim: str = "C-001") -> None:
    """A plan-receipt/1 row so the projection has a decision to project."""
    row = {"schema": "plan-receipt/1", "ts": _iso(NOW), "claim": claim,
           "state_signature": "sig-" + "a" * 12,
           "admitted": [f"dispatch/{claim}"], "chosen": f"dispatch/{claim}",
           "candidates": {f"dispatch/{claim}": {
               "action_kind": "dispatch", "cost": 1.0, "ratio": 3.5,
               "theta": 0.7, "alpha": 2.0, "beta": 1.0}}}
    p = ws / "runs" / "plan-receipts.jsonl"
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _snapshot_row(ws: Path, decision: str = "dispatch") -> None:
    """One convergence-ledger snapshot row — the round axis advances."""
    row = {"decision": decision, "open_count": 1, "ts": _iso(NOW)}
    with (ws / ".convergence_ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


# ==================== A. the HUD producer (projection) ====================

class TestProjectionChainFields:
    def test_projection_gains_the_b2_fields_additively(self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        # the projection's original keys are byte-untouched
        for key in ("schema", "round", "ts", "claim", "receipt_ts",
                    "candidates", "admitted", "chosen", "posterior",
                    "receipt_key"):
            assert key in doc, f"original key {key} missing"
        assert doc["schema"] == "policy-state/1"
        # the B2 additive fields
        for key in ("chain", "workers", "budget", "health", "activity"):
            assert key in doc, f"B2 field {key} missing"

    def test_chain_field_joins_the_open_chain(self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _step_row(ws, "st-1")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        chain = doc["chain"]
        assert chain["chain_id"] == "rl-1"
        assert chain["family"] == "aes-kdf"
        assert chain["action"] == "dispatch"
        assert chain["steps_done"] == 1
        assert chain["plan"] == []

    def test_chain_field_is_none_without_an_open_chain(self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert doc["chain"] is None

    def test_budget_priced_from_the_launch_stash_declared_wall(
            self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        # the declared branch budget rides the real launch stash
        doc_stash = launch_stash.record_launch(
            ws, "C-001", "dispatch", branch_budget={"wall_s": 600},
            dispatch_id="d-b2")
        assert doc_stash is not None
        # a chain opened 600s before the projection clock -> 100% of the
        # declared wall
        assert rc.open(ws, claim="C-001", method_family="aes-kdf",
                       action="dispatch", params=None, dispatch_id="d-b2",
                       agent="kunglao-worker",
                       ts=_iso(NOW - timedelta(seconds=600)))["appended"]
        _receipt(ws)
        assert policy_state.run_face(ws, now=NOW) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert doc["budget"]["pct"] == 100
        assert doc["budget"]["cap_s"] == 600

    def test_workers_count_the_active_status_files(self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        (ws / "runs" / "worker-status-w1.md").write_text(
            "status: working\nclaim: C-001\nstep: probing\n",
            encoding="utf-8")
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert doc["workers"]["active"] >= 1

    def test_health_reject_flag_counts_the_streak(self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        # the reject stamps JUST AFTER the dispatch's allow row, so the
        # feedback face reads it fresh regardless of the host clock
        row = dispatch_reject.build_reject_row(
            claim="C-001", reason="budget", detail="over cap",
            ts=_iso(datetime.now(timezone.utc) + timedelta(seconds=2)))
        out = dispatch_reject.append_reject(ws, row)
        assert out["appended"] is True
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        reject = doc["health"]["reject"]
        assert reject["n"] == 1
        assert reject["max"] == dispatch_reject.REJECT_RETRY_MAX
        assert reject["reason"] == "budget"

    def test_health_frozen_flag_tracks_the_degenerate_series(
            self, tmp_path):
        import policy_state
        from rlvr import posterior_bank as pb
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        for _ in range(5):
            out = pb.PosteriorBank(ws).append_workspace_credit_row(
                method_family="aes-kdf", status="SETTLED_GREEN",
                credit=0.5, claim="C-001", dispatch_id="d-b2",
                credit_kind="step")
            assert out["appended"] is True
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert doc["health"]["frozen"] is True
        # the flag vanishes when the condition resolves (a distinct credit)
        out = pb.PosteriorBank(ws).append_workspace_credit_row(
            method_family="aes-kdf", status="SETTLED_GREEN",
            credit=1.0, claim="C-001", dispatch_id="d-b2",
            credit_kind="step")
        assert out["appended"] is True
        assert policy_state.run_face(ws, now=NOW + timedelta(minutes=1)) \
            is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert doc["health"]["frozen"] is False

    def test_health_censored_marker_from_the_settled_row(
            self, tmp_path):
        import policy_state
        from rlvr import ledger as rl
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        rl.record(ws, kind="round_credit", anchor="C-001", signals=[
            {"type": "round_credit_signal", "source": "scalar_settlement",
             "value": {"credited": 0, "demoted": 0, "waste": 0},
             "ts": _iso(NOW)}])
        rl.settle(ws, "round_credit/C-001", {
            "reward": 0.0, "band": "SETTLED_CREDIT", "rule_id": "unit",
            "evidence_refs": ["creator:C-001"],
            "censored": {"class": "infrastructure_failure",
                         "reason": "env-broken"}})
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert "C-001" in doc["health"]["censored"]

    def test_activity_pending_row_when_tick_summary_absent(
            self, tmp_path):
        """The tick-summary face is not in this base: the activity join
        renders the
        explicit pending row (the mock-harness precedent) — never a
        fabricated value, and the stub activates when the merge lands."""
        import policy_state
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        doc = json.loads((ws / "runs" / "policy-state.json")
                         .read_text(encoding="utf-8"))
        assert doc["activity"]["status"] == "pending"

    def test_projection_dedup_holds_on_a_chainless_workspace(
            self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _receipt(ws)
        assert policy_state.run_face(ws, now=NOW) is True
        first = (ws / "runs" / "policy-state.json").read_text(
            encoding="utf-8")
        assert policy_state.run_face(ws, now=NOW + timedelta(minutes=5)) \
            is False
        assert (ws / "runs" / "policy-state.json").read_text(
            encoding="utf-8") == first

    def test_projection_rewrites_when_chain_state_moves(self, tmp_path):
        import policy_state
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _receipt(ws)
        assert policy_state.run_face(ws) is True
        first = (ws / "runs" / "policy-state.json").read_text(
            encoding="utf-8")
        _step_row(ws, "st-1")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
        assert policy_state.run_face(ws, now=NOW + timedelta(minutes=5)) \
            is True, "a new step join must refresh the HUD seam"
        second = (ws / "runs" / "policy-state.json").read_text(
            encoding="utf-8")
        assert second != first


# ==================== B. the TUI chain narrative ====================

class TestChainNarrative:
    def test_chain_open_line_carries_the_charter_fields(self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        lines = rl_digest.chain_lines(ws, now=NOW)
        assert any(l.startswith("▶ rl-1 ") for l in lines), lines
        open_line = next(l for l in lines if l.startswith("▶ rl-1 "))
        assert "解决「找到 AES SBOX 的位置」" in open_line
        assert "(C-001 · aes-kdf · R" in open_line
        assert lines[0].startswith("▶ "), "the open line leads the block"

    def test_open_line_without_a_statement_names_the_claim_only(
            self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path, statement=None)
        _dispatch(ws)
        lines = rl_digest.chain_lines(ws, now=NOW)
        open_line = next(l for l in lines if l.startswith("▶ rl-1 "))
        assert "解决「C-001」" in open_line

    def test_step_lines_render_joined_steps_with_the_done_glyph(
            self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _step_row(ws, "st-1")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
        lines = rl_digest.chain_lines(ws, now=NOW)
        joined = "\n".join(lines)
        assert "✓ s1 st-1" in joined

    def test_plan_stages_render_glyphs_and_the_plan_line(
            self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        assert rc.open(ws, claim="C-002", method_family="strings-first",
                       action="dispatch", params=None, dispatch_id="d-c2",
                       agent="kunglao-worker",
                       plan=["probe", "derive", "verify"])["appended"]
        lines = rl_digest.chain_lines(ws, now=NOW)
        block = rl_digest.chain_block(ws, chain_id="rl-2", now=NOW)
        joined = "\n".join(lines)
        assert "plan  probe → derive → verify" in joined
        assert "▶ s1 probe" in joined
        assert "○ s2 derive" in joined
        assert "○ s3 verify" in joined
        assert block[0].startswith("▶ rl-2 ")

    def test_step_throttle_same_round_suppressed(self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _step_row(ws, "st-1")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
        first = rl_digest.chain_lines(ws, now=NOW)
        assert first, "the first emit prints the chain narrative"
        again = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=1))
        assert again == [], \
            "the same round + unchanged content stays silent"
        _snapshot_row(ws)  # the round axis advances
        third = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=2))
        assert third == [], \
            "a new round with UNCHANGED content dedups (content-hash)"

    def test_new_step_re_emits_in_a_new_round(self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        _step_row(ws, "st-1")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
        assert rl_digest.chain_lines(ws, now=NOW)
        _snapshot_row(ws)
        _step_row(ws, "st-2")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-2"}) is True
        lines = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=1))
        assert any("s2" in l for l in lines), lines

    def test_new_open_prints_in_the_same_round(self, tmp_path):
        """Open is never round-throttled: a chain minted after the first
        emit prints immediately, same round."""
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        assert rl_digest.chain_lines(ws, now=NOW)
        assert rc.open(ws, claim="C-002", method_family="strings-first",
                       action="dispatch", params=None, dispatch_id="d-c2",
                       agent="kunglao-worker")["appended"]
        lines = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=1))
        assert any(l.startswith("▶ rl-2 ") for l in lines), lines


class TestSettleFace:
    def _settled_chain(self, tmp_path, ws: Path | None = None) -> Path:
        import rl_digest
        ws = ws or _bare_ws(tmp_path)
        _dispatch(ws)
        # one banked step credit (above the information-option band, so
        # it is real fold mass the decomposition can join)
        out = q_cells.observe_step_credit(ws, "C-001", 0.5,
                                          method_family="aes-kdf")
        assert out.get("appended") is True, out
        _step_row(ws, "st-1")
        assert rc.append_step(ws, "rl-1", {"step_id": "st-1"}) is True
        rl_digest.chain_lines(ws, now=NOW)  # consume the open+step emits
        from rlvr import ledger as rl
        rl.record(ws, kind="round_credit", anchor="C-001", signals=[
            {"type": "round_credit_signal", "source": "scalar_settlement",
             "value": {"credited": 1, "demoted": 0, "waste": 0},
             "ts": _iso(NOW)}])
        rl.settle(ws, "round_credit/C-001", {
            "reward": 2.01, "band": "SETTLED_CREDIT", "rule_id": "unit",
            "evidence_refs": ["creator:C-001"],
            "credit_units": 2.01})
        assert rc.close(ws, "rl-1", "solved",
                        learned_ref="card-77") is True
        return ws

    def test_settle_line_carries_polarity_pointer_and_posterior_move(
            self, tmp_path):
        import rl_digest
        ws = self._settled_chain(tmp_path)
        lines = rl_digest.chain_lines(ws, now=NOW)
        settle = [l for l in lines if "settle C-001" in l]
        assert settle, lines
        assert "✓" in settle[0] and "SOLVED" in settle[0]
        assert "学到" in settle[0]
        assert "cell α" in settle[0] and "→" in settle[0]

    def test_settle_snapshot_is_hard_capped_at_16_lines(self, tmp_path):
        import rl_digest
        ws = self._settled_chain(tmp_path)
        for i in range(8):  # flood the steps -> the cap must still hold
            sid = f"st-x{i}"
            _step_row(ws, sid)
            rc.append_step(ws, "rl-1", {"step_id": sid})
        snap = rl_digest.settle_snapshot(ws, "rl-1", now=NOW)
        assert 0 < len(snap) <= 16, snap
        assert snap[0].startswith("▶ rl-1 ")
        assert any("ladder" in l for l in snap), snap

    def test_settle_snapshot_joins_the_settle_decomposition(
            self, tmp_path):
        import rl_digest
        ws = self._settled_chain(tmp_path)
        snap = rl_digest.settle_snapshot(ws, "rl-1", now=NOW)
        ladder = next(l for l in snap if "ladder" in l)
        assert "2.01" in ladder
        assert "step 0.5" in ladder
        assert "residual" in ladder
        assert "→ cell" in ladder

    def test_settle_snapshot_joins_the_tick_summary_without_a_judge_row(
            self, tmp_path):
        import rl_digest
        ws = self._settled_chain(tmp_path)
        snap = rl_digest.settle_snapshot(ws, "rl-1", now=NOW)
        assert any("tick" in l and "pending" in l for l in snap), snap
        assert not any("judge" in l for l in snap), \
            "the judge stub retired — no judge-bonus row renders"

    def test_settle_content_dedup_but_new_settle_reprints(self, tmp_path):
        import rl_digest
        ws = self._settled_chain(tmp_path)
        first = rl_digest.chain_lines(ws, now=NOW)
        assert any("settle C-001" in l for l in first)
        again = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=1))
        assert not any("settle C-001" in l for l in again), \
            "unchanged settle content dedups"
        # a NEW settle event (a fresh settled row) re-prints in the same
        # round — settle is never ROUND-throttled
        from rlvr import ledger as rl
        rl.record(ws, kind="round_credit", anchor="C-002", signals=[
            {"type": "round_credit_signal", "source": "scalar_settlement",
             "value": {"credited": 0, "demoted": 0, "waste": 0},
             "ts": _iso(NOW)}])
        rl.settle(ws, "round_credit/C-002", {
            "reward": 0.5, "band": "SETTLED_CREDIT", "rule_id": "unit",
            "evidence_refs": ["creator:C-002"], "credit_units": 0.5})
        assert rc.open(ws, claim="C-002", method_family="aes-kdf",
                       action="dispatch", params=None, dispatch_id="d-c2",
                       agent="kunglao-worker")["appended"] is True
        assert rc.close(ws, "rl-2", "failed") is True
        lines = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=2))
        assert any("settle C-002" in l for l in lines), lines

    def test_failed_settle_renders_the_cross_glyph(self, tmp_path):
        import rl_digest
        ws = _bare_ws(tmp_path)
        _dispatch(ws)
        rl_digest.chain_lines(ws, now=NOW)
        assert rc.close(ws, "rl-1", "failed") is True
        lines = rl_digest.chain_lines(ws, now=NOW + timedelta(minutes=1))
        settle = [l for l in lines if "settle C-001" in l]
        assert settle and "✗" in settle[0]

    def test_transcript_block_joins_digest_and_chain_lines(
            self, tmp_path):
        import rl_digest
        import yaml
        ws = self._settled_chain(tmp_path)
        # the strategy object in force (the compose single-point's
        # on-disk shape) so the digest line leads the block
        directory = ws / "runs" / "round-strategy"
        directory.mkdir(parents=True, exist_ok=True)
        obj = {"schema": "round-strategy/1", "tick": 3, "ts": _iso(NOW),
               "dispatch": {"method_lead": "aes-kdf"}, "content_hash": "0"}
        (directory / "tick-0003.yaml").write_text(
            yaml.safe_dump(obj, sort_keys=True), encoding="utf-8")
        block = rl_digest.emit_transcript(ws, now=NOW)
        assert block.startswith("RL: lead="), "the digest line leads"
        assert "settle C-001" in block
        assert any(l.startswith("  ladder") for l in block.split("\n")), \
            "the pending settle rides its snapshot"
