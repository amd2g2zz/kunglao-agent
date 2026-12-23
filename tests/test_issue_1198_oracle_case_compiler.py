# -*- coding: utf-8 -*-
"""Acceptance tests for the intake-to-oracle-case compiler.

The compiler must turn a real-shaped task_spec (a list of question
dicts with ``id`` + ``question``/``q``) into armed case documents that
the admission lints accept, the cadence can execute against a
registered fixture client, and the reward verdict face can read.

The refusal face is pinned too: a spec whose questions cannot yield a
lawful case is refused loudly and writes no case document.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

REAL_TASK_SPEC = """\
lane: algorithm
goal_verbatim: recover the mutated key transform
success_criterion: checker accepts every generated key
verification_method: reproduction
primary_questions:
- id: pq1
  question: Which mutated key transform does checker.py accept?
- id: pq2
  question: Which generator vector satisfies every challenge?
"""

CANONICAL_Q_SPEC = """\
lane: malware
goal_verbatim: identify the sample family
success_criterion: family named with byte evidence
verification_method: static
primary_questions:
- id: q1
  q: Which family does the sample belong to?
"""

GOAL_OP = """\
schema: goal-operationalization/1
acceptance:
- checker.py accepts every key the generator emits
"""

GREEN_CLIENT = """\
def compute(params):
    return {"verdict": "PASS"}
"""

RED_CLIENT = """\
def compute(params):
    return {"verdict": "FAIL"}
"""


def _annotated_ws(tmp_path: Path, spec: str = REAL_TASK_SPEC) -> Path:
    ws = tmp_path / "ws"
    (ws / "evidence").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(spec, encoding="utf-8")
    (ws / "goal-operationalization.yaml").write_text(GOAL_OP,
                                                     encoding="utf-8")
    return ws


def _install_client(ws: Path, source: str) -> None:
    (ws / "oracle").mkdir(parents=True, exist_ok=True)
    (ws / "oracle" / "client.py").write_text(source, encoding="utf-8")


def _write_case_docs(ws: Path, docs: list[dict]) -> Path:
    cases_dir = ws / "oracle" / "cases"
    cases_dir.mkdir(parents=True, exist_ok=True)
    for doc in docs:
        (cases_dir / f"{doc['id']}.yaml").write_text(
            yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
    return cases_dir


def _statuses(ws: Path) -> list[str]:
    doc = json.loads((ws / "runs" / "oracle-status.json")
                     .read_text(encoding="utf-8"))
    return [str((row or {}).get("status") or "")
            for row in (doc.get("cases") or {}).values()]


# ---------------------------------------------------------------------
# (a) compiled docs satisfy the admission lints that refuse today
# ---------------------------------------------------------------------

def test_compile_from_question_dicts_yields_admissible_cases(tmp_path):
    from arm_oracle_cases import compile_cases
    import oracle_case_admission as oca

    ws = _annotated_ws(tmp_path)
    docs = compile_cases(ws)

    assert [d["id"] for d in docs] == ["case-pq-01", "case-pq-02"]
    assert docs[0]["target_pq"] == (
        "Which mutated key transform does checker.py accept?")
    assert docs[1]["target_pq"] == (
        "Which generator vector satisfies every challenge?")
    assert docs[0]["hypothesis_ref"] != docs[1]["hypothesis_ref"]
    for doc in docs:
        assert doc["update_map"]["green_up"] == [doc["hypothesis_ref"]]
        assert doc["update_map"]["red_up"]
        assert doc["verification"]["criterion"] == "canary-agreement"
        assert doc["verification"]["threshold"] == {"all": True}
        assert doc["mutations"] == [{"field": "verdict", "kind": "omit"}]

    report = oca.admit_set(_write_case_docs(ws, docs))
    assert report["refused"] == []
    assert {row["id"] for row in report["admitted"]} == {
        "case-pq-01", "case-pq-02"}


def test_compile_accepts_the_canonical_q_field(tmp_path):
    from arm_oracle_cases import compile_cases
    import oracle_case_admission as oca

    ws = _annotated_ws(tmp_path, spec=CANONICAL_Q_SPEC)
    docs = compile_cases(ws)

    assert len(docs) == 1
    assert docs[0]["target_pq"] == "Which family does the sample belong to?"
    report = oca.admit_set(_write_case_docs(ws, docs))
    assert report["refused"] == []


def test_compile_keeps_legacy_string_questions(tmp_path):
    from arm_oracle_cases import compile_cases
    import oracle_case_admission as oca

    spec = ("primary_questions:\n"
            "  - 'PQ1 what is the entry url?'\n"
            "success_criterion: Flag recovered and accepted\n"
            "verification_method: replay\n")
    ws = _annotated_ws(tmp_path, spec=spec)
    docs = compile_cases(ws)

    assert [d["target_pq"] for d in docs] == [
        "PQ1 what is the entry url?"]
    report = oca.admit_set(_write_case_docs(ws, docs))
    assert report["refused"] == []


# ---------------------------------------------------------------------
# (b) + (c) cadence writes red/green; reward reads the verdict
# ---------------------------------------------------------------------

def test_cadence_and_reward_verdict_on_compiled_cases(tmp_path):
    from arm_oracle_cases import arm
    import oracle_cadence
    import oracle_runner
    from rlvr import reward

    ws = _annotated_ws(tmp_path)
    rc, msg = arm(ws)
    assert rc == 0, msg

    # the compiled set is loadable by the runner's own admission lints
    cases = oracle_runner.load_cases(ws / "oracle" / "cases")
    assert [c["id"] for c in cases] == ["case-pq-01", "case-pq-02"]

    _install_client(ws, GREEN_CLIENT)
    summary = oracle_cadence.run_cadence(ws)
    assert summary["fired"] is True
    assert summary["ran"] is True
    assert summary["reason"] == "ok"
    assert _statuses(ws) == ["pass", "pass"]
    assert reward._oracle_verdict(ws) == "pass"

    _install_client(ws, RED_CLIENT)
    summary = oracle_cadence.run_cadence(ws)
    assert summary["fired"] is True
    assert summary["ran"] is True
    assert summary["reason"] == "ok"
    assert _statuses(ws) == ["fail", "fail"]
    assert reward._oracle_verdict(ws) == "fail"


# ---------------------------------------------------------------------
# (d) fresh init: armed cases accepted, one cadence pass populates status
# ---------------------------------------------------------------------

def test_fresh_init_arms_accepted_cases_and_cadence_populates_status(
        tmp_path):
    import oracle_cadence
    import oracle_case_admission
    import oracle_runner
    import settle_round_credit
    from rlvr import reward

    ws = tmp_path / "ws"
    (ws / "evidence").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(REAL_TASK_SPEC, encoding="utf-8")
    (ws / "goal-operationalization.yaml").write_text(GOAL_OP,
                                                     encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k != "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "kunglao-init.py"), str(ws),
         "--type", "linux", "--lane", "algorithm", "--skip-toolchain",
         "--host-exec-protection", "enabled", "--assume-yes",
         "--no-hooks", "--no-mcp",
         "--profile-root", str(tmp_path / "profile")],
        capture_output=True, text=True, timeout=180, env=env,
        cwd=str(ROOT), errors="replace")
    assert proc.returncode == 0, (
        f"init failed rc={proc.returncode}\n{proc.stdout[-2000:]}\n"
        f"{proc.stderr[-2000:]}")

    cases_dir = ws / "oracle" / "cases"
    assert sorted(p.stem for p in cases_dir.glob("*.yaml")) == [
        "case-pq-01", "case-pq-02"]
    assert settle_round_credit.armed_case_ids(ws) == {
        "case-pq-01", "case-pq-02"}
    admission = oracle_case_admission.admit_set(cases_dir)
    assert admission["refused"] == []
    assert {row["id"] for row in admission["admitted"]} == {
        "case-pq-01", "case-pq-02"}
    assert len(oracle_runner.load_cases(cases_dir)) == 2

    _install_client(ws, GREEN_CLIENT)
    summary = oracle_cadence.run_cadence(ws)
    assert summary["reason"] == "ok"
    assert _statuses(ws) == ["pass", "pass"]
    assert reward._oracle_verdict(ws) == "pass"


# ---------------------------------------------------------------------
# retention: an uncompilable spec is refused loudly, nothing is written
# ---------------------------------------------------------------------

def test_question_without_text_is_refused_loudly(tmp_path):
    from arm_oracle_cases import arm, compile_cases

    spec = ("primary_questions:\n"
            "- id: q1\n"
            "  need: yes_no_with_evidence\n"
            "success_criterion: family named\n"
            "verification_method: static\n")
    ws = _annotated_ws(tmp_path, spec=spec)

    with pytest.raises(ValueError):
        compile_cases(ws)
    rc, msg = arm(ws)
    assert rc == 1
    assert "question" in msg.lower()
    assert not (ws / "oracle" / "cases").exists()


def test_vague_decision_text_is_refused_loudly(tmp_path):
    from arm_oracle_cases import arm

    spec = ("primary_questions:\n"
            "- id: q1\n"
            "  question: TBD\n"
            "success_criterion: family named\n"
            "verification_method: static\n")
    ws = _annotated_ws(tmp_path, spec=spec)

    rc, msg = arm(ws)
    assert rc == 1
    assert "feeds_decision" in msg
    assert not (ws / "oracle" / "cases").exists()
