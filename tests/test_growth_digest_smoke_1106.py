# -*- coding: utf-8 -*-
"""tests/test_growth_digest_smoke_1106.py — the growth-loop digest smoke
(the growth-loop card acceptance: "growth events visible in the RL
digest line").

One mock-layer round drives the full growth chain and pins the digest
face on the outcome:

  chain 终态 (rollout_chain.close -> the ``chain.terminal`` event)
    -> the loop consumes it through the declared planner handler row
       (the plan lands)
    -> the settle beat runs the growth mint pass (``mint.claim``)
    -> a model-authored case arms through mint_oracle_case
       (``mint.oracle``; the machine only validates — it never authors)
    -> every event lands in the loop's event stream
       (runs/.event-loop.json)
    -> the RL digest line renders the ``growth=[...]`` segment over the
       mint.claim / mint.oracle / negative.recorded counts.

The negative path is pinned the same way (a refuted settlement ->
``negative.recorded`` -> the same digest segment), and the rate-limit
face is pinned re-arming on a NEW growth event (movement emits; an
unchanged decision never does).

The real chain-unit smoke rides the rc4 smoke budget — this file is the
mock-layer demo only.

All fixtures SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

# the twin-stability rule: test modules must NOT insert
# scripts/hooks onto sys.path — pytest.ini pythonpath is the only
# insertion point (scripts/ + tests/ are already on it).

import event_loop  # noqa: E402
import planner_handler  # noqa: E402
from _factories import write_claims_register  # noqa: E402

FAM = "upx-unpack"
NOW = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")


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


def _write_strategy(ws: Path, *, tick: int = 3, ts: str | None = None,
                    lead: str | None = "static-decompile") -> Path:
    """Version ONE round-strategy object (the compose single-point's
    on-disk shape) so the digest reads exactly what the producer
    wrote."""
    directory = ws / "runs" / "round-strategy"
    directory.mkdir(parents=True, exist_ok=True)
    obj = {
        "schema": "round-strategy/1",
        "tick": tick,
        "ts": ts if ts is not None else _iso(NOW),
        "state_fingerprint": "fp-1",
        "composed_from": [],
        "dispatch": {"method_lead": lead, "anti_hints": [],
                     "budget_hint": None},
        "loop": {"monitor_focus": [], "ping_policy": "event_driven_guardian",
                 "stall_rules": []},
        "hooks": {"cards": []},
        "amendments": [],
        "content_hash": "0" * 64,
    }
    path = directory / f"tick-{tick:04d}.yaml"
    path.write_text(yaml.safe_dump(obj, sort_keys=True), encoding="utf-8")
    return path


def _die_unknown(ws: Path) -> None:
    """The derived situational unknown (the growth pass's trigger)."""
    (ws / "evidence").mkdir(exist_ok=True)
    (ws / "evidence" / "die.json").write_text(json.dumps(
        {"derived": {"detected_packer": "VMProtect"}}), encoding="utf-8")


# ------------------------------------------------------------- the round

class TestGrowthRoundSmoke:
    def test_round_smoke_chain_terminal_to_growth_digest(self, tmp_path):
        """THE demo round: chain 终态 -> planner -> mint.claim +
        mint.oracle, every event in the stream, and the RL digest line
        rendering the growth segment over them."""
        import mint_oracle_case as moc
        import rl_digest
        import rlvr.rollout_chain as rc
        from hypothesis_store import Hypothesis, HypothesisStore
        ws = _bind(_ws(tmp_path))
        write_claims_register(ws, [
            {"id": "C-001", "status": "open"},
            {"id": "C-2", "status": "PROVEN",
             "answers_question": "q_dispatch_mode",
             "promotion_gate": "gate"}])
        _die_unknown(ws)
        store = HypothesisStore(ws / "hypotheses")
        for hid in ("H-901", "H-902"):
            store.create(Hypothesis(id=hid, claim_id="C-2",
                                    competitor_group="hyp-H-901",
                                    candidates=["a", "b"]))

        # 1. the chain 终态 (the planner trigger)
        out = rc.open(ws, claim="C-001", method_family=FAM,
                      action="dispatch", params={},
                      dispatch_id="d-1", agent="analyst")
        rc.close(ws, out["chain_id"], "failed")
        # 2. a settle rides the beat (the growth mint pass rides it too)
        event_loop.emit(ws, "settle.appended",
                        {"row": {"claim": "C-001", "credit": 0.0}})
        # 3. the loop's exit verdict
        event_loop.emit(ws, "run.exhausted", {"task": "t"})

        reason = asyncio.run(event_loop.run_loop(ws, session="smoke-1106",
                                                 seed=5))

        assert reason == "terminal"
        assert (ws / "plan.md").is_file(), "the planner responded"
        # 4. the model authors the case; the machine validates + arms
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")
        doc = {
            "id": "case-growth-smoke-1106",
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
        receipt = moc.mint(ws, doc, actor="orchestrator")
        assert receipt["armed"] is True, receipt

        # every growth event of the round landed in the stream
        kinds = [e["kind"] for e in _events(ws)]
        assert "chain.terminal" in kinds
        assert "mint.claim" in kinds, kinds
        assert "mint.oracle" in kinds, kinds

        # 5. the acceptance face: the digest line renders the segment
        _write_strategy(ws, tick=7, ts=_iso(NOW - timedelta(minutes=7)),
                        lead="dynamic-trace")
        line = rl_digest.render(ws, now=NOW)
        assert line.endswith("growth=[mint.claim:1 mint.oracle:1]"), line

    def test_negative_path_lands_negative_recorded_in_digest(
            self, tmp_path):
        """The negative path: a refuted settlement records the class-
        level dead end (``negative.recorded``) and the digest segment
        carries it the same way."""
        import rl_digest
        from rlvr import crystallize, q_cells
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "IN_PROGRESS"}])
        q_cells.append_observation(
            ws, "eeee00000000", FAM, None, source="dispatch", claim="C-1",
            agent="analyst", tools=["upx"],
            arm_key_col=q_cells.arm_key(FAM, "facts_snapshot", "none", 0))

        crystallize.crystallize_claim_terminal(ws, "C-1", "REFUTED")

        kinds = [e["kind"] for e in _events(ws)]
        assert "negative.recorded" in kinds, kinds
        _write_strategy(ws, tick=3)
        line = rl_digest.render(ws, now=NOW)
        assert line.endswith("growth=[negative.recorded:1]"), line


# ------------------------------------------------- the digest face pins

class TestDigestSegment:
    def test_growth_segment_shape_byte_for_byte(self, tmp_path):
        """The determinism wall holds over the growth segment too: a
        pure template over the registry counts (alphabetical kinds,
        n:n counts)."""
        import rl_digest
        ws = _ws(tmp_path)
        for pq in ("q_a", "q_b"):
            event_loop.emit(ws, "mint.claim", {"pq_id": pq})
        event_loop.emit(ws, "mint.oracle", {"case": "case-x"})
        _write_strategy(ws, tick=7, ts=_iso(NOW - timedelta(minutes=7)),
                        lead="dynamic-trace")

        line = rl_digest.render(ws, now=NOW)

        assert line == ("RL: lead=dynamic-trace(7m) last-settle=none "
                        "round=7 growth=[mint.claim:2 mint.oracle:1]")

    def test_no_growth_keeps_the_pre_growth_loop_line_byte_identical(
            self, tmp_path):
        """No growth events -> no segment: the line is byte-identical
        to the pre-growth-loop template (the absent face, never a zero
        decorated as data)."""
        import rl_digest
        ws = _ws(tmp_path)
        _write_strategy(ws, tick=7, ts=_iso(NOW - timedelta(minutes=7)),
                        lead="dynamic-trace")

        assert rl_digest.render(ws, now=NOW) == \
            "RL: lead=dynamic-trace(7m) last-settle=none round=7"

    def test_new_growth_event_re_arms_the_rate_limited_line(
            self, tmp_path):
        """The rate limit suppresses an UNCHANGED decision; a NEW growth
        event is real movement — the line re-arms (a suppressed segment
        would defeat the acceptance)."""
        import rl_digest
        ws = _ws(tmp_path)
        _write_strategy(ws)
        assert rl_digest.emit(ws, now=NOW) is not None
        assert rl_digest.emit(ws, now=NOW + timedelta(minutes=1)) is None

        event_loop.emit(ws, "mint.claim", {"pq_id": "q_mode"})

        line = rl_digest.emit(ws, now=NOW + timedelta(minutes=2))
        assert line is not None
        assert "growth=[mint.claim:1]" in line

    def test_consumed_growth_events_still_count(self, tmp_path):
        """Consumption marks ``consumed_by`` — it does not erase: the
        digest counts the registry window, not the unconsumed tail
        (visibility is a record of what happened)."""
        import rl_digest
        ws = _ws(tmp_path)
        event_loop.emit(ws, "mint.oracle", {"case": "case-x"})
        event_loop.consume(ws, "mint.")

        _write_strategy(ws, tick=3)
        line = rl_digest.render(ws, now=NOW)
        assert "growth=[mint.oracle:1]" in line
