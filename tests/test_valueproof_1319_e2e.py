# -*- coding: utf-8 -*-
"""tests/test_valueproof_1319_e2e.py — the real-sample E2E carrier pins
for the value-proof program: counterfactual attribution, progress
correlation, the family-conditioned engagement (operator shift, decoy
path, controls), and the deterministic trajectory bundle."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _valueproof_l2_1319 as l2  # noqa: E402
from _realsample1316 import DockerRunner  # noqa: E402
from _realsample_e2e_1316 import TrajectoryBundle  # noqa: E402

TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture(scope="module")
def runtime(tmp_path_factory):
    if not DockerRunner.available():
        pytest.skip("docker daemon unavailable: the real-sample carrier "
                    "runs the sample in the isolation container")
    return l2.SampleRuntime(
        base=tmp_path_factory.mktemp("vp1319-e2e") / "runtime").ensure()


def _engagement(runtime, root: Path, arm_mode: str, seed: int,
                chains: int):
    spec = l2.LicenseEngagementSpec(runtime.spec, chains)
    ws = l2.EngagementWorkspace(root / f"{arm_mode}-{seed}", spec,
                                runtime.solution).stage()
    loop = l2.EngagementLoopWithSeed(
        ws, spec, runtime.solution, container=runtime.container,
        arm_mode=arm_mode, base_seed=seed)
    records = loop.run_engagement(chains)
    return loop, records


@pytest.mark.docker
class TestRealSampleCarrier:
    def test_counterfactual_attribution(self, runtime, tmp_path):
        result = l2.CounterfactualRun(runtime).run_seed(2, tmp_path)
        assert result["attribution_binary"] is True
        assert result["leakage_delta"] == 0.0
        assert result["neighbor_rows_identical"] is True
        assert len(result["changed_cells"]) == 1
        assert result["stage3_family"] in result["changed_cells"][0]

    def test_progress_correlation(self, runtime, tmp_path):
        result = l2.ProgressCorrelation(runtime).run([2], tmp_path)
        assert result["n_pairs"] == 9
        assert result["spearman_rho"] >= 0.8
        assert result["progress_levels"] == [0.0, 1.0]

    def test_trajectory_bundle_replay(self, runtime, tmp_path):
        carrier = l2.BundleCarrier(runtime).build(tmp_path, 2)
        assert carrier["schema"] == "trajectory-bundle/1316"
        assert carrier["expected_schema"] == carrier["schema"]
        assert carrier["byte_identical_replay"] is True
        bundle = carrier["bundle"]
        for key in ("chains", "steps", "selection_receipts",
                    "policy_receipts", "settlement_rows", "regret_curve",
                    "posterior_evolution"):
            assert key in bundle, key
        assert len(bundle["steps"]) == 3
        assert bundle["regret_curve"]["n_decisions"] == 3
        text = TrajectoryBundle.to_json(bundle)
        assert not TIMESTAMP_RE.search(text)
        assert not UUID_RE.search(text)
        assert str(tmp_path) not in text
        assert "/tmp/" not in text and "/Users/" not in text


@pytest.mark.docker
class TestEngagement:
    def test_loop_shift_and_control_flatness(self, runtime, tmp_path):
        loop, records = _engagement(runtime, tmp_path, "loop", 2, 4)
        assert records, "the engagement ran no chains"
        assert any(r["solved"] for r in records)
        solved = [r for r in records if r["solved"]]
        failed = [r for r in records if not r["solved"]]
        assert all(r["selected_delta"] > 0 for r in solved)
        assert all(r["selected_delta"] < 0 for r in failed)
        assert all(r["family"] == l2.SUCCESS_ARM for r in solved)
        _, frozen_records = _engagement(runtime, tmp_path, "frozen", 2, 4)
        _, bare_records = _engagement(runtime, tmp_path, "bare", 2, 4)
        assert all(r["selected_delta"] == 0.0 for r in frozen_records)
        assert all(r["selected_delta"] == 0.0 for r in bare_records)
        strip = lambda rows: [
            {k: v for k, v in r.items() if k != "before" and k != "after"}
            for r in rows]
        assert strip(frozen_records) == strip(bare_records)
        assert [r["family"] for r in frozen_records] == \
            [r["family"] for r in bare_records]

    def test_family_conditioned_outcomes_and_decoy_path(self, runtime,
                                                         tmp_path):
        loop, records = _engagement(runtime, tmp_path, "loop", 6, 6)
        solved = [r for r in records if r["solved"]]
        assert solved and all(r["family"] == l2.SUCCESS_ARM
                              for r in solved)
        assert all(not r["solved"] for r in records
                   if r["family"] != l2.SUCCESS_ARM)
        decoy = next((r for r in records
                      if r["family"] == l2.DEAD_ARM), None)
        if decoy is not None:
            claim = decoy["claim"]
            artifact = loop.ws / f"evidence/verdict-{claim}.txt"
            assert artifact.read_text(encoding="utf-8").strip() == \
                str(runtime.spec.static_decoy()["decoy_serial"])
            assert runtime.container.verify_stdout(
                str(runtime.spec.static_decoy()["decoy_serial"])) == \
                str(runtime.spec.goldens["reject_stdout"])

    def test_engagement_bundle_is_deterministic(self, runtime, tmp_path):
        loop, _ = _engagement(runtime, tmp_path, "loop", 2, 3)
        first = TrajectoryBundle.to_json(TrajectoryBundle(loop).build())
        second = TrajectoryBundle.to_json(TrajectoryBundle(loop).build())
        assert first == second
        assert not TIMESTAMP_RE.search(first)
        assert str(tmp_path) not in first

    def test_crash_resume_vehicle(self, runtime):
        result = l2.CrashResumeVehicle(runtime).run(seed=2)
        assert result["first_terminal"] == "failed"
        assert result["step_rows_after_crash"] == 0
        assert result["resume_terminal"] == "solved"
        assert result["step_rows_after_resume"] == 1
        assert result["no_lost_or_double_credit"] is True
