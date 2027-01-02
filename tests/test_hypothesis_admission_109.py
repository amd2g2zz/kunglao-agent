# -*- coding: utf-8 -*-
"""tests/test_hypothesis_admission_109.py — #109 hypothesis admission gate.

#412's seeding contract has an unguarded back half: "the orchestrator fills
candidates BEFORE dispatching the first C-NN for this question" — nothing
enforced it (audit: zero guards). #109 closes it on the un-bypassable face
(hooks/dispatch_gate.py, same enforcement layer as must-stop/top1):

  A dispatch whose target claim `answers_question: qX` (qX a task_spec
  primary_question) is the FIRST dispatch into that PQ neighborhood only
  while the workspace has no dispatch-history row for any claim answering
  qX. That first dispatch REJECTs (exit 2, `<gate-verdict>` repair path)
  unless the hypothesis layer holds >= 2 non-adjudicated candidates for qX.

Framework-rigidity layer (protocol completeness, per the owner's two-layer
ruling): the REJECT reason is "protocol not fulfilled" — no declared
competing explanations — never "method looks bad". Subsequent dispatches on
the same PQ are unrestricted (the first hypothesis round supplies the
prior). Fail-open (#103 tiering): a hypothesis-store read failure WARNs +
traces and does not block.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

from _factories import write_hook_state

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------- fixtures ----------

def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")


def _write_hyp(ws: Path, hyp_id: str, *, candidates: list[str],
               status: str = "open", claim_id: str = "C-PENDING",
               group: str = "pq-q1", body_marker: str = "pq:q1") -> Path:
    """One hypotheses/<id>.md file in the #528 frontmatter shape."""
    p = ws / "hypotheses" / f"{hyp_id}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "---\n"
        f"id: {hyp_id}\n"
        f"claim_id: {claim_id}\n"
        f"competitor_group: {group}\n"
        "candidates: [" + ", ".join(candidates) + "]\n"
        f"status: {status}\n"
        "schema_rev: 1\n"
        "---\n"
        + (f"\n{body_marker}\n\nSeeded scaffold — orchestrator fills "
           "candidates BEFORE the first dispatch (#412).\n"),
        encoding="utf-8")
    return p


def _write_supply_stub(ws: Path) -> Path:
    """Satisfy the claim-birth supply floor (the dispatch-gate face UNDER
    this file's PQ face). Tests here pin the PQ-neighborhood contract,
    not supply — the stub is claim-linked WITHOUT a pq marker beyond the
    claim_id map (its one candidate counts toward the PQ face exactly
    like any claim-linked open hypothesis)."""
    return _write_hyp(ws, "H-STUB", candidates=["stated mechanism"],
                      claim_id="C-1", group="stub-C-1",
                      body_marker=None)


def _mk_ws(root: Path, *, pq_ids: tuple[str, ...] = ("q1",)) -> Path:
    """Activated single-claim workspace: C-1 answers q1, q1 is a primary
    question, hypotheses/ NOT yet written (caller adds what it needs)."""
    ws = root / "malware-analysis-workspace"
    ws.mkdir(parents=True)
    _write_yaml(ws / "claim-register.yaml", {"claims": [
        {"id": "C-1", "status": "OPEN", "statement": "recover the header mac",
         "answers_question": "q1"}]})
    _write_yaml(ws / "claim_deps.yaml",
                {"depends_on": {}, "competitor_groups": {}})
    _write_yaml(ws / "task_spec.yaml",
                {"primary_questions": list(pq_ids)})
    write_hook_state(ws, active_hooks=["dispatch_gate"])
    (ws / "runs").mkdir()
    return ws


def _run_gate(root: Path, ws: Path, prompt: str,
              agent: str = "kunglao-worker") -> subprocess.CompletedProcess:
    payload = json.dumps({
        "cwd": str(root),
        "tool_input": {"prompt": prompt, "subagent_type": agent},
    })
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "hooks" / "dispatch_gate.py")],
        input=payload, capture_output=True, text=True, timeout=90,
        cwd=str(REPO_ROOT), errors="replace",
        env={"PYTHONIOENCODING": "utf-8", **os.environ},
    )


def _event_rows(ws: Path) -> list[dict]:
    """All rows from the unified event log (runs/logs/kunglao-*.jsonl)."""
    out: list[dict] = []
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return out
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _intent_rows(ws: Path) -> list[dict]:
    p = ws / "runs" / "roi-intents.jsonl"
    if not p.exists():
        return []
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


_PROMPT = '{"kunglao_dispatch": {"version": 1, "claim": "C-1", "tier": 1, "tools": ["Read", "Write"]}}\nprobe the header mac path'


# ---------- AC 1: first dispatch into an empty PQ neighborhood REJECTs ----

def _v1_envelope(claim: str, tools: list[str]) -> str:
    """v1 dispatch envelope (the post-retirement standard form)."""
    import json
    return json.dumps({"kunglao_dispatch": {
        "version": 1, "claim": claim, "tier": 1,
        "tools": tools, "agent": "kunglao-worker"}})


# ---------- AC 2: filing the candidates admits the same dispatch ---------

# ---------- AC 3: second dispatch on the same PQ is unrestricted ---------

# ---------- guards: what must NOT trigger the gate ------------------------

# ---------- fail-open: store outage warns + traces, never blocks ---------

# ---------- the store read helper (#109 surface on hypothesis_store) ------

class TestOpenCandidatesForQuestion:
    def _hyps(self, *specs: dict) -> list:
        from hypothesis_store import Hypothesis
        return [Hypothesis(id=s["id"], claim_id=s.get("claim_id", "C-PENDING"),
                           competitor_group=s.get("group", "pq-q1"),
                           candidates=s.get("candidates", []),
                           status=s.get("status", "open"),
                           body=s.get("body", ""))
                for s in specs]

    def test_binds_by_marker_group_and_claim_map(self) -> None:
        from hypothesis_store import open_candidates_for_question
        hyps = self._hyps(
            {"id": "H-1", "candidates": ["a"], "body": "pq:q1\nscaffold"},
            {"id": "H-2", "candidates": ["b"], "group": "pq-q1"},
            {"id": "H-3", "candidates": ["c"], "group": "pq:q1"},
            {"id": "H-4", "candidates": ["d"], "claim_id": "C-1",
             "group": "other"},
        )
        got = open_candidates_for_question(hyps, "q1", {"C-1": "q1"})
        assert sorted(got) == ["a", "b", "c", "d"], f"got {got}"

    def test_open_only_and_other_questions_excluded(self) -> None:
        from hypothesis_store import open_candidates_for_question
        hyps = self._hyps(
            {"id": "H-1", "candidates": ["live"], "body": "pq:q1"},
            {"id": "H-2", "candidates": ["dead"], "status": "refuted",
             "body": "pq:q1"},
            {"id": "H-3", "candidates": ["other-q"], "body": "pq:q2",
             "group": "pq-q2"},
        )
        got = open_candidates_for_question(hyps, "q1", {})
        assert got == ["live"], f"got {got}"

    def test_no_map_and_no_marker_binds_nothing(self) -> None:
        from hypothesis_store import open_candidates_for_question
        hyps = self._hyps({"id": "H-1", "candidates": ["x"],
                           "claim_id": "C-1", "group": "g"})
        assert open_candidates_for_question(hyps, "q1", None) == []

