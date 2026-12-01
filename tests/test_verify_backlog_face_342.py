# -*- coding: utf-8 -*-
"""Issue #342 Part C — verify_backlog tick-report face.

ONE report field (max PARTIAL age in ticks + backlog count), the same
fail-open pattern as the h_bits / rank faces: any failure lands in the
stderr WARN channel and never fails the caller. No distillation
(owner restraint).

The face shares the #342 age reader (convergence_check.partial_fact_ages)
with the VERIFY_STALE event — one implementation, no drift.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

STALE_DAY = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()


def _make_ws(tmp_path: Path, name: str = "ws") -> Path:
    """Minimal workspace (local convention)."""
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    (ws / "claim-register.yaml").write_text("claims: []\n", encoding="utf-8")
    return ws


def _emit_settlement_event(ws: Path) -> None:
    """H1a: the verify-backlog face rides the tick report only when the
    pass consumed a ledger event — one settlement row wakes it."""
    import kunglao_log
    kunglao_log.emit(ws, "test", "claim_settled", detail="h1-face-gate")



def _seed_partial(ws: Path, fact_id: str, created: str) -> None:
    fdir = ws / "facts"
    fdir.mkdir(exist_ok=True)
    (fdir / "_INDEX.md").write_text(
        f"# _INDEX\n{fact_id} | PARTIAL | C-001 | x\n", encoding="utf-8")
    (fdir / f"{fact_id}.md").write_text(
        f"---\nid: {fact_id}\ntype: fact\nstatus: INFERRED\n"
        f"created: {created}\nclaim_id: C-001\n---\n\nbody.\n",
        encoding="utf-8")





def test_face_module_standalone(tmp_path):
    """The face module reads one workspace without the tick (statusline /
    resume consumers) and never raises on a missing workspace."""
    import verify_backlog_face
    face = verify_backlog_face.face(tmp_path / "does-not-exist")
    assert face["verify_backlog"]["count"] == 0
    ws = _make_ws(tmp_path)
    _seed_partial(ws, "F001", STALE_DAY)
    face = verify_backlog_face.face(ws)
    assert face["verify_backlog"]["count"] == 1
    assert face["verify_backlog"]["max_age_ticks"] > 12
