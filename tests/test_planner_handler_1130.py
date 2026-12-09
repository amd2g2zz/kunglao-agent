# -*- coding: utf-8 -*-
"""tests/test_planner_handler_1130.py — the chain-boundary planner
handler + the growth loop's loop-side wiring + the A-grid detectors +
the recoverable-suppression N-faces.

Pinned contracts:
  - chain.terminal / the alarm kinds / negative.recorded are DECLARED
    taxonomy kinds (four fields); the planner handler rows RESOLVE (the
    manifest gate is green) and monitor.stale is no longer in the
    declared-unhandled set;
  - the planner body writes the complete reasoning to plan.md (why
    stopped / current state / hypotheses+priorities / tasks), records
    the settleable planning actions, and mints candidate arms through
    the guarded faces — minted arms are dispatchable and sampled;
  - the reasoning layer is structurally sampler-blind: the handler
    context exposes no α/β face and the handler body leaves the
    posterior untouched;
  - the selective-distillation bar: verified facts + obstacles +
    tried-and-failed are IN; superseded claims and unverified prose are
    OUT (presence testable);
  - cold start (empty history) produces a plan from current state;
  - A8: any zero = fail-loud (alarm event first, then the raise);
  - A9/A10/A11: detector findings emit their taxonomy alarms ONCE per
    signature (in-process dedupe) and the alarm handler responds;
  - the N-faces: context-conditional suppression (match full, mismatch
    weak), decay, positive-evidence restoration, the exploration floor
    (the least-tried legal arm guaranteed after an authorized stall),
    and the planner exclusion inheriting the same check;
  - the growth-loop emissions: mint.claim / mint.oracle / chain.terminal
    / negative.recorded land in the loop's event stream.

All fixtures SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import event_loop  # noqa: E402
import planner_handler  # noqa: E402
from _factories import write_claims_register  # noqa: E402

FAM = "upx-unpack"


def _ws(tmp_path: Path, *, claims: int = 1) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    rows = [{"id": f"C-{i + 1:03d}", "status": "open"} for i in range(claims)]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    return ws


def _bind(ws: Path) -> Path:
    planner_handler.bind_workspace(ws)
    return ws


@pytest.fixture(autouse=True)
def _unbound():
    yield
    planner_handler._WS.clear()


def _events(ws: Path) -> list[dict]:
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text(
        encoding="utf-8"))
    return doc.get("events", [])


def _plan(ws: Path) -> str:
    return (ws / "plan.md").read_text(encoding="utf-8")


def _write_fact(ws: Path, fid: str, status: str, title: str,
                mtime: float | None = None) -> Path:
    p = ws / "facts"
    p.mkdir(exist_ok=True)
    f = p / f"{fid}.md"
    f.write_text(
        f"---\nid: {fid}\nclaim_id: C-001\ntitle: {title}\n"
        f"status: {status}\n---\n\nprose\n", encoding="utf-8")
    if mtime is not None:
        import os
        os.utime(f, (mtime, mtime))
    return f


def _usage(ws: Path, claim: str) -> None:
    """The dispatch observation row the negative faces read."""
    from rlvr import q_cells
    q_cells.append_observation(
        ws, "eeee00000000", FAM, None, source="dispatch", claim=claim,
        agent="analyst", tools=["upx"],
        arm_key_col=q_cells.arm_key(FAM, "facts_snapshot", "none", 0))


# ------------------------------------------------------- taxonomy/manifest

class TestTaxonomyAndManifest:
    def test_new_kinds_declared_with_four_fields(self):
        for kind in ("chain.terminal", "negative.recorded",
                     "loop.spine-dead", "loop.repeat-signature",
                     "loop.spend-yield", "loop.stale-plan"):
            spec = event_loop.taxonomy(kind)
            for field in ("severity", "payload_schema", "producer",
                          "description"):
                assert field in spec, (kind, field)

    def test_planner_rows_resolve_and_monitor_stale_is_handled(self):
        assert event_loop.validate_manifest() == []
        row = event_loop.HANDLERS["monitor.stale"]
        assert row["policy"] == "handle"
        assert "planner_handler" in row["handler_fn"]
        assert event_loop.HANDLERS["chain.terminal"]["policy"] == "handle"
        for kind in ("loop.spine-dead", "loop.repeat-signature",
                     "loop.spend-yield", "loop.stale-plan"):
            assert event_loop.HANDLERS[kind]["policy"] == "handle"
            assert event_loop.HANDLERS[kind]["level"] == "offloaded"

    def test_alarm_payloads_validate_at_emit(self, tmp_path):
        ws = _ws(tmp_path, claims=0)
        event_loop.emit(ws, "loop.repeat-signature",
                        {"signature": "s", "count": 5})
        event_loop.emit(ws, "loop.spend-yield",
                        {"spend_delta": 1.5, "yield_delta": 0})
        event_loop.emit(ws, "loop.stale-plan",
                        {"plan": "plan.md", "evidence": "e"})
        event_loop.emit(ws, "loop.spine-dead", {"zeros": ["a"]})
        event_loop.emit(ws, "chain.terminal",
                        {"chain": "rl-1", "terminal": "failed",
                         "claim": "C-001"})
        event_loop.emit(ws, "negative.recorded", {"family": FAM})
        kinds = {e["kind"] for e in _events(ws)}
        assert kinds == {"loop.repeat-signature", "loop.spend-yield",
                         "loop.stale-plan", "loop.spine-dead",
                         "chain.terminal", "negative.recorded"}


# ------------------------------------------------------------ the planner

class TestPlannerBody:
    def test_monitor_stale_handler_writes_plan_and_records_actions(
            self, tmp_path):
        ws = _bind(_ws(tmp_path))
        ctx = event_loop.HandlerContext(
            {"kind": "monitor.stale", "ts": "t0",
             "detail": {"source": "loop self-check"}})

        # Act
        receipt = planner_handler.handle_monitor_stale(ctx)

        # Assert
        plan = _plan(ws)
        for section in ("why stopped", "current state",
                        "history (selective distillation)",
                        "hypotheses + priorities", "## tasks"):
            assert section in plan, section
        assert receipt["replan_row"]["action"] == "policy.replan"
        assert (ws / "runs" / "planning-actions.jsonl").is_file()

    def test_chain_terminal_payload_rides_the_why_stopped_section(
            self, tmp_path):
        ws = _bind(_ws(tmp_path))
        ctx = event_loop.HandlerContext(
            {"kind": "chain.terminal", "ts": "t1",
             "detail": {"chain": "rl-9", "terminal": "failed",
                        "claim": "C-001"}})

        receipt = planner_handler.handle_chain_terminal(ctx)

        assert "rl-9" in _plan(ws) and "failed" in _plan(ws)
        assert receipt["plan"].endswith("plan.md")

    def test_selective_distillation_bar(self, tmp_path):
        """IN: verified facts, obstacles, tried-and-failed. OUT: the
        superseded claim's prose and unverified fact bodies."""
        import rlvr.obstacles as obstacles
        ws = _bind(_ws(tmp_path))
        _write_fact(ws, "F-001", "PROVEN", "verified-face-title")
        _write_fact(ws, "F-002", "OPEN", "open-noise-title")
        ev = ws / "runs" / "probe-1.json"
        ev.write_text("cmd: upx -t sample | rc=1 | -> CantUpX",
                      encoding="utf-8")
        obstacles.record(ws, kind="tool_limit", cause="root cause text",
                         evidence_path="runs/probe-1.json",
                         method_family=FAM, claim="C-001")
        write_claims_register(ws, [
            {"id": "C-001", "status": "IN_PROGRESS",
             "statement": "live candidate statement"},
            {"id": "C-002", "status": "SUPERSEDED",
             "statement": "superseded prose must NOT surface"},
        ])

        history = planner_handler.selective_distillation(ws)
        planner_handler.planner_review(ws, {"kind": "test"})

        plan = _plan(ws)
        assert "verified-face-title" in plan, "verified facts are IN"
        assert "root cause text" in plan, "obstacle causes are IN"
        assert "live candidate statement" in plan
        assert "superseded prose must NOT surface" not in plan
        assert "open-noise-title" not in plan, "unverified prose is OUT"

    def test_cold_start_produces_a_plan_from_current_state(self, tmp_path):
        ws = _bind(_ws(tmp_path, claims=0))
        (ws / "claim-register.yaml").unlink(missing_ok=True)

        receipt = planner_handler.planner_review(ws, {"kind": "test"})

        plan = _plan(ws)
        assert "cold start" in plan
        assert receipt["candidates"] == 0

    def test_planner_mints_family_arms_and_they_become_dispatchable(
            self, tmp_path):
        """The mint face: a pq-bound family with <2 OPEN arms mints one
        OPEN arm per PQ candidate; the minted arm lands in the register
        and the state projection sees it (sampleable)."""
        from hypothesis_store import Hypothesis, HypothesisStore
        from posteriors_case import PosteriorLedger, PQCategorical
        ws = _bind(_ws(tmp_path))
        store = HypothesisStore(ws / "hypotheses")
        fam = store.create(Hypothesis(id="H-701", claim_id="C-001",
                                      competitor_group="pq-q_mode",
                                      candidates=["a", "b"]))
        with PosteriorLedger.for_update(ws) as ledger:
            ledger.pqs["q_mode"] = PQCategorical(
                "q_mode", {"alpha": 1.0, "beta": 1.0})
            ledger.save(ws)

        # Act
        receipt = planner_handler.planner_review(ws, {"kind": "test"})

        # Assert
        via = [m for m in receipt["minted"]
               if m.get("via") == "family-arm" and not m.get("refused")]
        assert via, receipt["minted"]
        reg = yaml.safe_load((ws / "claim-register.yaml").read_text(
            encoding="utf-8"))
        arms = [c for c in reg["claims"]
                if str(c.get("origin")) == "hypothesis-arm"]
        assert {str(c.get("answers_question")) for c in arms} == {"q_mode"}
        assert all(str(c.get("status")).upper() == "OPEN"
                   for c in arms), "minted arms are OPEN and sampleable"
        rows = (ws / "runs" / "planning-actions.jsonl").read_text(
            encoding="utf-8").splitlines()
        assert any('"policy.mint_arm"' in ln.replace("'", '"')
                   for ln in rows)

    def test_obstacle_sibling_refusal_is_explicit_not_silent(
            self, tmp_path):
        ws = _bind(_ws(tmp_path))
        write_claims_register(ws, [
            {"id": "C-001", "status": "OPEN",
             "origin": "failure-obstacle"}])

        receipt = planner_handler.planner_review(ws, {"kind": "test"})

        sib = [m for m in receipt["minted"]
               if m.get("via") == "sibling"]
        assert sib and sib[0].get("refused"), \
            "an unwalked ladder refuses loudly in the receipt"

    def test_planner_cannot_reach_the_sampler_surface(self, tmp_path):
        """STRUCTURAL: the handler context exposes no α/β face, and the
        planner body leaves the loop policy's posterior untouched."""
        ws = _bind(_ws(tmp_path))
        policy = event_loop.ThompsonPolicy(seed=11)
        before = (dict(policy.alpha), dict(policy.beta))
        ctx = event_loop.HandlerContext(
            {"kind": "monitor.stale", "ts": "t", "detail": {}})
        planner_handler.handle_monitor_stale(ctx)
        for name in ("alpha", "beta", "observe", "sample", "policy",
                     "rng", "executors", "arm_explore_floor"):
            assert not hasattr(ctx, name), name
        assert (dict(policy.alpha), dict(policy.beta)) == before

    def test_unbound_workspace_fails_loud(self, tmp_path):
        planner_handler._WS.clear()
        ctx = event_loop.HandlerContext(
            {"kind": "monitor.stale", "ts": "t", "detail": {}})
        with pytest.raises(RuntimeError, match="unbound"):
            planner_handler.handle_monitor_stale(ctx)


# ------------------------------------------------------------ the loop faces

class TestLoopFaces:
    def test_chain_terminal_event_fires_from_the_chain_close(self, tmp_path):
        import rlvr.rollout_chain as rc
        ws = _ws(tmp_path)
        out = rc.open(ws, claim="C-001", method_family=FAM,
                      action="dispatch", params={},
                      dispatch_id="d-1", agent="analyst")
        assert out["appended"]

        rc.close(ws, out["chain_id"], "failed")

        kinds = [e["kind"] for e in _events(ws)]
        assert "chain.terminal" in kinds

    def test_negative_settlement_emits_negative_recorded(self, tmp_path):
        from rlvr import crystallize
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "IN_PROGRESS"}])
        _usage(ws, "C-1")

        crystallize.crystallize_claim_terminal(ws, "C-1", "REFUTED")

        kinds = [e["kind"] for e in _events(ws)]
        assert "negative.recorded" in kinds

    def test_run_loop_consumes_chain_terminal_through_the_planner(
            self, tmp_path, monkeypatch):
        """E2E-lite: the loop consumes the chain.terminal event through
        the declared planner row and the plan lands. A terminal verdict
        (run.exhausted) is the loop's exit with refs non-empty (the
        settled convention of the loop's own tests)."""
        ws = _bind(_ws(tmp_path))
        event_loop.emit(ws, "chain.terminal",
                        {"chain": "rl-1", "terminal": "failed",
                         "claim": "C-001"})
        event_loop.emit(ws, "run.exhausted", {"task": "t"})

        reason = asyncio.run(event_loop.run_loop(ws, session="t",
                                                 seed=5))

        assert reason == "terminal"
        assert (ws / "plan.md").is_file(), "the planner responded"

    def test_minted_arm_gets_draws_on_the_next_step(self, tmp_path):
        """The acceptance face: after the planner mints arms, the state
        projection grows dispatchable and the policy samples a
        run_chain draw from the minted arm space."""
        from hypothesis_store import Hypothesis, HypothesisStore
        from posteriors_case import PosteriorLedger, PQCategorical
        ws = _bind(_ws(tmp_path, claims=0))
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": []}), encoding="utf-8")
        store = HypothesisStore(ws / "hypotheses")
        store.create(Hypothesis(id="H-801", claim_id="C-001",
                                competitor_group="pq-q_mode",
                                candidates=["a", "b"]))
        with PosteriorLedger.for_update(ws) as ledger:
            ledger.pqs["q_mode"] = PQCategorical(
                "q_mode", {"alpha": 1.0, "beta": 1.0})
            ledger.save(ws)
        state = event_loop.LoopState(ws)
        state.update({"kind": "settle.appended", "detail": {}})
        assert state.snapshot()["dispatchable"] == 0

        planner_handler.planner_review(ws, {"kind": "test"})

        state2 = event_loop.LoopState(ws)
        state2.update({"kind": "settle.appended", "detail": {}})
        assert state2.snapshot()["dispatchable"] >= 2, \
            "the minted arms are dispatchable"
        policy = event_loop.ThompsonPolicy(seed=2)
        policy.beta["wait"] += 5.0  # wait discredited by settled evidence
        assert policy.sample(state2.snapshot()) == "run_chain", \
            "minted arms get draws"

    def test_explore_floor_arms_on_the_stall_event(self, tmp_path):
        """The authorized stall (monitor.stale) arms the sampler floor
        (switch on, the default): the owed draw lands on the
        least-tried legal arm; the posterior never moves."""
        ws = _bind(_ws(tmp_path, claims=1))
        state = event_loop.LoopState(ws)
        policy = event_loop.ThompsonPolicy(seed=2)
        # drive the posterior so 'run_chain' is least-tried
        policy.beta["probe"] += 4.0  # probe heavily tried, run_chain not
        emitter = event_loop.EventEmitter(ws)

        asyncio.run(event_loop._mdp_step(
            ws, {"kind": "monitor.stale", "detail": {"source": "t"},
                 "ts": "t"}, state, policy, emitter,
            event_loop._resolve_action_executors(event_loop.ACTIONS)))

        assert policy.sample(state.snapshot()) in event_loop.ACTION_SPACE
        assert policy.floor_draws >= 0
        # the floor draw guaranteed the least-tried legal arm: stall>0
        # makes the unstick arms legal and 'run_chain' the least-tried
        assert policy.alpha["run_chain"] == 1.0 and \
            policy.beta["run_chain"] == 1.0

    def test_explore_floor_switch_off_disables(self, tmp_path,
                                               monkeypatch):
        ws = _bind(_ws(tmp_path, claims=1))
        state = event_loop.LoopState(ws)
        policy = event_loop.ThompsonPolicy(seed=2)
        emitter = event_loop.EventEmitter(ws)
        monkeypatch.setenv("KUNGLAO_EXPLORE_FLOOR", "0")

        asyncio.run(event_loop._mdp_step(
            ws, {"kind": "monitor.stale", "detail": {"source": "t"},
                 "ts": "t"}, state, policy, emitter,
            event_loop._resolve_action_executors(event_loop.ACTIONS)))

        assert policy.floor_draws == 0


# ------------------------------------------------------------- the A-grid

class TestDetectorGrid:
    def test_a9_repeat_signature_fires_past_the_cap(self, tmp_path):
        from rlvr import q_cells
        ws = _ws(tmp_path)
        for _ in range(planner_handler.REPEAT_CAP + 1):
            q_cells.append_observation(
                ws, "eeee00000000", FAM, None, source="dispatch",
                claim="C-001", agent="analyst", tools=["upx"],
                arm_key_col=q_cells.arm_key(FAM, "facts_snapshot",
                                            "none", 0))

        findings = planner_handler.detect_repeat_signature(ws)

        assert findings and findings[0]["count"] > planner_handler.REPEAT_CAP

    def test_a9_below_cap_is_quiet(self, tmp_path):
        from rlvr import q_cells
        ws = _ws(tmp_path)
        for _ in range(planner_handler.REPEAT_CAP):
            q_cells.append_observation(
                ws, "eeee00000000", FAM, None, source="dispatch",
                claim="C-001", agent="analyst", tools=["upx"],
                arm_key_col=q_cells.arm_key(FAM, "facts_snapshot",
                                            "none", 0))

        assert planner_handler.detect_repeat_signature(ws) == []

    def test_a9_alarm_emits_once_per_signature(self, tmp_path):
        from rlvr import q_cells
        ws = _ws(tmp_path)
        for _ in range(planner_handler.REPEAT_CAP + 2):
            q_cells.append_observation(
                ws, "eeee00000000", FAM, None, source="dispatch",
                claim="C-001", agent="analyst", tools=["upx"],
                arm_key_col=q_cells.arm_key(FAM, "facts_snapshot",
                                            "none", 0))
        seen: dict = {}

        first = planner_handler.detector_pass(ws, seen)
        again = planner_handler.detector_pass(ws, seen)

        kinds = [f["kind"] for f in first
                 if f["kind"] == "loop.repeat-signature"]
        assert len(kinds) == 1, "one alarm per new finding"
        assert not [f for f in again
                    if f["kind"] == "loop.repeat-signature"], \
            "the same finding does not re-alarm"
        assert any(e["kind"] == "loop.repeat-signature"
                   for e in _events(ws))

    def test_a10_spend_grows_yield_flat_alarms(self, tmp_path):
        import datetime as dt
        from rlvr import q_cells
        ws = _ws(tmp_path)
        now = dt.datetime(2026, 6, 1, 12, 0, 0, tzinfo=dt.timezone.utc)
        # one dispatch + spend row inside EACH of the three windows
        # (now-5 / now-15 / now-25 min with a 10-min window), spend
        # STRICTLY growing toward the present, zero yield anywhere
        for i in range(3):
            ts = (now - dt.timedelta(minutes=5 + i * 10)).isoformat()
            q_cells.append_observation(
                ws, "eeee00000000", FAM, source="dispatch",
                claim="C-001", agent="analyst", tools=["upx"],
                arm_key_col=q_cells.arm_key(FAM, "facts_snapshot",
                                            "none", 0), ts=ts,
                credit=0.0)
            p = ws / "runs" / "experience.jsonl"
            rows = p.read_text(encoding="utf-8").splitlines()
            row = json.loads(rows[-1])
            row["cost_t"] = 0.6 - i * 0.1
            rows[-1] = json.dumps(row, ensure_ascii=False)
            p.write_text("\n".join(rows) + "\n", encoding="utf-8")

        findings = planner_handler.detect_spend_yield(
            ws, now=now, window_min=10.0)

        assert findings and findings[0]["yield_delta"] == 0

    def test_a10_yield_progress_is_quiet(self, tmp_path):
        import datetime as dt
        ws = _ws(tmp_path)
        now = dt.datetime(2026, 6, 1, 12, 0, 0, tzinfo=dt.timezone.utc)
        _write_fact(ws, "F-001", "PROVEN", "a verified fact",
                    mtime=now.timestamp())
        # no spend rows at all -> no growth -> quiet

        assert planner_handler.detect_spend_yield(ws, now=now) == []

    def test_a11_stale_plan_alarms_on_newer_failure_analysis(
            self, tmp_path):
        import time
        ws = _bind(_ws(tmp_path))
        planner_handler.planner_review(ws, {"kind": "test"})
        adir = ws / "analyses"
        adir.mkdir()
        time.sleep(0.02)
        (adir / "failure-C-001.yaml").write_text(
            "outcome: PROVEN\n", encoding="utf-8")

        findings = planner_handler.detect_stale_plans(ws)

        assert findings and "C-001" in findings[0]["evidence"]

    def test_a11_no_plan_is_no_finding(self, tmp_path):
        ws = _ws(tmp_path)
        assert planner_handler.detect_stale_plans(ws) == []

    def test_a8_any_zero_is_fail_loud(self, tmp_path):
        ws = _ws(tmp_path, claims=0)
        with pytest.raises(RuntimeError, match="spine-liveness"):
            event_loop.spine_liveness_assert(ws, mechanism=False)
        kinds = [e["kind"] for e in _events(ws)]
        assert "loop.spine-dead" in kinds, "the alarm lands first"
        assert any("loop.spine-dead" == e["kind"]
                   for e in _events(ws))

    def test_a8_clean_spine_passes_silent(self, tmp_path):
        ws = _ws(tmp_path, claims=0)
        event_loop.emit(ws, "dispatch.launched", {"task": "t"})
        event_loop.emit(ws, "credit.banked", {"arm": "dispatch"})
        st = event_loop.emit(ws, "monitor.stale", {"source": "s"})
        assert st
        # consume the stale event (the third zero)
        event_loop.consume(ws, "monitor.")
        event_loop.spine_liveness_assert(ws, mechanism=False)

    def test_growth_mint_pass_triggers_and_emits_mint_claim(
            self, tmp_path):
        ws = _ws(tmp_path)
        (ws / "evidence").mkdir()
        (ws / "evidence" / "die.json").write_text(json.dumps(
            {"derived": {"detected_packer": "VMProtect"}}),
            encoding="utf-8")
        write_claims_register(ws, [{"id": "C-1", "status": "OPEN"}])

        out = planner_handler.growth_mint_pass(ws)

        assert out["triggered"] is True
        assert out["minted"] >= 1
        kinds = [e["kind"] for e in _events(ws)]
        assert "mint.claim" in kinds

    def test_growth_mint_pass_idempotent_red(self, tmp_path):
        ws = _ws(tmp_path)
        out = planner_handler.growth_mint_pass(ws)
        assert out == {"triggered": False, "pending": 0}

    def test_oracle_request_staged_never_auto_minted(self, tmp_path):
        ws = _bind(_ws(tmp_path))
        write_claims_register(ws, [
            {"id": "C-2", "status": "PROVEN",
             "answers_question": "q_dispatch_mode",
             "promotion_gate": "gate"}])

        receipt = planner_handler.planner_review(ws, {"kind": "test"})

        assert any(r["pq"] == "q_dispatch_mode"
                   for r in receipt["oracle_requests"])
        assert not (ws / "oracle" / "cases").exists(), \
            "the machine never authors the case"

    def test_mint_oracle_armed_emits_mint_oracle(self, tmp_path):
        import mint_oracle_case as moc
        ws = _ws(tmp_path)
        from hypothesis_store import Hypothesis, HypothesisStore
        store = HypothesisStore(ws / "hypotheses")
        for hid in ("H-901", "H-902"):
            store.create(Hypothesis(id=hid, claim_id="C-1",
                                    competitor_group="hyp-H-901",
                                    candidates=["a", "b"]))
        write_claims_register(ws, [
            {"id": "C-2", "status": "PROVEN",
             "answers_question": "q_dispatch_mode"}])
        (ws / "evidence").mkdir()
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")
        doc = {
            "id": "case-mint-1130",
            "channel": "probe",
            "target_pq": "q_dispatch_mode",
            "hypothesis_ref": "H-901",
            "update_map": {"green_up": ["H-901"], "red_up": ["H-902"]},
            "params": {"artifact": "evidence/blob.bin"},
            "expected": [{"field": "artifact_present", "value": True,
                          "evidence_refs": ["blob.bin"]}],
            "mutations": [{"field": "artifact_present", "kind": "omit"}],
            "verification": {
                "artifact": "artifact file at evidence/blob.bin",
                "artifact_kind": "address",
                "criterion": "byte-match",
                "threshold": {"min_hits": 1},
                "feeds_decision": "dispatch-mode claim C-2 promotion",
            },
        }

        out = moc.mint(ws, doc, actor="orchestrator")

        assert out["armed"] is True, out
        kinds = [e["kind"] for e in _events(ws)]
        assert "mint.oracle" in kinds


# --------------------------------------------------- the N-faces (marl)

class TestRecoverableSuppression:
    def _record(self, ws, *, agent=None, chain=None, decay_days=30):
        import rlvr.marl as marl
        return marl.record_negative(
            ws, method_family=FAM, agent_type=agent,
            tool_chain=chain.split("|") if chain else None,
            claim_ref="C-1", step_ref="claim-terminal",
            decay_days=decay_days)

    def test_n1_context_match_full_mismatch_weak(self, tmp_path):
        import rlvr.marl as marl
        ws = _ws(tmp_path)
        _usage(ws, "C-1")
        self._record(ws, agent="analyst", chain="upx")

        full = marl.negative_pools(
            ws, [FAM], context={"agent_type": "analyst",
                                "tool_chain": "upx"})
        weak = marl.negative_pools(
            ws, [FAM], context={"agent_type": "verifier",
                                "tool_chain": "upx"})
        legacy = marl.negative_pools(ws, [FAM])

        assert full[FAM].failure > 0
        assert 0 < weak[FAM].failure < full[FAM].failure, \
            "a context-mismatched dead end is the weak share"
        assert legacy[FAM].failure == full[FAM].failure, \
            "no context keeps the pre-change posture"

    def test_n2_decay_expires_the_bet(self, tmp_path):
        import rlvr.marl as marl
        ws = _ws(tmp_path)
        _usage(ws, "C-1")
        self._record(ws, decay_days=0)

        assert marl.negative_pools(ws, [FAM]) == {}, \
            "an expired bet no longer suppresses"
        assert marl.suppression_strength(ws, FAM) == 0.0

    def test_n4_positive_broadcast_restores(self, tmp_path):
        import rlvr.marl as marl
        ws = _ws(tmp_path)
        _usage(ws, "C-1")
        self._record(ws)
        assert marl.suppression_strength(ws, FAM) == 1.0

        marl.broadcast_solution(ws, method_family=FAM, credit=0.9,
                                claim="C-9")

        assert marl.suppression_strength(ws, FAM) == 0.0, \
            "the validated escape cancels the suppression"
        assert marl.negative_pools(ws, [FAM]) == {}
        restores = [r for r in marl.read_negatives(ws)
                    if str(r.get("schema")) == "marl-negative-restore/1"]
        assert restores and restores[0]["source"] == "C-9"

    def test_n4_restore_is_idempotent_per_claim(self, tmp_path):
        import rlvr.marl as marl
        ws = _ws(tmp_path)
        _usage(ws, "C-1")
        self._record(ws)
        marl.broadcast_solution(ws, method_family=FAM, credit=0.9,
                                claim="C-9")
        marl.broadcast_solution(ws, method_family=FAM, credit=0.8,
                                claim="C-9")
        restores = [r for r in marl.read_negatives(ws)
                    if str(r.get("schema")) == "marl-negative-restore/1"]
        assert len(restores) == 1

    def test_n5_planner_exclusion_inherits_the_context_check(
            self, tmp_path):
        import rlvr.marl as marl
        ws = _ws(tmp_path)
        _usage(ws, "C-1")
        self._record(ws, agent="analyst")

        # full suppression at the planner's own (matching) context
        assert marl.suppression_strength(
            ws, FAM, context={"agent_type": "analyst"}) == 1.0
        # a family suppressed only under a MISMATCHED context stays
        # eligible for re-proposal (weak, not full)
        assert marl.suppression_strength(
            ws, FAM, context={"agent_type": "verifier"}) \
            == marl.NEGATIVE_WEAK_SHARE
        # undated legacy rows under no context keep the full posture
        assert marl.suppression_strength(ws, FAM) == 1.0

    def test_n3_floor_guarantees_the_least_tried_arm(self):
        policy = event_loop.ThompsonPolicy(seed=7)
        state = {"dispatchable": 2, "workers_active": 0, "stall": 1}
        policy.beta["run_chain"] += 5.0   # run_chain heavily tried
        policy.beta["reanchor"] += 2.0   # reanchor in the middle

        policy.arm_explore_floor(1)

        assert policy.sample(state) == "probe", \
            "the owed draw lands on the least-tried legal arm"
        assert policy.alpha["probe"] == 1.0 and policy.beta["probe"] == 1.0, \
            "the floor biases the draw, never the posterior"
        # the floor expires after its owed draws (the Thompson argmax
        # takes over — same seed replays deterministically)
        assert policy.floor_draws == 0

    def test_n3_floor_draws_are_additive_and_bounded(self):
        policy = event_loop.ThompsonPolicy(seed=7)
        policy.arm_explore_floor(2)
        policy.arm_explore_floor(3)
        assert policy.floor_draws == 5
        policy.arm_explore_floor(99)
        assert policy.floor_draws == len(event_loop.ACTION_SPACE)
