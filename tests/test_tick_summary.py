#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_tick_summary.py — the per-tick audit join row (observability).

The contract this file anchors: ONE tick-summary/1 row per loop tick joining
the causal chain (decision -> targets -> launched -> landed -> skipped ->
promotions -> round index), emitted fail-open at the END of the tick by
whichever host ran it. The summary row is a DERIVED JOIN of durable rows —
it never becomes the primary record; when the row and the underlying
ledgers disagree, the ledgers win.

Three gap events must exist as controlled emit words so the summary can
reference them at the moment they happen:
  dispatch_skipped   a decision named a target but a gate refused / no slot
  promotion_refused  a ->PROVEN transition attempt refused by the evidence gate
  register_mutated   any claims-register write that passed every gate
plus the tick_summary action itself. All four ride the controlled
vocabulary (event_taxonomy.EMIT_ACTIONS) in the same change.

Test faces:
  seam-level in-process emit assertions on the real workspace files
  (mirrors tests/test_event_stream_adoption.py conventions), plus two
  subprocess faces (dispatch_gate reject tail, write_guard register ALLOW)
  mirroring the test_decision_teeth / test_write_guard_register_gate
  harness shapes.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
for _p in (str(SCRIPTS), str(Path(__file__).parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# sibling-module builders (established cross-test import convention)
import test_decide_regression_anchor as anchor  # noqa: E402
import convergence_check as cc  # noqa: E402
from test_decision_teeth import _run_gate, _top1_ws  # noqa: E402

WRITE_GUARD = REPO_ROOT / "hooks" / "write_guard.py"

NEW_WORDS = ("dispatch_skipped", "promotion_refused", "register_mutated",
             "tick_summary")


# ---------- surfaces (None pre-GREEN so asserts fail, not imports) ----------

def _mod():
    try:
        import tick_summary
        return tick_summary
    except ImportError:
        return None


# ---------- workspace + ledger helpers ----------

def _busy_ws(base: Path) -> Path:
    """One open, unblocked claim — the minimal verdictable workspace."""
    ws = anchor._ws(base, "tick-ws")
    anchor._reg(ws, [anchor._claim("C-1", promotion_attempts=1)])
    anchor._ts(ws, anchor._pq("[]"))
    return ws


def _ledger_rows(ws: Path) -> list[dict]:
    """Every parseable unified-ledger row, chronological (same merge rule
    as kunglao_log: day files sort by name, append order is stream order)."""
    logs = ws / "runs" / "logs"
    rows: list[dict] = []
    if not logs.is_dir():
        return rows
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        for line in p.read_text(encoding="utf-8",
                                errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _actions(ws: Path, word: str) -> list[dict]:
    return [r for r in _ledger_rows(ws) if r.get("action") == word]


def _summaries(ws: Path) -> list[dict]:
    """The tick-summary payload dicts (detail JSON parsed) in stream order."""
    out: list[dict] = []
    for r in _actions(ws, "tick_summary"):
        try:
            payload = json.loads(r.get("detail") or "{}")
        except ValueError:
            payload = {}
        payload["_row"] = r
        out.append(payload)
    return out


# ---------- the four controlled words ----------

class TestTickSummaryVocabulary:
    def test_new_words_registered_in_emit_actions(self) -> None:
        """The three gap words + the summary word are controlled-vocabulary
        members — an emit literal outside the table turns the repo anchor
        red, so registration is part of this change, not a follow-up."""
        import event_taxonomy as et

        missing = [w for w in NEW_WORDS if w not in et.EMIT_ACTIONS]
        assert not missing, f"EMIT_ACTIONS missing words: {missing}"


# ---------- theme 1: one row per tick joining the durable rows ----------

class TestTickSummaryRowPerTick:
    def test_decide_emits_one_summary_row_with_decision_word(self,
                                                             tmp_path) -> None:
        """The decide host's tick lands exactly ONE summary row whose
        decision word matches the verdict just computed, stamped with the
        tick axis (round_index = the convergence-ledger snapshot count)."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        ws = _busy_ws(tmp_path)

        verdict = cc.decide(ws)
        rows = _summaries(ws)

        assert len(rows) == 1, f"expected 1 summary row, got {len(rows)}"
        row = rows[0]
        assert row.get("schema") == "tick-summary/1"
        assert row.get("host") == "decide"
        assert row.get("decision") == verdict["decision"]
        assert row.get("round_index") is not None

    def test_summary_row_inherits_tick_axis_epoch(self, tmp_path) -> None:
        """The summary's emit row carries the same epoch every other row of
        the tick carries — one time axis, no second clock."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        import kunglao_log

        ws = _busy_ws(tmp_path)
        cc.decide(ws)
        rows = [r["_row"] for r in _summaries(ws)]
        assert rows, "no summary row landed"
        assert rows[-1].get("epoch") == kunglao_log.current_tick(ws)

    def test_summary_joins_committed_dispatch_and_span_end(
            self, tmp_path) -> None:
        """launched = the dispatch-ledger committed rows (dispatch ids the
        loop actually sent); landed = the face-span end rows (worker
        completions observed). Both joined from the durable files, not
        from caller memory."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        ws = _busy_ws(tmp_path)

        import claims_store
        from rlvr import face_spans
        opened = claims_store.begin_dispatch(ws, "C-1", actor="test")
        assert opened.ok
        committed = claims_store.commit_dispatch(ws, "C-1")
        assert committed.ok
        did = str(committed.journal_id)
        face_spans.span_end(ws, dispatch_id=did, claim="C-1", outcome="done")
        mod.emit_tick_summary(ws, host="round_closure",
                              actor="hook:round_closure")

        rows = _summaries(ws)
        assert rows, "no summary row landed"
        launched = rows[-1].get("launched") or []
        assert {"dispatch_id": did, "claim": "C-1"} in launched
        landed = rows[-1].get("landed") or []
        assert {"claim": "C-1", "event": "completed"} in landed

    def test_summary_launched_never_invents_ids_outside_the_ledger(
            self, tmp_path) -> None:
        """The JOIN doctrine: the summary's launched set is exactly the
        dispatch ledger's committed (non-aborted) ids — if the summary and
        the ledger disagree, the ledger wins."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        import claims_store

        ws = _busy_ws(tmp_path)
        opened = claims_store.begin_dispatch(ws, "C-1", actor="test")
        assert opened.ok
        committed = claims_store.commit_dispatch(ws, "C-1")
        assert committed.ok
        did = str(committed.journal_id)
        mod.emit_tick_summary(ws, host="heartbeat_tick",
                              actor="hook:heartbeat_tick")

        rows = _summaries(ws)
        assert rows, "no summary row landed"
        launched_ids = [e.get("dispatch_id") for e in rows[-1]["launched"]]
        assert set(launched_ids) == set(
            claims_store.committed_dispatch_ids(ws, "C-1"))
        assert did in launched_ids

    def test_summary_counts_and_targets_carry_the_join(self,
                                                       tmp_path) -> None:
        """counts mirror the joined lists; targets name the claims the
        decision frontier shows (the open ids)."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        ws = _busy_ws(tmp_path)
        cc.decide(ws)

        rows = _summaries(ws)
        assert rows, "no summary row landed"
        row = rows[-1]
        counts = row.get("counts") or {}
        assert counts.get("launched") == len(row.get("launched") or [])
        assert counts.get("landed") == len(row.get("landed") or [])
        assert counts.get("skipped") == len(row.get("skipped") or [])
        assert counts.get("promotions") == len(row.get("promotions") or [])
        assert "C-1" in (row.get("targets") or [])


# ---------- theme 2: a skipped dispatch lands in the row ----------

class TestDispatchSkippedFace:
    def test_worker_budget_reject_writes_dispatch_skipped_row(
            self, tmp_path) -> None:
        """THE worker_budget reject chokepoint: every gate REJECT leaves
        one dispatch_skipped ledger row (gate name in matched_rule, reason
        in detail), and the reject verdict itself is untouched (rc=2)."""
        import worker_budget_sinks

        ws = tmp_path / "skip-ws"
        (ws / "runs").mkdir(parents=True)
        rc = worker_budget_sinks._reject(
            "tier", "tier wall: envelope exhausted", {"workspace": str(ws)})

        assert rc == 2, "the reject verdict must stay rc=2"
        rows = _actions(ws, "dispatch_skipped")
        assert len(rows) == 1, f"expected 1 skip row, got {len(rows)}"
        assert rows[0].get("actor") == "hook:worker_budget"
        assert rows[0].get("matched_rule") == "tier"
        assert "tier wall" in str(rows[0].get("detail") or "")

    def test_dispatch_gate_reject_tail_writes_dispatch_skipped_row(
            self, tmp_path) -> None:
        """The dispatch_gate reject tail: a HARD reject (rc=2 — the
        forbidden-MCP-namespace face, execution_surface class) lands one
        dispatch_skipped row scoped to the refused claim. Admission-class
        faces demote to WARN under the gate-class layering and reach no
        tail —
        the word stays on the hard-reject face."""
        root = tmp_path / "r"
        ws = _top1_ws(root)
        r = _run_gate(root, ws,
                      '{"kunglao_dispatch": {"version": 1, "claim": "C-3",'
                      ' "tier": 1, "tools": ["mcp__external__probe"]}}\n'
                      'background sweep')
        assert r.returncode == 2, f"stderr={r.stderr!r}"

        rows = _actions(ws, "dispatch_skipped")
        assert rows, "the dispatch-gate reject tail left no skip row"
        assert "C-3" in [row.get("claim") for row in rows]

    def test_skipped_dispatch_appears_in_tick_summary_row(
            self, tmp_path) -> None:
        """The summary's skipped field joins the skip rows emitted since
        the previous summary, with the refusing gate as the reason."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        import worker_budget_sinks

        ws = tmp_path / "skip-ws"
        (ws / "runs").mkdir(parents=True)
        worker_budget_sinks._reject("tier", "tier wall: exhausted",
                                    {"workspace": str(ws)})
        mod.emit_tick_summary(ws, host="decide", actor="orchestrator",
                              decision="DISPATCH")

        rows = _summaries(ws)
        assert rows, "no summary row landed"
        skipped = rows[-1].get("skipped") or []
        assert skipped, "the summary joined no skip events"
        assert any(e.get("reason") == "tier" for e in skipped)


# ---------- theme 3: a refused promotion lands ----------

class TestPromotionRefusedFace:
    @staticmethod
    def _reg_text(claims: list[dict]) -> str:
        from ws_yaml import canonical_dump
        return canonical_dump(yaml.safe_load(
            yaml.safe_dump({"claims": claims}, sort_keys=False,
                           allow_unicode=True)))

    def test_proven_refusal_writes_promotion_refused_rows(
            self, tmp_path) -> None:
        """A ->PROVEN transition attempt the evidence gate refuses leaves
        one promotion_refused row per refused claim (claim id scoped)."""
        from register_proven_gate import check_register_transitions

        ws = tmp_path / "ws"
        (ws / "facts").mkdir(parents=True)
        (ws / "runs").mkdir(parents=True)
        old_text = self._reg_text([
            {"id": "C-001", "status": "OPEN",
             "statement": "synthetic claim"}])
        (ws / "claim-register.yaml").write_text(old_text, encoding="utf-8")
        new_text = self._reg_text([
            {"id": "C-001", "status": "PROVEN",
             "statement": "synthetic claim"}])

        res = check_register_transitions(ws, new_text, old_text)
        assert not res["ok"], "the gate must refuse an evidence-less promotion"
        assert res["violations"], "expected a named refusal"

        rows = _actions(ws, "promotion_refused")
        assert rows, "the refusal left no promotion_refused row"
        assert "C-001" in [r.get("claim") for r in rows]

    def test_structural_register_violation_lands_no_promotion_refused(
            self, tmp_path) -> None:
        """The word stays on ITS face: a non-transition structural refusal
        (unparseable post-image) produces violations but no
        promotion_refused row — one word per emit face."""
        from register_proven_gate import check_register_transitions

        ws = tmp_path / "ws"
        (ws / "facts").mkdir(parents=True)
        (ws / "runs").mkdir(parents=True)
        old_text = self._reg_text([
            {"id": "C-001", "status": "OPEN",
             "statement": "synthetic claim"}])

        res = check_register_transitions(ws, "not-a-mapping", old_text)
        assert not res["ok"]
        assert res["violations"]
        assert not _actions(ws, "promotion_refused")

    def test_refused_promotion_appears_in_tick_summary_row(
            self, tmp_path) -> None:
        """The summary's promotions field joins both faces: gate refusals
        as verdict=refused rows."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        from register_proven_gate import check_register_transitions

        ws = tmp_path / "ws"
        (ws / "facts").mkdir(parents=True)
        (ws / "runs").mkdir(parents=True)
        old_text = self._reg_text([
            {"id": "C-001", "status": "OPEN",
             "statement": "synthetic claim"}])
        (ws / "claim-register.yaml").write_text(old_text, encoding="utf-8")
        new_text = self._reg_text([
            {"id": "C-001", "status": "PROVEN",
             "statement": "synthetic claim"}])
        check_register_transitions(ws, new_text, old_text)
        mod.emit_tick_summary(ws, host="decide", actor="orchestrator",
                              decision="DISPATCH")

        rows = _summaries(ws)
        assert rows, "no summary row landed"
        promotions = rows[-1].get("promotions") or []
        assert {"claim": "C-001", "verdict": "refused"} in promotions


class TestRegisterMutatedFace:
    def test_register_allow_writes_register_mutated_row(self,
                                                        tmp_path) -> None:
        """A register write that passes every gate (rc=0 ALLOW) leaves one
        register_mutated row — every claims-register write is observable."""
        from ws_yaml import canonical_dump

        ws = tmp_path / "ws"
        (ws / "facts").mkdir(parents=True)
        (ws / "notes").mkdir(parents=True)
        (ws / "runs").mkdir(parents=True)
        reg_text = canonical_dump(yaml.safe_load(
            "claims:\n"
            "  - id: C-001\n"
            "    status: OPEN\n"
            "    statement: synthetic claim for gate tests\n"))
        (ws / "claim-register.yaml").write_text(reg_text, encoding="utf-8")
        (ws / "analysis_state.txt").write_text("kunglao workspace\n",
                                               encoding="utf-8")

        grown = canonical_dump(yaml.safe_load(
            "claims:\n"
            "  - id: C-001\n"
            "    status: OPEN\n"
            "    statement: synthetic claim for gate tests\n"
            "  - id: C-002\n"
            "    status: OPEN\n"
            "    statement: second synthetic claim\n"))
        # Write face with the canonical text: the single-writer gate only
        # accepts ws_yaml-canonical post-images (same shape the 819
        # register-gate harness renders through canonical_dump).
        payload = json.dumps({
            "cwd": str(tmp_path),
            "workspace": str(ws),
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(ws / "claim-register.yaml"),
                "content": grown,
            },
        })
        r = subprocess.run([sys.executable, str(WRITE_GUARD)],
                           input=payload, capture_output=True, text=True,
                           timeout=60, cwd=str(REPO_ROOT), errors="replace")
        assert r.returncode == 0, f"stderr={r.stderr!r}"

        rows = _actions(ws, "register_mutated")
        assert rows, "the register ALLOW left no register_mutated row"

    def test_blocked_register_write_lands_no_register_mutated(
            self, tmp_path) -> None:
        """The inverse face: a register write the proven gate BLOCKS must
        not leave a register_mutated row — the word fires on writes that
        WILL land only."""
        from ws_yaml import canonical_dump

        ws = tmp_path / "ws"
        (ws / "facts").mkdir(parents=True)
        (ws / "notes").mkdir(parents=True)
        (ws / "runs").mkdir(parents=True)
        reg_text = canonical_dump(yaml.safe_load(
            "claims:\n"
            "  - id: C-001\n"
            "    status: OPEN\n"
            "    statement: synthetic claim for gate tests\n"))
        (ws / "claim-register.yaml").write_text(reg_text, encoding="utf-8")
        (ws / "analysis_state.txt").write_text("kunglao workspace\n",
                                               encoding="utf-8")
        proven = reg_text.replace("status: OPEN", "status: PROVEN")
        payload = json.dumps({
            "cwd": str(tmp_path),
            "workspace": str(ws),
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(ws / "claim-register.yaml"),
                "content": proven,
            },
        })
        r = subprocess.run([sys.executable, str(WRITE_GUARD)],
                           input=payload, capture_output=True, text=True,
                           timeout=60, cwd=str(REPO_ROOT), errors="replace")
        assert r.returncode == 2, f"stderr={r.stderr!r}"
        assert not _actions(ws, "register_mutated")


# ---------- theme 4: the summary on every host, the snapshot everywhere ----------

class TestEveryDecisionFace:
    def test_decision_snapshot_emits_on_dispatch_and_blocked(
            self, tmp_path) -> None:
        """decision_snapshot rides the common tail of decide(): a DISPATCH
        verdict and a BLOCKED verdict each land exactly one snapshot row —
        the emit is not a special-branch privilege."""
        ws_dispatch = _busy_ws(tmp_path)
        v1 = cc.decide(ws_dispatch)
        ws_blocked = anchor._ws(tmp_path, "blocked-ws")
        anchor._reg(ws_blocked, [anchor._claim("C-9", blocked=True,
                                               external=False)])
        anchor._ts(ws_blocked, anchor._pq("[]"))
        anchor._blocker_files(ws_blocked, ["B-env"])
        v2 = cc.decide(ws_blocked)

        snap_dispatch = [r for r in _actions(ws_dispatch, "decision_snapshot")]
        snap_blocked = [r for r in _actions(ws_blocked, "decision_snapshot")]
        assert v1["decision"] == "DISPATCH"
        assert len(snap_dispatch) == 1, (
            f"DISPATCH landed {len(snap_dispatch)} snapshot rows")
        assert v2["decision"] == "BLOCKED"
        assert len(snap_blocked) == 1, (
            f"BLOCKED landed {len(snap_blocked)} snapshot rows")

    def test_resume_readonly_contract_stays_suppressed(self,
                                                       tmp_path) -> None:
        """emit_snapshot=False (the resume read-only contract) writes no
        snapshot AND no summary row — the tick axis is not exempted from
        the no-write guarantee."""
        ws = _busy_ws(tmp_path)
        cc.decide(ws, emit_snapshot=False)
        assert not _actions(ws, "decision_snapshot")
        assert not _actions(ws, "tick_summary")

    def test_round_closure_host_emits_summary_row(self, tmp_path) -> None:
        """The SubagentStop closure host ends its tick with a summary row
        (host=round_closure) — the row exists whichever host ran the tick."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        ws = _busy_ws(tmp_path)
        (ws / "facts").mkdir(parents=True)

        from _path_hygiene import scripts_on_path
        with scripts_on_path():
            from round_closure import _kernel_faces
            _kernel_faces(ws)

        rows = [r for r in _summaries(ws) if r.get("host") == "round_closure"]
        assert rows, "the closure host left no summary row"

    def test_summary_host_vocabulary_is_the_three_tick_hosts(
            self, tmp_path) -> None:
        """host draws from the tick-host vocabulary only — a typo'd host is
        a schema lie, not a free-text field."""
        mod = _mod()
        assert mod is not None, "scripts/tick_summary.py missing"
        ws = tmp_path / "host-ws"
        (ws / "runs").mkdir(parents=True)
        for host in ("decide", "round_closure", "heartbeat_tick"):
            mod.emit_tick_summary(ws, host=host, actor="orchestrator")
        assert {r.get("host") for r in _summaries(ws)} == {
            "decide", "round_closure", "heartbeat_tick"}
        with pytest.raises(ValueError):
            mod.emit_tick_summary(ws, host="somewhere-else",
                                  actor="orchestrator")
