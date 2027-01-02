# -*- coding: utf-8 -*-
"""Open-hypothesis-at-close gate (#662): an unadjudicated hypothesis at
delivery blocks convergence; adjudicated hypotheses (refuted / superseded /
confirmed) drain clean.

The read-only convergence predicate (convergence_check.decision_face)
reports the firing gate under ``gates`` and the hypothesis face under
``open_hypotheses`` / ``open_hypothesis_count``.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _ws(base: Path, name: str) -> Path:
    ws = base / name
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    spec = ws / "task_spec.yaml"
    if not spec.exists():
        spec.write_text(
            "goal_verbatim: contradiction-gate fixture goal\n"
            "success_criterion: family named with reproduction evidence\n"
            "verification_method: static\n", encoding="utf-8")
    return ws


def _hypo(ws: Path, hid: str, status: str, claim_id: str = "C-1",
          body: str = "pq:q1", candidates: str = "[]",
          extra_fm: str = "") -> Path:
    """Write a hypotheses/<hid>.md file."""
    hyp_dir = ws / "hypotheses"
    hyp_dir.mkdir(parents=True, exist_ok=True)
    p = hyp_dir / f"{hid}.md"
    p.write_text(
        f"---\nid: {hid}\nclaim_id: {claim_id}\n"
        f"competitor_group: pq-q1\ncandidates: {candidates}\n"
        f"status: {status}\nschema_rev: 1\n{extra_fm}"
        f"---\n\n{body}\n",
        encoding="utf-8")
    return p


def test_open_hypothesis_blocks_close(tmp_path):
    """An open hypothesis at close blocks convergence and names the gate."""
    from convergence_check import converged, decision_face
    ws = _ws(tmp_path, "open")
    _hypo(ws, "H-001", "open", body="pq:q1\n\nSeeded scaffold only.\n")
    d = decision_face(ws)
    assert d["decision"] == "DISPATCH", d["decision"]
    assert "OPEN_HYPOTHESIS_AT_CLOSE" in d["gates"], d["gates"]
    assert "H-001" in d["action"], d["action"]
    assert d["open_hypothesis_count"] >= 1
    assert any(h["id"] == "H-001" for h in d["open_hypotheses"])
    assert converged(ws) is False


def test_refuted_hypothesis_drain_clean(tmp_path):
    """A refuted hypothesis does not block close."""
    from convergence_check import decision_face
    ws = _ws(tmp_path, "refuted")
    _hypo(ws, "H-001", "refuted", extra_fm="refuting_fact_id: F001\n")
    d = decision_face(ws)
    assert d["decision"] == "CONVERGED", (d["decision"], d["action"])
    assert d["open_hypothesis_count"] == 0
    assert d["gates"] == []


def test_superseded_hypothesis_drain_clean(tmp_path):
    """A superseded hypothesis does not block close."""
    from convergence_check import decision_face
    ws = _ws(tmp_path, "superseded")
    _hypo(ws, "H-001", "superseded", extra_fm="superseded_by: H-002\n")
    d = decision_face(ws)
    assert d["decision"] == "CONVERGED", (d["decision"], d["action"])
    assert d["open_hypothesis_count"] == 0
