# -*- coding: utf-8 -*-
"""tests/test_vm_detonation_choice_1200.py — vm_detonation collision → user choice.

The web-lane captured-VM route needs a gated execution tool while
`task_spec.constraints.vm_detonation` is `forbidden`. The owner ruling:
the collision surfaces to the USER as a `kind="choice"` pending decision;
the task constraint changes only through the `--resolve` re-entry, never
by a silent self-edit (the old "set the yaml first" remediation is the
dead end this replaces).

Pinned here:
  - forbidden + needed tool → PendingDecisionList (allow-for-task /
    keep-forbidden / static-reconstruction), exit 8, zero task_spec writes;
  - resolve allow-for-task → admitted by the tool gate + task_spec updated
    + auditable ledger row;
  - resolve keep-forbidden / static-reconstruction → stays refused,
    task_spec byte-identical, auditable ledger row;
  - invalid answer / unknown decision id → refusal, zero writes;
  - the tool-gate refusal and its REJECT guidance route to the choice.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

import vm_detonation_choice as choice  # noqa: E402  (RED: module absent)
from worker_budget_gates import check_tools_allowed  # noqa: E402
import worker_budget_sinks as sinks  # noqa: E402

DECISION_ID = "vm_detonation"
OPTIONS = ("allow-for-task", "keep-forbidden", "static-reconstruction")


def _workspace(tmp_path: Path, constraint: str | None = "forbidden") -> Path:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    spec = {
        "lane": "web",
        "goal_verbatim": "produce the session cookie",
        "success_criterion": "the carrying request flips to 200",
        "verification_method": "reproduction",
        "primary_questions": [
            {"id": "q1", "q": "which inputs drive the cookie?",
             "need": "yes_no_with_evidence"},
        ],
    }
    if constraint is not None:
        spec["constraints"] = {"vm_detonation": constraint}
    (ws / "task_spec.yaml").write_text(
        yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return ws


def _spec_bytes(ws: Path) -> bytes:
    return (ws / "task_spec.yaml").read_bytes()


def _answers(tmp_path: Path, answer: str, decision_id: str = DECISION_ID) -> Path:
    p = tmp_path / "answers.json"
    p.write_text(json.dumps({decision_id: answer}), encoding="utf-8")
    return p


def _run(main, argv):
    try:
        return main(argv)
    except SystemExit as exc:  # argparse faces
        return int(exc.code or 0)


# ------------------------------------------------------------- pending

def test_forbidden_constraint_emits_choice_and_writes_nothing(
        tmp_path: Path, capsys) -> None:
    ws = _workspace(tmp_path)
    before = _spec_bytes(ws)
    rc = _run(choice.main, [str(ws), "--tool", "vmr-shell"])
    out = capsys.readouterr().out
    assert rc == 8, "the pending exit code is the shared #455 channel"
    doc = json.loads(out)
    assert doc["schema_version"] == "1"
    assert doc["flow"] == DECISION_ID
    assert doc["resume"]["argv"][-2:] == ["--resolve", "<answers.json>"]
    (decision,) = doc["decisions"]
    assert decision["decision_id"] == DECISION_ID
    assert decision["kind"] == "choice"
    assert tuple(decision["options"]) == OPTIONS
    assert decision["default"] is None
    assert "vmr-shell" in json.dumps(decision["context"])
    # no silent self-edit on the pending path
    assert _spec_bytes(ws) == before
    # persisted + auditable
    state = json.loads((ws / "runs" / "vm-detonation-choice.json")
                       .read_text(encoding="utf-8"))
    assert state["status"] == "pending"
    assert state["constraint"] == "forbidden"
    assert state["tools"] == ["vmr-shell"]
    ledger = [json.loads(line) for line in
              (ws / "runs" / "vm-detonation-choice-ledger.jsonl")
              .read_text(encoding="utf-8").splitlines()]
    assert ledger[-1]["event"] == "pending"
    assert ledger[-1]["answer"] is None
    assert ledger[-1]["constraint"] == "forbidden"
    assert ledger[-1]["tools"] == ["vmr-shell"]


def test_allowed_constraint_emits_no_pending(tmp_path: Path, capsys) -> None:
    ws = _workspace(tmp_path, constraint="allowed")
    rc = _run(choice.main, [str(ws)])
    assert rc == 0
    assert not (ws / "runs" / "vm-detonation-choice.json").exists()
    assert "PENDING" not in capsys.readouterr().out


def test_missing_task_spec_refuses(tmp_path: Path, capsys) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    rc = _run(choice.main, [str(ws)])
    assert rc == 3
    assert "task_spec" in capsys.readouterr().err


# ------------------------------------------------------------- resolve

def test_resolve_allow_for_task_updates_constraint_and_admits(
        tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    before = _spec_bytes(ws)
    # the collision the hook rejects first
    ok, msg = check_tools_allowed(["vmr-shell"], ws / "task_spec.yaml")
    assert ok is False and "forbids" in msg
    # the real flow: pending first (it names the gated tool), then resolve
    assert _run(choice.main, [str(ws), "--tool", "vmr-shell"]) == 8
    assert _spec_bytes(ws) == before
    rc = _run(choice.main, [str(ws), "--resolve",
                            str(_answers(tmp_path, "allow-for-task"))])
    assert rc == 0
    spec = yaml.safe_load((ws / "task_spec.yaml").read_text(encoding="utf-8"))
    assert spec["constraints"]["vm_detonation"] == "allowed"
    assert _spec_bytes(ws) != before, "the resolve path DID authorize the edit"
    ok, _ = check_tools_allowed(["vmr-shell"], ws / "task_spec.yaml")
    assert ok is True, "allow-for-task must admit the previously refused tool"
    state = json.loads((ws / "runs" / "vm-detonation-choice.json")
                       .read_text(encoding="utf-8"))
    assert state["status"] == "resolved"
    assert state["answer"] == "allow-for-task"
    assert state["task_spec_mutated"] is True
    assert state["constraint"] == "allowed"
    assert state["tools"] == ["vmr-shell"]
    assert state["asked_at"], "the pending timestamp survives resolution"
    ledger = [json.loads(line) for line in
              (ws / "runs" / "vm-detonation-choice-ledger.jsonl")
              .read_text(encoding="utf-8").splitlines()]
    assert ledger[-1]["event"] == "resolved"
    assert ledger[-1]["answer"] == "allow-for-task"
    assert ledger[-1]["task_spec_mutated"] is True
    assert ledger[-1]["constraint"] == "allowed"
    assert ledger[-1]["tools"] == ["vmr-shell"], (
        "the resolved ledger row must retain the tool that raised the choice")


@pytest.mark.parametrize("answer", ["keep-forbidden", "static-reconstruction"])
def test_resolve_without_authorization_keeps_task_spec_byte_identical(
        tmp_path: Path, answer: str) -> None:
    ws = _workspace(tmp_path)
    before = _spec_bytes(ws)
    assert _run(choice.main, [str(ws), "--tool", "rev-frida"]) == 8
    rc = _run(choice.main, [str(ws), "--resolve",
                            str(_answers(tmp_path, answer))])
    assert rc == 0
    assert _spec_bytes(ws) == before, (
        f"resolve {answer!r} must not touch the task_spec")
    ok, _ = check_tools_allowed(["vmr-shell"], ws / "task_spec.yaml")
    assert ok is False, "the tool must stay refused without the allow choice"
    state = json.loads((ws / "runs" / "vm-detonation-choice.json")
                       .read_text(encoding="utf-8"))
    assert state["answer"] == answer
    assert state["task_spec_mutated"] is False
    assert state["constraint"] == "forbidden"
    assert state["tools"] == ["rev-frida"]
    ledger = [json.loads(line) for line in
              (ws / "runs" / "vm-detonation-choice-ledger.jsonl")
              .read_text(encoding="utf-8").splitlines()]
    assert ledger[-1]["answer"] == answer
    assert ledger[-1]["task_spec_mutated"] is False
    assert ledger[-1]["constraint"] == "forbidden"
    assert ledger[-1]["tools"] == ["rev-frida"]


def test_resolve_rejects_unknown_option(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    before = _spec_bytes(ws)
    rc = _run(choice.main, [str(ws), "--resolve",
                            str(_answers(tmp_path, "maybe"))])
    assert rc == 2
    assert _spec_bytes(ws) == before
    assert not (ws / "runs" / "vm-detonation-choice-ledger.jsonl").exists()


def test_resolve_rejects_unknown_decision_id(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    before = _spec_bytes(ws)
    rc = _run(choice.main, [str(ws), "--resolve",
                            str(_answers(tmp_path, "allow-for-task",
                                         decision_id="something-else"))])
    assert rc == 2
    assert _spec_bytes(ws) == before


@pytest.mark.parametrize("constraint", ["allowed", None])
def test_resolve_refuses_when_constraint_is_not_forbidden(
        tmp_path: Path, constraint: str | None) -> None:
    """Fail-closed: a resolve is only meaningful against the live forbidden
    collision; anything else refuses with zero writes."""
    ws = _workspace(tmp_path, constraint=constraint)
    before = _spec_bytes(ws)
    rc = _run(choice.main, [str(ws), "--resolve",
                            str(_answers(tmp_path, "allow-for-task"))])
    assert rc == 2
    assert _spec_bytes(ws) == before
    assert not (ws / "runs" / "vm-detonation-choice.json").exists()
    assert not (ws / "runs" / "vm-detonation-choice-ledger.jsonl").exists()


# --------------------------------------------------- routing / no self-edit

def test_tool_gate_refusal_routes_to_the_choice(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    ok, msg = check_tools_allowed(["vmr-shell"], ws / "task_spec.yaml")
    assert ok is False
    assert "vm_detonation_choice.py" in msg
    assert "--resolve" in msg
    assert "never edit task_spec" in msg.lower()


def test_reject_guidance_routes_to_the_choice_not_a_yaml_edit() -> None:
    ctx = sinks.REJECT_FIXES["tools"]["additionalContext"]
    assert ("uv run --project <skill> "
            "<skill>/scripts/vm_detonation_choice.py") in ctx
    assert "uv run python <skill>/scripts/vm_detonation_choice.py" not in ctx
    assert "--resolve" in ctx
    assert "native question" in ctx.lower()
    assert "never edit task_spec" in ctx.lower()
    assert "set task_spec.constraints.vm_detonation: allowed first" not in ctx


def test_decision_schema_owns_the_pending_exit_code() -> None:
    import decision_pending
    assert decision_pending.PENDING_EXIT_CODE == 8
