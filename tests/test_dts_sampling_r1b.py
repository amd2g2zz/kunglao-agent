# -*- coding: utf-8 -*-
"""tests/test_dts_sampling_r1b.py — rc7 R1b1 DTS sampling fixes.

The card's contract, pinned result-level:

  * continuous rng: the five deterministic per-name seed derivations are
    gone (dispatch-select / qcell / qcell-select / l1plan / l1adv); the
    decision stream advances a persisted counter so two decisions in
    the same round never replay the same draws;
  * belief draws: each candidate draws ONE independent sample from its
    own belief; the drawn argmax is the selection (never a deterministic
    ratio argmax / never a top-k cut); every candidate is printed with
    its ratio as reference only + the sampler's own reasoning;
  * cold start (no evidence at the anchor): shuffle-dedup rotation —
    a persisted permutation consumed without replacement (never the
    fixed register order, never an independent redraw);
  * settle-driven ratio update: banked settlement masses move the next
    ratio (credit.banked / clawback land through the A1 reward rows);
  * the last 5 chains' credit allocation rides the receipt as a
    reference-only block (bounded, newest first, never belief mass);
  * frozen-detector disposal: a frozen_sampling_markers hit re-seeds the
    stream (reseed epoch) and emits sampler.frozen-reseeded once per
    marker window;
  * explicit seed = the reproducibility pin (explicit seed bypasses
    the counter, same seed + state replays byte-identically).
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import event_loop  # noqa: E402
from rlvr import dispatch_selection as ds  # noqa: E402
from rlvr import dts_stream  # noqa: E402
from rlvr import priors  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import strategy_store  # noqa: E402

FAM = "static-decompile"
FAM_RUN = "dynamic-trace"

_TASK_SPEC = (
    "family: native-signature\nlane: binary\n"
    "verification_method: replay-evidence\n"
    "constraints:\n  dynamic_re: allowed\n"
    "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
    "    candidates: [static-decompile, dynamic-trace]\n"
)


def _ws(tmp_path: Path, *, claims=("C-002", "C-003", "C-004")) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    rows = [{"id": cid, "status": "OPEN", "answers_question": "PQ1"}
            for cid in claims]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(_TASK_SPEC, encoding="utf-8")
    priors.seed_intake_prior(ws, families=[FAM, FAM_RUN])
    return ws


def _anchor(ws: Path) -> str:
    return qc.task_open_signature(ws)


def _settle(ws: Path, claim: str, reward: float,
            family: str = FAM) -> None:
    """Bank one settlement's MACRO reward (the A1 reward row — the
    selection feed credit lands through)."""
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": family, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim)
    assert out["appended"], out
    block = {"completion": max(reward, 0.0), "milestone_progress": 0.0,
             "cost_term": 0.0, "r": reward}
    assert qc.observe_reward(ws, claim, block,
                             rubric_version=1)["appended"]


# ----------------------------------------------------- continuous rng


class TestContinuousStream:
    def test_decision_counter_advances_inside_one_round(self, tmp_path):
        ws = _ws(tmp_path)
        first = ds.select_claims(ws, _anchor(ws), FAM)
        second = ds.select_claims(ws, _anchor(ws), FAM)
        assert first["sampler"]["stream"] == "continuous-stream"
        assert first["sampler"]["decision"] == 0
        assert second["sampler"]["decision"] == 1
        assert first["candidates"] != second["candidates"], (
            "two decisions in one round must not replay the same draws")

    def test_warm_draws_move_between_decisions(self, tmp_path):
        ws = _ws(tmp_path, claims=("C-002", "C-003"))
        _settle(ws, "C-002", 0.8)
        _settle(ws, "C-003", 0.2)
        a = ds.select_claims(ws, _anchor(ws), FAM)
        b = ds.select_claims(ws, _anchor(ws), FAM)
        ta = [a["candidates"][c]["theta"] for c in sorted(a["candidates"])]
        tb = [b["candidates"][c]["theta"] for c in sorted(b["candidates"])]
        assert ta != tb

    def test_explicit_seed_replays_and_does_not_advance_the_counter(
            self, tmp_path):
        ws = _ws(tmp_path)
        a = ds.select_claims(ws, _anchor(ws), FAM, seed=7)
        b = ds.select_claims(ws, _anchor(ws), FAM, seed=7)
        assert a == b
        assert a["sampler"]["stream"] == "explicit-seed"
        c = ds.select_claims(ws, _anchor(ws), FAM)
        assert c["sampler"]["decision"] == 0, (
            "an explicit seed must not consume the continuous counter")

    def test_stream_state_persists_on_disk(self, tmp_path):
        ws = _ws(tmp_path)
        ds.select_claims(ws, _anchor(ws), FAM)
        ds.select_claims(ws, _anchor(ws), FAM)
        doc = json.loads(
            (ws / "runs" / ".dts-stream.json").read_text(encoding="utf-8"))
        assert doc["schema"] == dts_stream.STREAM_SCHEMA
        assert doc["decisions"] == 2

    def test_stream_epoch_and_counter_move_the_seed_material(self):
        ws_dir = Path("/tmp")  # pure helper: no workspace needed for mixing
        assert ws_dir is not None
        a = dts_stream.stream_seed_int(12345, 1, 0)
        b = dts_stream.stream_seed_int(12345, 1, 1)
        c = dts_stream.stream_seed_int(12345, 2, 0)
        assert len({a, b, c}) == 3


# ------------------------------------------------- cold-start rotation


class TestColdStartRotation:
    def test_cold_start_cycles_every_claim_before_repeating(self, tmp_path):
        ws = _ws(tmp_path, claims=("C-002", "C-003", "C-004"))
        anchor = _anchor(ws)
        picks = [ds.select_claims(ws, anchor, FAM) for _ in range(3)]
        chosen = [p["chosen"] for p in picks]
        assert sorted(chosen) == ["C-002", "C-003", "C-004"], (
            "cold start must be a dedup rotation — one turn per claim")
        assert all(p["sampler"]["mode"] == "cold-rotation" for p in picks)
        fourth = ds.select_claims(ws, anchor, FAM)
        assert fourth["chosen"] in {"C-002", "C-003", "C-004"}

    def test_cold_start_is_not_the_fixed_register_order(self, tmp_path):
        picks = set()
        for seed in range(24):
            ws = _ws(tmp_path / f"s{seed}",
                     claims=("C-002", "C-003", "C-004", "C-005"))
            picks.add(ds.select_claims(ws, _anchor(ws), FAM,
                                       seed=seed)["chosen"])
        assert len(picks) >= 2, picks
        assert picks != {"C-002"}, "the register head must not be the winner"

    def test_explicit_seed_cold_pick_replays(self, tmp_path):
        ws = _ws(tmp_path)
        a = ds.select_claims(ws, _anchor(ws), FAM, seed=3)
        b = ds.select_claims(ws, _anchor(ws), FAM, seed=3)
        assert a["chosen"] == b["chosen"]
        assert a["candidates"] == b["candidates"]


# ----------------------------------------------------- belief draws


class TestBeliefDraw:
    def test_every_candidate_is_printed_with_reference_ratio_and_reasoning(
            self, tmp_path):
        ws = _ws(tmp_path, claims=("C-002", "C-003", "C-004"))
        _settle(ws, "C-002", 0.8)
        _settle(ws, "C-003", 0.2)
        rec = ds.select_claims(ws, _anchor(ws), FAM, seed=1)
        assert set(rec["candidates"]) == {"C-002", "C-003", "C-004"}
        for cand in rec["candidates"].values():
            assert {"theta", "value", "cost", "ratio",
                    "reference_ratio"} <= set(cand)
            assert cand["ratio"] == pytest.approx(
                cand["value"] / cand["cost"], abs=1e-5)
            assert cand["reference_ratio"] >= 0.0
        assert rec["sampler"]["mode"] == "belief-draw"
        assert rec["sampler"]["authority"] == "sampled-draw"
        assert rec["reasoning"]
        assert "α" not in rec["reasoning"] and "beta" not in \
            rec["reasoning"].lower()
        assert rec["reference_ranking"]
        assert len(rec["reference_ranking"]) == 3
        # the chosen claim is the argmax of the SAMPLED draws
        ratios = {c: v["ratio"] for c, v in rec["candidates"].items()}
        best = max(ratios[c] for c in ratios)
        assert ratios[rec["chosen"]] == pytest.approx(best)

    def test_reference_ratio_does_not_force_selection(self, tmp_path):
        ws = _ws(tmp_path, claims=("C-002", "C-003"))
        for _ in range(6):
            _settle(ws, "C-002", 0.9)
        anchor = _anchor(ws)
        wins = sum(1 for seed in range(64)
                   if ds.select_claims(ws, anchor, FAM,
                                       seed=seed)["chosen"] == "C-003")
        assert wins >= 1, (
            "belief width must give the lower-reference-ratio arm real "
            "probability (ratio 大≠必选)")
        rec = ds.select_claims(ws, anchor, FAM, seed=1)
        assert rec["reference_ranking"][0] == "C-002"

    def test_never_top_k_every_candidate_is_visible(self, tmp_path):
        claims = tuple(f"C-{i:03d}" for i in range(2, 12))
        ws = _ws(tmp_path, claims=claims)
        rec = ds.select_claims(ws, _anchor(ws), FAM, seed=2)
        assert len(rec["candidates"]) == 10
        assert len(rec["reference_ranking"]) == 10
        assert "top_k" not in json.dumps(rec["sampler"])


# -------------------------------------------- settle-driven ratio


class TestSettleDrivenRatio:
    def test_banked_credit_moves_the_next_ratio(self, tmp_path):
        ws = _ws(tmp_path, claims=("C-002",))
        anchor = _anchor(ws)
        before = ds.select_claims(ws, anchor, FAM, seed=1)
        assert before["candidates"]["C-002"]["cell"]["success"] == 0.0
        base = before["candidates"]["C-002"]["reference_ratio"]
        _settle(ws, "C-002", 1.0)
        after = ds.select_claims(ws, anchor, FAM, seed=1)
        assert after["candidates"]["C-002"]["cell"]["success"] > 0.0
        assert after["candidates"]["C-002"]["reference_ratio"] > base

    def test_failure_mass_discounts_the_ratio(self, tmp_path):
        ws = _ws(tmp_path, claims=("C-002",))
        anchor = _anchor(ws)
        base = ds.select_claims(ws, anchor, FAM, seed=1)[
            "candidates"]["C-002"]["reference_ratio"]
        _settle(ws, "C-002", -1.0)
        neg = ds.select_claims(ws, anchor, FAM, seed=1)["candidates"]["C-002"]
        assert neg["cell"]["failure"] > 0.0
        assert neg["reference_ratio"] < base

    def test_clawback_event_lands_through_the_settle_face(self, tmp_path):
        """credit.banked / credit.clawback are emitted by the settlement
        feed; the ratio derives from the banked masses they feed."""
        from rlvr.settlement_feed import (
            emit_credit_banked, emit_credit_clawback)
        ws = _ws(tmp_path, claims=("C-002",))
        (ws / "runs" / ".event-loop.json").write_text(
            json.dumps({"schema": "event-loop/1", "listeners": [],
                        "events": []}), encoding="utf-8")
        _settle(ws, "C-002", 0.6)
        before = [e["kind"] for e in event_loop._read(ws)["events"]]
        assert before.count("credit.banked") >= 1
        assert emit_credit_banked(ws, FAM) is None
        emit_credit_clawback(ws, FAM, -0.2, "audit")
        kinds = [e["kind"] for e in event_loop._read(ws)["events"]]
        assert kinds.count("credit.banked") == before.count("credit.banked") + 1
        assert kinds.count("credit.clawback") == 1
        rec = ds.select_claims(ws, _anchor(ws), FAM, seed=1)
        assert rec["candidates"]["C-002"]["cell"]["success"] > 0.0


# ------------------------------------------ last-5 chains reference


class TestRecentChainsReference:
    def test_last_five_chains_are_reference_only(self, tmp_path):
        from rlvr import rollout_chain as rc
        ws = _ws(tmp_path, claims=("C-002",))
        for i in range(7):
            out = rc.open(ws, claim="C-002", method_family=FAM,
                          action="orchestration.dispatch", params=None,
                          dispatch_id=f"d-{i}", agent="kunglao-worker")
            assert out["appended"], out
            rc.close(ws, out["chain_id"], "censored")
        rec = ds.select_claims(ws, _anchor(ws), FAM, seed=1)
        ref = rec["recent_chains_reference"]
        assert ref["window"] == 5
        assert ref["reference_only"] is True
        assert len(ref["rows"]) == 5
        assert [r["chain_id"] for r in ref["rows"]] == [
            "rl-7", "rl-6", "rl-5", "rl-4", "rl-3"]
        assert all("ratio" not in r and "theta" not in r
                   for r in ref["rows"])
        assert "non-stationary" in ref["note"]

    def test_reference_window_is_bounded(self, tmp_path):
        from rlvr import rollout_chain as rc
        ws = _ws(tmp_path, claims=("C-002",))
        for i in range(3):
            rc.open(ws, claim="C-002", method_family=FAM,
                    action="orchestration.dispatch", params=None,
                    dispatch_id=f"d-{i}", agent="kunglao-worker")
        rec = ds.select_claims(ws, _anchor(ws), FAM, seed=1)
        assert len(rec["recent_chains_reference"]["rows"]) == 3


# ------------------------------------------- frozen detector disposal


class TestFrozenMarkerDisposal:
    @staticmethod
    def _frozen_tail(ws: Path) -> None:
        rows = []
        for rnd in (1, 2, 3, 4):
            rows.append({
                "ts": f"2026-12-26T00:00:0{rnd}Z",
                "actor": "priority_ratio", "action": "rank_feeds",
                "detail": json.dumps({"input_fingerprint": {
                    "rng_base": 7, "round": rnd}}),
            })
        p = ws / "runs" / "logs" / "kunglao-2026-12-26.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                     encoding="utf-8")

    def test_marker_fires_the_detector(self, tmp_path):
        ws = _ws(tmp_path)
        self._frozen_tail(ws)
        marks = dts_stream.frozen_markers(ws)
        assert len(marks) == 1

    def test_marker_reseeds_and_emits_once(self, tmp_path):
        ws = _ws(tmp_path)
        self._frozen_tail(ws)
        first = ds.select_claims(ws, _anchor(ws), FAM)
        assert first["sampler"]["reseed_epoch"] == 1
        events = event_loop._read(ws)["events"]
        kinds = [e["kind"] for e in events]
        assert kinds.count("sampler.frozen-reseeded") == 1
        row = next(e for e in events
                   if e["kind"] == "sampler.frozen-reseeded")
        assert row["detail"]["windows"] == 1
        second = ds.select_claims(ws, _anchor(ws), FAM)
        assert second["sampler"]["reseed_epoch"] == 1
        kinds2 = [e["kind"] for e in event_loop._read(ws)["events"]]
        assert kinds2.count("sampler.frozen-reseeded") == 1

    def test_clean_tail_keeps_the_reseed_epoch(self, tmp_path):
        ws = _ws(tmp_path)
        rec = ds.select_claims(ws, _anchor(ws), FAM)
        assert rec["sampler"]["reseed_epoch"] == 0
        kinds = [e["kind"] for e in event_loop._read(ws)["events"]]
        assert "sampler.frozen-reseeded" not in kinds


# -------------------------------------- static pin: no name-keyed seeds


def test_five_deterministic_child_seed_sites_are_gone() -> None:
    """The five per-name deterministic seed derivations are
    deleted from the learning faces."""
    sources = {
        "scripts/rlvr/dispatch_selection.py": ROOT / "scripts/rlvr/dispatch_selection.py",
        "scripts/rlvr/q_cells.py": ROOT / "scripts/rlvr/q_cells.py",
        "scripts/rlvr/l1_planner.py": ROOT / "scripts/rlvr/l1_planner.py",
    }
    needles = ("dispatch-select/", "qcell/", "qcell-select/",
               "l1plan/", "l1adv/")
    for label, path in sources.items():
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            assert needle not in text, f"{label} still carries {needle!r}"


# ------------------------------------------- family draw continuity


class TestMethodSampleStream:
    def test_method_sample_advances_within_a_round(self, tmp_path):
        ws = _ws(tmp_path)
        store = strategy_store.PosteriorStrategyStore(ws)
        first = store.method_sample(_anchor(ws))
        second = store.method_sample(_anchor(ws))
        assert first is not None and second is not None
        assert first != second, (
            "two decisions in one round must not replay the same family "
            "draw")
        assert first["family"] in ("static-decompile", "dynamic-trace")

    def test_same_state_fresh_workspace_replays_the_first_decision(
            self, tmp_path):
        a = _ws(tmp_path / "a")
        b = _ws(tmp_path / "b")
        ra = strategy_store.PosteriorStrategyStore(a).method_sample(
            _anchor(a))
        rb = strategy_store.PosteriorStrategyStore(b).method_sample(
            _anchor(b))
        assert ra == rb

    def test_explicit_seed_pins_the_family_draw(self, tmp_path):
        ws = _ws(tmp_path)
        store = strategy_store.PosteriorStrategyStore(ws)
        a = store.method_sample(_anchor(ws), seed=5)
        b = store.method_sample(_anchor(ws), seed=5)
        assert a == b


# ------------------------------- sibling sampling faces ride the stream


class TestSiblingSamplingFacesStream:
    def test_q_cells_default_draw_rides_the_workspace_stream(self, tmp_path):
        ws = _ws(tmp_path)
        sig = _anchor(ws)
        store = qc.JSONLQStore(ws)
        prior = {FAM: 1.0, FAM_RUN: 1.0}
        before = dts_stream.DecisionStream(ws).load()["decisions"]
        first = qc.sample_method_family(sig, prior, store)
        second = qc.sample_method_family(sig, prior, store)
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 2
        assert first != second, (
            "a workspace-backed store samples the continuous stream")

    def test_q_cells_in_memory_store_keeps_the_pure_replay_default(self):
        store = qc.InMemoryStore(())
        prior = {FAM: 1.0, FAM_RUN: 1.0}
        r1 = qc.sample_method_family("5e5e5e5e5e5e", prior, store)
        r2 = qc.sample_method_family("5e5e5e5e5e5e", prior, store)
        assert r1 == r2
        pinned = qc.sample_method_family(
            "5e5e5e5e5e5e", prior, store, rng=random.Random(3))
        assert pinned == qc.sample_method_family(
            "5e5e5e5e5e5e", prior, store, rng=random.Random(3))

    def test_learner_draw_and_uniform_envelope_ride_the_stream(
            self, tmp_path, monkeypatch):
        from e2e import checkpoints
        from rlvr import credit_keys
        ws = _ws(tmp_path)
        before = dts_stream.DecisionStream(ws).load()["decisions"]
        assert credit_keys.learner_draw(ws, {FAM: 1.0}) is not None
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 1
        monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
        fam, receipt = checkpoints._sample_envelope_family(ws)
        assert fam and receipt is not None
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 2
        # an explicit seed pins the uniform draw without consuming it
        fam_a, rec_a = checkpoints._sample_envelope_family(ws, seed=5)
        fam_b, rec_b = checkpoints._sample_envelope_family(ws, seed=5)
        assert (fam_a, rec_a) == (fam_b, rec_b)
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 2

    def test_source_reliability_draws_require_an_rng(self, tmp_path):
        from rlvr import source_reliability as sr
        from rlvr import step_credit as sc
        ws = _ws(tmp_path)
        labeled = {"status": "PROVEN", "verify_status": "passes",
                   "source": "ghidra", "reference_class": "derived"}
        view = sr.fold(ws=ws)
        with pytest.raises(ValueError):
            view.theta(labeled)
        before = dts_stream.DecisionStream(ws).load()["decisions"]
        weight = sr.reliability_weight(labeled, ws=ws)
        assert 0.0 < weight < 1.0
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 1
        pin_a = sc.weighted_step_credit([labeled], ws=ws,
                                        rng=random.Random(7))
        pin_b = sc.weighted_step_credit([labeled], ws=ws,
                                        rng=random.Random(7))
        assert pin_a == pin_b
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 1
        streamed = sc.step_credit([labeled], ws=ws)
        assert 0.0 <= streamed <= sc.item_credit(labeled)
        assert dts_stream.DecisionStream(ws).load()["decisions"] == \
            before + 2


# ------------------------------------- stream state robustness


class TestStreamRobustness:
    def test_corrupt_state_reads_empty_and_next_draw_heals(self, tmp_path):
        ws = _ws(tmp_path)
        stream = dts_stream.DecisionStream(ws)
        stream.state_path.parent.mkdir(parents=True, exist_ok=True)
        stream.state_path.write_text("{not json", encoding="utf-8")
        assert stream.load() == stream._empty_state()
        stream.state_path.write_text(json.dumps({"schema": "wrong/1"}),
                                     encoding="utf-8")
        assert stream.load() == stream._empty_state()
        ctx = stream.next_draw()
        assert ctx.stream == "continuous-stream"
        assert stream.load()["decisions"] == 1

    def test_injected_rng_context_and_replay(self, tmp_path):
        ws = _ws(tmp_path)
        stream = dts_stream.DecisionStream(ws)
        a = stream.next_draw(rng=random.Random(2))
        b = stream.next_draw(rng=random.Random(2))
        assert (a.stream, a.decision, a.explicit) == (
            "injected-rng", None, False)
        assert a.rng.random() == b.rng.random()
        assert not stream.state_path.exists()

    def test_decision_draw_shorthand_with_seed(self, tmp_path):
        ws = _ws(tmp_path)
        ctx = dts_stream.decision_draw(ws, seed=9)
        assert ctx.stream == "explicit-seed" and ctx.explicit is True
        assert ctx.rng.random() == random.Random(9).random()

    def test_rotation_pick_empty_raises(self, tmp_path):
        stream = dts_stream.DecisionStream(_ws(tmp_path))
        ctx = stream.next_draw(seed=1)
        with pytest.raises(ValueError):
            stream.rotation_pick([], ctx)

    def test_rotation_pick_explicit_replays_and_skips_bag(self, tmp_path):
        ws = _ws(tmp_path)
        stream = dts_stream.DecisionStream(ws)
        first = stream.rotation_pick(["C-2", "C-1"],
                                     stream.next_draw(seed=3))
        again = stream.rotation_pick(["C-2", "C-1"],
                                     stream.next_draw(seed=3))
        assert first == again
        assert not stream.state_path.exists()
        injected = stream.rotation_pick(
            ["C-2", "C-1"], stream.next_draw(rng=random.Random(4)))
        assert injected in {"C-1", "C-2"}

    def test_rotation_bag_reshuffles_when_claim_set_changes(self, tmp_path):
        ws = _ws(tmp_path)
        stream = dts_stream.DecisionStream(ws)
        picked = stream.rotation_pick(["C-1", "C-2"],
                                      stream.next_draw())
        assert picked in {"C-1", "C-2"}
        assert sorted(stream.load()["bag"]["order"]) == ["C-1", "C-2"]
        picked2 = stream.rotation_pick(["C-1", "C-2", "C-3"],
                                       stream.next_draw())
        assert picked2 in {"C-1", "C-2", "C-3"}
        doc = stream.load()
        assert sorted(doc["bag"]["order"]) == ["C-1", "C-2", "C-3"]
        assert doc["bag"]["pos"] == 1

    def test_frozen_markers_empty_workspace(self, tmp_path):
        assert dts_stream.frozen_markers(_ws(tmp_path)) == []

    def test_multiple_frozen_windows_emit_one_event_each(self, tmp_path):
        ws = _ws(tmp_path)
        rows = []
        for rnd, base in ((1, 7), (2, 7), (3, 7),
                          (4, 8), (5, 8), (6, 8), (7, 8)):
            rows.append({
                "ts": f"2026-12-26T00:00:0{rnd}Z",
                "actor": "priority_ratio", "action": "rank_feeds",
                "detail": json.dumps({"input_fingerprint": {
                    "rng_base": base, "round": rnd}}),
            })
        p = ws / "runs" / "logs" / "kunglao-2026-12-26.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                     encoding="utf-8")
        events: list = []
        stream = dts_stream.DecisionStream(
            ws, emit=lambda kind, detail: events.append((kind, detail)))
        out = stream.dispose_frozen_markers()
        assert out == {"reseeded": True, "windows": 2,
                       "reseed_epoch": 2}
        assert [k for k, _ in events] == \
            ["sampler.frozen-reseeded"] * 2
        assert events[0][1]["sampled"] == [[1, 2, 3]]
        assert events[1][1]["sampled"] == [[4, 5, 6, 7]]
        again = stream.dispose_frozen_markers()
        assert again["reseeded"] is False
        assert len(events) == 2
        assert stream.load()["reseed_epoch"] == 2
