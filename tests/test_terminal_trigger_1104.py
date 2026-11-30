# -*- coding: utf-8 -*-
"""tests/test_terminal_trigger_1104.py — the mechanical trigger bus fix
(issue 1104, RC4 slice WP-R1 decision set).

The 1104 measured defect: terminal settlement was wired but never reached
in the real topology — 80 terminal claims, 1 workspace ever emitted a task
row. Three deterministic-trigger fixes, each with a "break it again"
injection test:

  store face   claims_store.apply (the transition layer) emits the
               claim_settled settlement EVENT on every TERMINAL edge —
               injection: the transition lands through the STORE (no
               Edit/Write tool call, write_guard never sees the register),
               the exact born-terminal/out-of-band shape that starved the
               event bus. The settlement WALL (settle_proven demands a
               verification record) is pinned unchanged — the event face
               never weakens the mint gate.
  sweep face   notes_rollup's trigger gate is the sweep's OWN pending set
               (terminal claims lacking their rollup row), NOT the event
               bus — injection: the event bus is EMPTY (zero claim_settled
               rows) while a terminal claim pends; the sweep still runs.
               Nothing pending = skipped (the H1 wall tax stays dead).
  stop face    hooks/round_closure: the worker outcome reads the worker-id
               NAMED status file (worker-status-w1.md binds C-004 via the
               `- claim:` line — the claim-named lookup never matched the
               dispatch face's real naming), and the orphan launch-stash
               sweep rides the DETERMINISTIC SubagentStop trigger (was
               CONVERGED-only in convergence_check — a session that died
               before CONVERGED never swept, the stash pended forever).

Legacy fail-closed is pinned by NOT backfilling: an unsealed legacy stash
stays refused by the 799 seal at settle (owner ruling) — covered by the
existing seal tests, never re-opened here.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests", ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _factories import write_claims_register  # noqa: E402
import claims_store as cs  # noqa: E402
from status_defs import LedgerLineType  # noqa: E402


def _ws(tmp_path: Path, claims: list[dict]) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    write_claims_register(ws, claims)
    return ws


def _log_rows(ws: Path) -> list[dict]:
    out: list[dict] = []
    for f in sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl")):
        out.extend(json.loads(ln) for ln in
                   f.read_text(encoding="utf-8").splitlines() if ln.strip())
    return out


# ---------------------------------------------------------------------------
# store face: the transition layer emits the settlement event (the 1104 fix 1)
# ---------------------------------------------------------------------------

class TestStoreSettlementEvent:
    def test_terminal_transition_emits_claim_settled(self, tmp_path):
        """Break-it-again injection: the settlement lands through
        claims_store.apply — no Edit/Write tool call, so write_guard's
        register-carrier ALLOW face never runs and the ONLY event
        producer left is the transition layer. A terminal edge MUST emit
        one claim_settled row (the wake the notes_rollup bus consumes)."""
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        res = cs.apply(ws, "C-1", "settle_deferred", actor="replay")
        assert res.ok, res
        settled = [r for r in _log_rows(ws)
                   if r.get("action") == "claim_settled"]
        assert len(settled) == 1, settled
        row = settled[0]
        assert row.get("claim") == "C-1"
        assert row.get("actor") == "claims_store:settle_deferred"
        detail = json.loads(row.get("detail") or "{}")
        assert detail.get("from") == "IN_PROGRESS"
        assert detail.get("to") == "DEFERRED"

    def test_non_terminal_transition_emits_nothing(self, tmp_path):
        """The dispatch edge (OPEN -> IN_PROGRESS) is churn, not a
        settlement — the event face must not widen to it."""
        ws = _ws(tmp_path, [{"id": "C-1", "status": "OPEN"}])
        res = cs.apply(ws, "C-1", "dispatch", actor="replay")
        assert res.ok, res
        assert not [r for r in _log_rows(ws)
                    if r.get("action") == "claim_settled"]

    def test_settle_proven_wall_unchanged_and_silent_on_refusal(self, tmp_path):
        """The mint wall is NOT weakened by the event face: settle_proven
        without a verification record is still refused — and a refused
        transition emits nothing (the event follows the state, never
        precedes it)."""
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        res = cs.apply(ws, "C-1", "settle_proven", actor="replay")
        assert not res.ok
        assert "verification" in res.reason
        assert not [r for r in _log_rows(ws)
                    if r.get("action") == "claim_settled"]

    def test_write_guard_path_actor_unchanged(self, tmp_path):
        """The Edit/Write producer keeps its byte-identical row shape:
        emit_settlements' default actor stays hook:write_guard."""
        import register_proven_gate as rpg
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        old = (ws / "claim-register.yaml").read_text(encoding="utf-8")
        write_claims_register(ws, [{"id": "C-1", "status": "DEFERRED"}])
        new = (ws / "claim-register.yaml").read_text(encoding="utf-8")
        n = rpg.emit_settlements(ws, new, old)
        assert n == 1
        rows = [r for r in _log_rows(ws)
                if r.get("action") == "claim_settled"]
        assert rows and rows[0].get("actor") == "hook:write_guard"


# ---------------------------------------------------------------------------
# sweep face: notes_rollup's gate is the pending set, not the event bus
# ---------------------------------------------------------------------------

def _mark_rolled_up(ws: Path, claim: str, terminal_status: str) -> None:
    """One convergence-ledger rollup row — the sweep's idempotency input."""
    p = ws / ".convergence_ledger.jsonl"
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "type": LedgerLineType.OPERATOR_ACTION,
            "action": "rollup",
            "actor": "orchestrator",
            "claim_id": claim,
            "terminal_status": terminal_status,
            "ts": "2099-01-01T00:00:00Z",
        }, ensure_ascii=False) + "\n")


class TestNotesRollupTrigger:
    def _run(self, ws: Path, recorded: list) -> dict:
        import mechanism_scheduler as ms

        def runner(script, ws_arg, *extra):
            recorded.append((script, extra))
            return {"rc": 0, "stdout": "", "stderr": ""}

        return ms.run_due(ws, budget_s=90.0, runner=runner)

    def test_registry_gate_is_terminal_pending(self):
        """The declared gate flipped off the event bus: an empty event
        batch must never silence the sweep again."""
        import mechanism_scheduler as ms
        entries, errors = ms.load_registry()
        assert not errors, errors
        entry = next(e for e in entries if e["name"] == "notes_rollup")
        assert entry["trigger"]["gate"] == "terminal_pending"
        assert "terminal_pending" in ms.GATES

    def test_empty_event_batch_still_sweeps_pending_terminal(self, tmp_path):
        """Break-it-again injection: the bus is EMPTY (no claim_settled
        rows anywhere — the born-terminal starvation shape) while a
        terminal claim pends its rollup. notes_rollup must RUN."""
        ws = _ws(tmp_path, [{"id": "C-1", "status": "DEFERRED"}])
        recorded: list = []
        out = self._run(ws, recorded)
        assert out["error"] is None
        assert "notes_rollup" in out["ran"], out
        assert ("rollup.py", ("--sweep-terminal",)) in recorded, recorded

    def test_nothing_pending_stays_skipped(self, tmp_path):
        """The H1 wall tax stays dead: a fully-swept register (every
        terminal claim has its rollup row) skips the sweep even though
        the gate no longer reads the event bus."""
        ws = _ws(tmp_path, [{"id": "C-1", "status": "DEFERRED"}])
        _mark_rolled_up(ws, "C-1", "DEFERRED")
        import rollup
        assert rollup.pending_terminal_claims(ws) == []
        recorded: list = []
        out = self._run(ws, recorded)
        assert out["error"] is None
        assert "notes_rollup" in out["skipped"], out


# ---------------------------------------------------------------------------
# stop face: worker-outcome naming + the deterministic orphan sweep
# ---------------------------------------------------------------------------

class TestWorkerOutcomeNaming:
    def test_worker_id_named_log_decides_outcome(self, tmp_path):
        """Break-it-again injection: the dispatch face names the status
        file by WORKER id (worker-status-w1.md) and binds the claim with
        the `- claim: C-004` line — the real shape the claim-named lookup
        never matched. The file's last status token decides."""
        import round_closure as rc
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        (ws / "runs" / "worker-status-w1.md").write_text(
            "# Worker W1 — C-1 trainer\n"
            "- claim: C-1\n"
            "status: running\n"
            "status: blocked\n", encoding="utf-8")
        assert rc._worker_outcome(ws, {"claim": "C-1"}) == "blocked"

    def test_newest_log_wins_across_naming_shapes(self, tmp_path):
        """A retry's reopened log is the worker's final word — newest mtime
        wins ACROSS naming shapes (worker-id named newer than claim named)."""
        import os
        import round_closure as rc
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        runs = ws / "runs"
        old = runs / "worker-status-C-1.md"
        old.write_text("status: done\n", encoding="utf-8")
        new = runs / "worker-status-w1.md"
        new.write_text("- claim: C-1\nstatus: blocked\n", encoding="utf-8")
        os.utime(old, (1_000_000, 1_000_000))
        os.utime(new, (2_000_000, 2_000_000))
        assert rc._worker_outcome(ws, {"claim": "C-1"}) == "blocked"

    def test_claim_named_lookup_unchanged(self, tmp_path):
        """The legacy claim-named face keeps working (the 686 pins ride
        unchanged) and a claim-less file never hijacks the outcome."""
        import round_closure as rc
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        (ws / "runs" / "worker-status-C-1.md").write_text(
            "status: blocked\n", encoding="utf-8")
        (ws / "runs" / "worker-status-w2.md").write_text(
            "- claim: OTHER\nstatus: failed\n", encoding="utf-8")
        assert rc._worker_outcome(ws, {"claim": "C-1"}) == "blocked"
        assert rc._worker_outcome(ws, {"claim": "C-404"}) == "completed"
        assert rc._worker_outcome(ws, None) == "completed"


class TestOrphanSweepTrigger:
    def _payload(self, ws: Path) -> dict:
        return {"cwd": str(ws), "session_id": "sess-1104",
                "transcript_path": str(ws / "transcript.jsonl"),
                "hook_event_name": "SubagentStop",
                "agent_id": "agent-1104", "agent_type": "kunglao-worker"}

    def test_subagentstop_sweeps_orphan_stashes(self, tmp_path, monkeypatch):
        """Break-it-again injection: the launch stash is left unconsumed
        (the SubagentStop never fired in the live session — the 1104
        measured shape). Every stop self-check scans the namespace and
        names the orphan LOUDLY; the scan rides the deterministic trigger,
        not the CONVERGED branch."""
        import rlvr.incremental_reward as ir
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        stash = ws / "runs" / "dispatch-launch-C-1.json"
        stash.write_text(json.dumps(
            {"schema": "dispatch-launch/1", "ts": "2026-10-28T10:37:54Z",
             "claim": "C-1", "a": "probe", "s": "", "phi": 0.0,
             "action_type": "dispatch", "attempt_id": "a" * 12}),
            encoding="utf-8")
        seen: list = []
        monkeypatch.setattr(ir, "sweep_orphan_launches",
                            lambda w: seen.append(Path(w)) or [])
        import round_closure as rc
        rc.main_with_payload(self._payload(ws))
        assert seen and seen[0] == ws, "SubagentStop must scan the namespace"

    def test_sweep_failure_never_breaks_the_stop(self, tmp_path, monkeypatch):
        """The sweep cage: a scan fault is ONE warn — the closure row and
        rc 0 are untouched (the stop path is never disturbed)."""
        import rlvr.incremental_reward as ir
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        monkeypatch.setattr(ir, "sweep_orphan_launches",
                            lambda w: (_ for _ in ()).throw(
                                RuntimeError("sweep boom")))
        import round_closure as rc
        rcv = rc.main_with_payload(self._payload(ws))
        assert rcv == 0
        closed = [r for r in _log_rows(ws)
                  if r.get("action") == "lifecycle_completed"]
        assert closed, "the closure row must still land"

    def test_sweep_names_the_orphan(self, tmp_path):
        """The scan face: an unconsumed launch stash (no transitions row
        for its (claim, action_type)) is named as an orphan. The 799
        fail-closed refusal for legacy unsealed stashes is pinned by the
        seal tests — the scan never consumes, it only names (loud)."""
        import rlvr.incremental_reward as ir
        ws = _ws(tmp_path, [{"id": "C-1", "status": "IN_PROGRESS"}])
        stash = ws / "runs" / "dispatch-launch-C-1.json"
        stash.write_text(json.dumps(
            {"schema": "dispatch-launch/1", "ts": "2026-10-28T10:37:54Z",
             "claim": "C-1", "a": "probe", "s": "", "phi": 0.0,
             "action_type": "dispatch", "attempt_id": "b" * 12}),
            encoding="utf-8")
        orphans = ir.sweep_orphan_launches(ws)
        assert [(o["claim"], o["action_type"]) for o in orphans] == \
            [("C-1", "dispatch")]
        assert stash.is_file(), "the scan never consumes the stash"


# ---------------------------------------------------------------------------
# production-shape replay fixture (Standard 12 / the 807 gate, WP-R1 slice)
# ---------------------------------------------------------------------------

def _1104_assertion(ws: Path, fixture: dict) -> tuple[bool, str]:
    """The 1104 replay face over devkit/production_shapes/
    terminal-settlement-1104.json: an EMPTY event bus + a pending terminal
    claim must (a) open the terminal_pending gate, (b) fire the sweep for
    the pending claim only, and (c) land the task row WITH its polarity
    band (task/oracle-red -> SETTLED_RED from the shape's oracle fail)."""
    import mechanism_scheduler as ms
    import rollup
    from rlvr import consolidated_ledger as _cl

    shape = fixture.get("shape") or {}
    # the shape's register: one REFUTED pending claim + one already swept
    (ws / "claim-register.yaml").write_text(
        "claims:\n- id: C-001\n  status: REFUTED\n"
        "- id: C-002\n  status: REFUTED\n", encoding="utf-8")
    # C-002 already has its rollup row (the sweep's idempotency input)
    led = ws / ".convergence_ledger.jsonl"
    led.write_text(json.dumps({
        "type": "operator_action", "action": "rollup",
        "actor": "orchestrator", "claim_id": "C-002",
        "terminal_status": "REFUTED", "ts": "2099-01-01T00:00:00Z",
    }) + "\n", encoding="utf-8")

    # (a) the gate opens on an EMPTY event batch
    gate_open = bool(ms.GATES["terminal_pending"](ws, set()))
    # and the scheduler consumes it: notes_rollup is a candidate
    recorded: list = []

    def runner(script, ws_arg, *extra):
        recorded.append(script)
        return {"rc": 0, "stdout": "", "stderr": ""}

    out = ms.run_due(ws, budget_s=90.0, runner=runner)
    sched_ran = "notes_rollup" in out["ran"]
    if not (gate_open and sched_ran):
        return False, (f"empty-batch gate/scheduler: gate={gate_open} "
                       f"ran={sched_ran} skipped={out['skipped']}")

    # (b) the sweep fires the pending claim ONLY
    res = rollup.sweep_terminal_claims(ws)
    if res.get("fired") != ["C-001"]:
        return False, f"sweep fired={res.get('fired')} errors={res.get('errors')}"

    # (c) the task row settles WITH polarity (the shape's oracle fail +
    # REFUTED -> task/oracle-red -> SETTLED_RED); the rollout-ledger rows
    # ride the consolidated settlement family file since the ledger
    # consolidation, so the read goes through the family face
    expect_band = shape.get("expected_band") or "SETTLED_RED"
    rl_rows = _cl.read(ws, "settlement", schema_prefix="rollout-ledger")
    task_rows = [r for r in rl_rows if r.get("kind") == "task"
                 and r.get("anchor") == "C-001"]
    bands = {str((r.get("settlement") or {}).get("band") or "")
             for r in task_rows}
    if expect_band not in bands:
        return False, (f"task rows={len(task_rows)} bands={bands or '{}'} "
                       f"(expected {expect_band})")
    return True, (f"gate open on empty batch; sweep fired C-001 "
                  f"(C-002 idempotent); band={expect_band}")


try:  # cross-card registration surface (the 807 boundary: registered, not
    # reimplemented — the runner replays it over the fixture)
    _rg_spec_path = ROOT / "devkit" / "production_replay_gate.py"
    import importlib.util as _ilutil
    _rg_spec = _ilutil.spec_from_file_location(
        "production_replay_gate", _rg_spec_path)
    _rg = _ilutil.module_from_spec(_rg_spec)
    sys.modules.setdefault("production_replay_gate", _rg)
    _rg_spec.loader.exec_module(_rg)
    _rg.register_assertion("terminal-settlement-1104", _1104_assertion,
                           applies={"terminal-settlement-1104"})
except Exception:  # noqa: BLE001 — devkit absence must not break the
    # product tests (devkit is never imported by the product; the replay
    # gate test below skips only if the gate file itself is missing)
    _rg = None


class TestProductionShapeReplay1104:
    def test_terminal_settlement_replay_fixture(self, tmp_path):
        """The golden-shape replay: the 1104 failure class (empty bus +
        pending terminal claims) must settle WITH polarity through the
        fixed trigger bus."""
        if _rg is None:
            pytest.fail("devkit/production_replay_gate.py missing — "
                        "the replay gate must exist")
        rc = _rg.run(ROOT / "devkit" / "production_shapes",
                     only={"terminal-settlement-1104"})
        assert rc == 0, "the 1104 replay face must PASS"


# ---------------------------------------------------------------------------
# the scalar settlement pass at the stop boundary (orchestrator supplement:
# the ladder settlement + q-cell bank ride the deterministic trigger)
# ---------------------------------------------------------------------------

def _dispatched_terminal_claim(ws: Path, claim: str = "C-1") -> str:
    """The sanctioned production chain up to a terminal settlement:
    dispatch observation row (the 432 envelope declaration face) ->
    begin/commit (the dispatch-ledger rows) -> settle_refuted through the
    store (the 1104 event face). Returns the commit journal id — the
    rollout key the q-cell bank matches on."""
    import claims_store as cs
    from rlvr import q_cells as qc

    meta = {"method_family": "static-triage", "action_type": "dispatch",
            "tier": 1, "claim": claim}
    prompt = "# dispatch\n\n```json\n" + json.dumps(meta) + "\n```\n"
    intent = cs.begin_dispatch(ws, claim, actor="replay-1104", tier=1,
                               prompt=prompt,
                               method_family="static-triage")
    assert intent.ok, intent.reason
    commit = cs.commit_dispatch(ws, claim)
    assert commit.ok, commit.reason
    obs = qc.record_dispatch_observation(
        ws, prompt, envelope_meta=meta, claim=claim,
        dispatch_id=commit.journal_id)
    assert obs.get("appended"), obs
    res = cs.apply(ws, claim, "settle_refuted", actor="replay-1104")
    assert res.ok, res.reason
    return commit.journal_id


class TestQCellSettlementBank:
    def _payload(self, ws: Path) -> dict:
        return {"cwd": str(ws), "session_id": "sess-qbank-1104",
                "transcript_path": str(ws / "transcript.jsonl"),
                "hook_event_name": "SubagentStop",
                "agent_id": "agent-qbank-1104",
                "agent_type": "kunglao-worker"}

    def test_stop_face_banks_the_settlement_q_cell(self, tmp_path):
        """Break-it-again injection: the FULL sanctioned chain lands in one
        session — dispatch observation, dispatch-ledger rows, a store-minted
        terminal settlement — and then the session stops. The q-cell
        settlement bank (scalar.settle_round_credit -> q_cells.
        observe_settlement, source=settlement) must ride the DETERMINISTIC
        stop face; a chain that only feeds the LLM-discretionary tick never
        banks (the measured production shape: zero settlement-source rows
        fleet-wide)."""
        from rlvr import consolidated_ledger as cl
        ws = _ws(tmp_path, [{"id": "C-1", "status": "OPEN"}])
        (ws / "task_spec.yaml").write_text("mission: qbank-1104\n",
                                           encoding="utf-8")
        did = _dispatched_terminal_claim(ws)
        import round_closure as rc
        assert rc.main_with_payload(self._payload(ws)) == 0
        qrows = cl.read(ws, "experience", schema_prefix="q-cell-obs")
        sources = [str(r.get("source") or "") for r in qrows]
        assert "settlement" in sources, sources
        settled = [r for r in qrows
                   if str(r.get("source")) == "settlement"
                   and str(r.get("dispatch_id") or "") == did]
        assert settled, qrows

    def test_posteriors_consumer_reads_the_banked_row(self, tmp_path):
        """The consumer face: the banked settlement keys the cross-task
        posterior store row (the rl-posterior-moved fingerprint's ledger —
        the workspace-local store face, cross-project off), readable by
        the prior feed without a second scan."""
        from rlvr import consolidated_ledger as cl
        from rlvr import strategy_store as _store
        ws = _ws(tmp_path, [{"id": "C-1", "status": "OPEN"}])
        (ws / "task_spec.yaml").write_text("mission: qbank-1104\n",
                                           encoding="utf-8")
        did = _dispatched_terminal_claim(ws)
        import round_closure as rc
        rc.main_with_payload(self._payload(ws))
        qrows = cl.read(ws, "experience", schema_prefix="q-cell-obs")
        assert any(str(r.get("source")) == "settlement" for r in qrows), \
            qrows
        rows = _store.load_rows(ws)
        keyed = [r for r in rows
                 if str((r.get("provenance") or {}).get("dispatch_id")
                        or "") == did]
        assert keyed, rows

    def test_settle_pass_failure_never_breaks_the_stop(self, tmp_path,
                                                       monkeypatch):
        """The cage: a settlement-pass fault is ONE warn — the closure row
        and rc 0 are untouched."""
        import settle_round_credit as src
        ws = _ws(tmp_path, [{"id": "C-1", "status": "OPEN"}])
        (ws / "task_spec.yaml").write_text("mission: qbank-1104\n",
                                           encoding="utf-8")
        _dispatched_terminal_claim(ws)
        monkeypatch.setattr(src, "run",
                            lambda w, **kw: (_ for _ in ()).throw(
                                RuntimeError("settle boom")))
        import round_closure as rc
        assert rc.main_with_payload(self._payload(ws)) == 0
        closed = [r for r in _log_rows(ws)
                  if r.get("action") == "lifecycle_completed"]
        assert closed, "the closure row must still land"
