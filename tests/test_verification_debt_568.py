# -*- coding: utf-8 -*-
"""tests/test_verification_debt_568.py — the verification-debt feature.

D = sum(dependency-count x age-weight) over all unverified-but-depended-on
claims (the debt math; the compose and decide-table consumers retired
with #1304).

Sections:
  1. the debt module math (age saturation, dependency counting, status
     exclusions, fail-open reads, the slope prior)
  2. the compose face (retired)
  3. the decision-table gate (retired)
     PARTIAL shape rerouting, anchor-byte discipline)
  4. the statusline face (snapshot field + renderer chip)

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS,):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from rlvr import verification_debt as vdebt  # noqa: E402

NOW = datetime(2026, 10, 8, 12, 0, 0, tzinfo=timezone.utc)
OLD_TS = (NOW - timedelta(hours=72)).isoformat()
FRESH_TS = (NOW - timedelta(hours=1)).isoformat()


# ---------------------------------------------------------------- fixtures

def _ws(tmp_path: Path, name: str = "ws") -> Path:
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    return ws


def _register(ws: Path, claims: list[dict]) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims}, sort_keys=False,
                       allow_unicode=True), encoding="utf-8")


def _deps(ws: Path, depends_on: dict, competitor_groups: dict | None = None
          ) -> None:
    (ws / "claim_deps.yaml").write_text(
        yaml.safe_dump({"depends_on": depends_on,
                        "competitor_groups": competitor_groups or {}},
                       sort_keys=False), encoding="utf-8")


def _claim(cid: str, status: str = "OPEN", history: list | None = None,
           **fields) -> dict:
    c = {"id": cid, "status": status}
    if history is not None:
        c["history"] = history
    c.update(fields)
    return c


def _old_history() -> list[str]:
    return [f"worker dispatched and returned partial {OLD_TS}"]


def _spec(ws: Path) -> None:
    (ws / "task_spec.yaml").write_text(
        "primary_questions: []\n"
        "goal_verbatim: retrieve the family config\n"
        "success_criterion: family named with evidence\n"
        "verification_method: static\n", encoding="utf-8")


# ===========================================================================
# 1. the debt module math
# ===========================================================================

class TestDebtMath:
    def test_empty_workspace_reads_zero(self, tmp_path, monkeypatch):
        warns: list[tuple] = []
        monkeypatch.setattr(
            vdebt, "warn",
            lambda tag, msg, *a, **k: warns.append((tag, msg)))
        face = vdebt.debt(_ws(tmp_path), now=NOW)
        assert face["D"] == 0.0
        assert face["per_claim"] == {}
        assert face["slope"] is None
        assert face["top"] is None
        assert face["verifiable_open"] == []
        # absence is the idle face, never a degradation: a bare workspace
        # (no register at all) reads zero SILENTLY
        assert warns == []

    def test_dependency_count_is_direct_dependents(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history()),
                       _claim("C-2", "OPEN", _old_history()),
                       _claim("C-3", "OPEN", _old_history())])
        _deps(ws, {"C-2": ["C-1"], "C-3": ["C-1"]})
        face = vdebt.debt(ws, now=NOW)
        row = face["per_claim"]["C-1"]
        assert row["dependents"] == ["C-2", "C-3"]
        assert row["contribution"] == pytest.approx(2 * 2.0)
        assert face["D"] == pytest.approx(4.0)
        assert face["top"] == "C-1"
        assert face["verifiable_open"] == ["C-1"]

    def test_age_weight_saturates(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history()),
                       _claim("C-2", "OPEN")])
        _deps(ws, {"C-2": ["C-1"]})
        face = vdebt.debt(ws, now=NOW)
        # 72h >> the saturation window: capped weight
        assert face["per_claim"]["C-1"]["weight"] == vdebt.AGE_WEIGHT_CAP
        assert face["per_claim"]["C-1"]["age_hours"] == pytest.approx(72.0)

        ws2 = _ws(tmp_path, "fresh")
        _register(ws2, [_claim("C-1", "PARTIALLY-VERIFIED",
                               [f"dispatched {FRESH_TS}"]),
                        _claim("C-2", "OPEN")])
        _deps(ws2, {"C-2": ["C-1"]})
        face2 = vdebt.debt(ws2, now=NOW)
        # 1h / 24h, at the face's 4-dp rounding
        assert face2["per_claim"]["C-1"]["weight"] == pytest.approx(0.0417)
        assert face2["D"] == pytest.approx(0.0417)

    def test_terminal_park_and_stamp_contribute_zero(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, [
            _claim("C-1", "PROVEN", _old_history()),
            _claim("C-2", "PARK", _old_history()),
            _claim("C-3", "STAMP", _old_history()),
            _claim("C-9", "OPEN", _old_history()),
        ])
        _deps(ws, {"C-9": ["C-1", "C-2", "C-3"]})
        face = vdebt.debt(ws, now=NOW)
        assert face["D"] == 0.0
        assert face["per_claim"] == {}

    def test_unverified_without_dependents_is_not_debt(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history())])
        _deps(ws, {})
        face = vdebt.debt(ws, now=NOW)
        assert face["D"] == 0.0
        assert "C-1" not in face["per_claim"]

    def test_broken_register_reads_zero(self, tmp_path, monkeypatch):
        ws = _ws(tmp_path)
        (ws / "claim-register.yaml").write_text(
            "claims: [ {id: C-1, status: OPEN, history: [broken\n  - x",
            encoding="utf-8")
        warns: list[tuple] = []
        monkeypatch.setattr(
            vdebt, "warn",
            lambda tag, msg, *a, **k: warns.append((tag, msg)))
        face = vdebt.debt(ws, now=NOW)
        assert face["D"] == 0.0
        assert face["per_claim"] == {}
        assert warns, "a broken registry read must warn, never go silent"

    def test_broken_deps_reads_zero(self, tmp_path, monkeypatch):
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history())])
        (ws / "claim_deps.yaml").write_text(
            "depends_on: [C-1\n  - not: [a: map", encoding="utf-8")
        warns: list[tuple] = []
        monkeypatch.setattr(
            vdebt, "warn",
            lambda tag, msg, *a, **k: warns.append((tag, msg)))
        face = vdebt.debt(ws, now=NOW)
        assert face["D"] == 0.0
        assert warns

    def test_register_only_dep_field_fallback(self, tmp_path):
        """A fresh workspace may carry the per-claim depends_on fields
        before the DAG file has edges (the priority-ranking fallback
        precedent) — those edges count too."""
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history()),
                       _claim("C-2", "OPEN", _old_history(),
                              depends_on=["C-1"])])
        _deps(ws, {})
        face = vdebt.debt(ws, now=NOW)
        assert face["per_claim"]["C-1"]["dependents"] == ["C-2"]
        assert face["D"] == pytest.approx(2.0)

    def test_unknown_age_reads_cap_not_zero(self, tmp_path):
        """A claim with no readable transition timestamp never proves
        freshness: the saturating weight applies (under-counting debt is
        the exact diagnosed failure; over-counting only reorders work
        toward verification)."""
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED"),
                       _claim("C-2", "OPEN")])
        _deps(ws, {"C-2": ["C-1"]})
        face = vdebt.debt(ws, now=NOW)
        assert face["per_claim"]["C-1"]["age_hours"] is None
        assert face["per_claim"]["C-1"]["weight"] == vdebt.AGE_WEIGHT_CAP
        assert face["D"] == pytest.approx(2.0)

    def test_direct_dependents_only_no_transitive_closure(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history()),
                       _claim("C-2", "OPEN", _old_history()),
                       _claim("C-3", "OPEN", _old_history())])
        _deps(ws, {"C-2": ["C-1"], "C-3": ["C-2"]})
        face = vdebt.debt(ws, now=NOW)
        assert face["per_claim"]["C-1"]["dependents"] == ["C-2"]
        assert face["per_claim"]["C-2"]["dependents"] == ["C-3"]
        assert face["D"] == pytest.approx(4.0)

    def test_slope_from_prior_statusline_snapshot(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history()),
                       _claim("C-2", "OPEN")])
        _deps(ws, {"C-2": ["C-1"]})
        prior = ws / "runs" / ".kunglao-statusline.json"
        prior.write_text(json.dumps({"vd": {"D": 6.0}}), encoding="utf-8")
        face = vdebt.debt(ws, now=NOW)
        # current D = 2.0 against a stored prior of 6.0: debt paid down
        assert face["slope"] == pytest.approx(-4.0)

        (prior.parent / "none").mkdir()
        ws2 = _ws(tmp_path, "noprior")
        _register(ws2, [_claim("C-1", "PARTIALLY-VERIFIED", _old_history()),
                        _claim("C-2", "OPEN")])
        _deps(ws2, {"C-2": ["C-1"]})
        assert vdebt.debt(ws2, now=NOW)["slope"] is None

    def test_gate_constant_is_policy_visible(self):
        assert vdebt.DEBT_GATE == 8.0

    def test_gate_boundary_is_strict(self, tmp_path):
        """D exactly at the gate does not fire (strict >)."""
        ws = _ws(tmp_path)
        # one dependent x capped weight 2.0 x 4 hub claims = 8.0 exactly
        _register(ws, [_claim(f"C-{i}", "PARTIALLY-VERIFIED", _old_history())
                       for i in range(1, 5)] + [_claim("C-9", "OPEN")])
        _deps(ws, {"C-9": ["C-1", "C-2", "C-3", "C-4"]})
        face = vdebt.debt(ws, now=NOW)
        assert face["D"] == pytest.approx(vdebt.DEBT_GATE)
        assert not face["D"] > vdebt.DEBT_GATE
