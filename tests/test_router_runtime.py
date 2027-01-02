# -*- coding: utf-8 -*-
"""Router runtime tests (issue #370) — the REAL runtime path, not --help.

CI previously gated the router on `kunglao.py <sub> --help` exit 0 only
(tests/test_release_receipt.py:106-110), which stayed green while 3 of 5
subcommands were broken at runtime:

  - cmd_tick ignored args.workspace and called hbt.main(), which read
    sys.argv[1] == the literal string "tick" as the workspace path;
  - cmd_health called a legacy main() that re-parsed the ROUTER's argv
    via nested argparse -> SystemExit 2. (cmd_decide retired with the
    convergence state machine, #1304.)

These tests drive every subcommand via subprocess with an explicit scratch
workspace — the path SKILL.md:91 advertises ("mechanical CLI passthrough").
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTER = ROOT / "scripts" / "kunglao.py"


def _run_router(*args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    # UTF-8 convention (#317/#320): child output is UTF-8, not locale.
    return subprocess.run(
        [sys.executable, str(ROUTER), *args],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )


def _make_ws(tmp_path: Path, claims: list[dict] | None = None) -> Path:
    """Minimal workspace (same shape as tests/test_decide_schema_routing._make_ws)."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "runs").mkdir()
    # 0.1.6 version gate: the decide face refuses a workspace whose stamp
    # != the executing skill version — synthetic workspaces carry the
    # current stamp on the primary carrier.
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    import template_version
    (ws / "CLAUDE.md").write_text(
        template_version.stamp_line(template_version.read_skill_version())
        + "\n", encoding="utf-8")
    reg = [{"id": "C-1", "status": "OPEN"}] if claims is None else claims
    # #240: the convergence CLI now hard-errors without the task_spec marker
    (ws / "task_spec.yaml").write_text("primary_questions: []\n", encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        "claims:\n" + "".join(
            f"- id: {c['id']}\n  status: {c.get('status', 'OPEN')}\n"
            f"  boundary_type: {c.get('boundary_type', 'positive_observation')}\n"
            f"  evidence_tier_attempted: {c.get('evidence_tier_attempted', 0)}\n"
            f"  promotion_attempts: {c.get('promotion_attempts', 0)}\n"
            f"  depends_on: {c.get('depends_on', '[]')}\n"
            for c in reg
        ), encoding="utf-8")
    return ws



class TestRouterHealth:
    def test_health_exits_cleanly_with_health_output(self, tmp_path):
        """kunglao.py health <ws> must run the health assessment.

        RED before fix: cmd_health called ch.main(), whose nested argparse
        re-parsed the ROUTER's argv ("health <ws>") -> SystemExit 2.
        """
        ws = _make_ws(tmp_path)
        # One prior snapshot row -> HEALTHY warming-up (the read-only
        # convergence predicate no longer writes the ledger; seed the row).
        (ws / ".convergence_ledger.jsonl").write_text(
            json.dumps({"ts": "2026-09-07T00:00:00Z", "decision": "DISPATCH",
                        "open_count": 1, "open_ids": ["C-1"],
                        "partial_count": 0, "active_workers": 0,
                        "blockers": [], "facts_total": 0}) + "\n",
            encoding="utf-8")
        r = _run_router("health", str(ws))
        assert r.returncode != 2, (
            f"SystemExit 2 (nested argparse): stderr={r.stderr[:300]}"
        )
        assert "usage:" not in r.stderr, f"argparse usage printed: {r.stderr[:300]}"
        assert "=== CONVERGENCE HEALTH:" in r.stdout, f"stdout={r.stdout[:300]}"
        # 1 ledger snapshot -> warming up -> HEALTHY (exit 0)
        assert r.returncode == 0

    def test_health_no_ledger_exits_no_data(self, tmp_path):
        """Health on a workspace with no ledger exits EXIT_NO_DATA (3) with the
        FAIL line on stderr — the legacy CLI contract, not argparse's 2."""
        ws = _make_ws(tmp_path)
        r = _run_router("health", str(ws))
        assert r.returncode == 3, f"rc={r.returncode}: {r.stderr[:200]}"
        assert ".convergence_ledger.jsonl" in r.stderr
