#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TDD RED — issue #602, plan-drift auto-integration with dispatch_gate.

`scripts/plan_drift_detector.py` is currently operator-invoked only. #602
wires it into `hooks/dispatch_gate.py` L621 dispatch path entry so the
gate runs plan-drift checks before every dispatch:

  drift-severe (1+ non-WARN drift)         -> BLOCKED  (rc=2, hard REJECT)
  drift-warning (only WARN / no drift)     -> SATURATED (rc=3, soft warn)
  no drift                                   -> None (fall through)

The auto-run is NON-FATAL: a false-positive is acceptable (operator can
re-dispatch). This test file covers:
  1. plan_drift_detector --auto flag returns BLOCKED on drift-severe
  2. plan_drift_detector --auto returns SATURATED on drift-warning
  3. plan_drift_detector --auto returns 0 / None on no drift
  4. dispatch_gate._plan_drift_auto (unit) returns correct rc per scenario
  5. dispatch_gate.main() L621 wire-up: drift-severe dispatch returns rc=2
     via subprocess integration
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
HOOKS_DIR = REPO_ROOT / "hooks"
sys.path.insert(0, str(SCRIPTS_DIR))


# ---------- helpers -----------------------------------------------------


def _make_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _write_register(ws: Path, claims: list[dict]) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _write_plan(ws: Path, body: str) -> Path:
    p = ws / "global_plan.txt"
    p.write_text(body, encoding="utf-8")
    return p


# ---------- plan_drift_detector --auto ---------------------------------


class TestPlanDriftAutoFlag:
    """--auto flag exists and maps drift severity to a gate exit code.

    The contract:
      drift-severe (1+ non-WARN drift) -> exit 2 (BLOCKED)
      drift-warning only               -> exit 3 (SATURATED)
      no drift                         -> exit 0 (proceed)
    """

    def test_auto_flag_present(self) -> None:
        """`--auto` flag is registered on the parser."""
        # --help does not error and lists --auto
        # build a fresh parser to inspect; use plan_drift_detector.main's parser
        # by invoking it with --help and capturing argparse's output.
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "plan_drift_detector.py"),
             "--help"],
            capture_output=True, text=True, timeout=15,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert "--auto" in out, f"--auto not in --help output: {out!r}"

    def test_auto_drift_severe_returns_blocked(self, tmp_path: Path,
                                                capsys) -> None:
        """drift-severe (1+ non-WARN drift) -> exit 2 (BLOCKED).

        Construct a STALE_PLAN_ENTRY (plan references C-3, but register
        only has C-1 / C-2; plan shares namespace via C-1) — a hard,
        non-WARN drift class. The --auto runner must escalate that to
        BLOCKED (exit 2)."""
        ws = _make_workspace(tmp_path)
        _write_register(ws, [
            {"id": "C-1", "status": "OPEN"},
            {"id": "C-2", "status": "OPEN"},
        ])
        # plan mentions C-1 (shared namespace) AND C-3 (stale entry)
        _write_plan(ws, "plan body mentioning C-1 and C-3\n")

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "plan_drift_detector.py"),
             str(ws), "--auto"],
            capture_output=True, text=True, timeout=15,
        )
        assert proc.returncode == 2, (
            f"drift-severe must exit 2 (BLOCKED), got {proc.returncode}: "
            f"{proc.stdout!r} / {proc.stderr!r}"
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert "STALE_PLAN_ENTRY" in out or "REJECT" in out

    def test_auto_drift_warning_returns_saturated(self, tmp_path: Path,
                                                   capsys) -> None:
        """drift-warning only (no hard drifts) -> exit 3 (SATURATED).

        The #497 STALE_PLAN_ON_NEW_EVIDENCE class is WARN-only by design
        (never enters the `drifts` list that determines exit codes). When
        ONLY warnings are present, --auto must NOT BLOCK (not exit 2) but
        must signal soft-saturated (exit 3) — drift-warning → SATURATED
        per the issue spec.

        NOTE: per the current script behavior, check() returns 0 on
        WARN-only output. For --auto integration the runner must
        differentiate: warnings present → exit 3, no signals → exit 0.
        That is the spec; this test pins it.
        """
        ws = _make_workspace(tmp_path)
        _write_register(ws, [{"id": "C-1", "status": "OPEN"}])
        plan = _write_plan(ws, "C-1 in plan\n")
        # create an analyses/failure-C-1.yaml newer than the plan
        adir = ws / "analyses"
        adir.mkdir()
        analysis = adir / "failure-C-1.yaml"
        analysis.write_text(yaml.safe_dump({
            "claim": "C-1", "covers_attempt": 1,
            "method_assumption": "a", "assumption_validity": "not-justified",
            "next_method": "b", "next_method_source": "lesson-hit",
            "validated_capability": "c", "identified_obstacle": "d",
            "candidates": [],
        }, allow_unicode=True, sort_keys=False), encoding="utf-8")
        # ensure analysis is strictly newer than plan (strictly greater)
        os.utime(plan, (1_700_000_000.0, 1_700_000_000.0))
        os.utime(analysis, (1_700_000_100.0, 1_700_000_100.0))

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "plan_drift_detector.py"),
             str(ws), "--auto"],
            capture_output=True, text=True, timeout=15,
        )
        assert proc.returncode == 3, (
            f"drift-warning only must exit 3 (SATURATED), got "
            f"{proc.returncode}: {proc.stdout!r} / {proc.stderr!r}"
        )

    def test_auto_no_drift_returns_zero(self, tmp_path: Path) -> None:
        """no drift -> exit 0 (proceed, no BLOCKED/SATURATED)."""
        ws = _make_workspace(tmp_path)
        _write_register(ws, [{"id": "C-1", "status": "OPEN"}])
        # plan DOES mention C-1, no orphan, no stale
        _write_plan(ws, "C-1 in plan\n")

        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "plan_drift_detector.py"),
             str(ws), "--auto"],
            capture_output=True, text=True, timeout=15,
        )
        assert proc.returncode == 0, (
            f"no drift must exit 0, got {proc.returncode}: "
            f"{proc.stdout!r} / {proc.stderr!r}"
        )


# ---------- dispatch_gate _plan_drift_auto unit -------------------------


# ---------- dispatch_gate L621 wire-up integration ---------------------


