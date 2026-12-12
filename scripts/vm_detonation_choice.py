#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vm_detonation_choice.py — the vm_detonation collision's USER-CHOICE face.

A web-lane task that forbids `task_spec.constraints.vm_detonation` while
the captured-VM route needs a gated execution tool is a constraint
collision the agent cannot resolve by itself. The owner ruling: surface it
to the user as a `kind="choice"` decision (allow-for-task /
keep-forbidden / static-reconstruction), collect the answer through the
agent's native question capability, and re-enter here with `--resolve
<answers.json>`. The constraint changes ONLY through that resolve path —
never by a silent self-edit of task_spec.

This module owns the decision shape + the audited persistence, riding the
shared pending-decision machinery (scripts/decision_pending.py — the ONE
pending protocol, never a second one):

  <ws>/runs/vm-detonation-choice.json          current state (pending /
                                               resolved, answer, mutation)
  <ws>/runs/vm-detonation-choice-ledger.jsonl  append-only audit rows
                                               (pending + resolved events)

Contract:
  - no args on a workspace whose constraint is `forbidden` -> print the
    PendingDecisionList JSON on stdout (machine channel), one guidance
    line on stderr, exit 8 (PENDING_EXIT_CODE); ZERO task_spec writes.
  - no args on a workspace whose constraint is not forbidden -> exit 0,
    no pending emitted.
  - --resolve <answers.json> -> apply the answer, persist the resolved
    state + ledger row, exit 0. `allow-for-task` is the only answer that
    rewrites `constraints.vm_detonation` (to `allowed`); the other two
    answers leave task_spec byte-identical.
  - an invalid answer, an unknown decision id, or a workspace with no
    forbidden constraint to resolve -> exit 2 (fail-closed, zero writes).
  - a missing/unreadable task_spec -> exit 3.

The task_spec mutation goes through scripts/ws_yaml.py's sanctioned
setter (single-writer discipline; the write round-trips and is refused
loudly if it does not).

Exit codes: 0 resolved/no-pending, 2 refusal, 3 unreadable task_spec,
8 pending (the shared decision_pending.PENDING_EXIT_CODE).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

import decision_pending

DECISION_ID = "vm_detonation"
SCHEMA = "vm-detonation-choice/1"
OPTIONS: tuple[str, ...] = (
    "allow-for-task",
    "keep-forbidden",
    "static-reconstruction",
)
TASK_SPEC = "task_spec.yaml"
STATE_REL = "runs/vm-detonation-choice.json"
LEDGER_REL = "runs/vm-detonation-choice-ledger.jsonl"

GUIDANCE = (
    decision_pending.GUIDANCE_TEMPLATE
    + " Re-entry: vm_detonation_choice.py <workspace> --resolve "
      "<answers.json>. The task_spec constraint changes only through that "
      "resolve path — never edit task_spec yourself."
)

_QUESTION = (
    "The task_spec forbids vm_detonation, but the web-lane captured-VM "
    "route needs a gated execution tool ({tools}). Choose: allow-for-task "
    "(authorize executing the captured client-side stage in the local "
    "sandbox for THIS task; the constraint is set to allowed only by this "
    "resolve), keep-forbidden (stay static-only), or static-reconstruction "
    "(keep the constraint and accept the slower static depth)."
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _spec_path(ws: Path) -> Path:
    return Path(ws) / TASK_SPEC


def read_spec(ws) -> dict:
    """The task_spec document, or ValueError (the caller maps to exit 3)."""
    path = _spec_path(Path(ws))
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"task_spec unreadable: {path} ({exc})") from exc
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"task_spec is not valid YAML: {path} ({exc})") \
            from exc
    if not isinstance(doc, dict):
        raise ValueError(f"task_spec is not a mapping: {path}")
    return doc


def constraint_state(spec: dict) -> str:
    """The current vm_detonation constraint value, lower-cased ('' absent)."""
    constraints = spec.get("constraints")
    if not isinstance(constraints, dict):
        return ""
    return str(constraints.get("vm_detonation") or "").strip().lower()


def pending_decision(tools: list[str]) -> decision_pending.PendingDecision:
    """The user choice as the shared pending schema."""
    return decision_pending.PendingDecision(
        decision_id=DECISION_ID,
        question=_QUESTION.format(
            tools=", ".join(tools) if tools else "the gated VM tool"),
        kind=decision_pending.KIND_CHOICE,
        options=OPTIONS,
        default=None,  # must-ask: the agent never picks for the user
        context={"constraint": "forbidden",
                 "tools": sorted(tools),
                 "task_spec": TASK_SPEC},
    )


def build_pending_doc(ws, tools: list[str]) -> dict:
    return decision_pending.build_pending_doc(
        flow=DECISION_ID,
        workspace=str(ws),
        guidance=GUIDANCE,
        decisions=[pending_decision(tools)],
        resume={"argv": ["vm_detonation_choice.py", str(ws),
                         "--resolve", "<answers.json>"]},
    )


def _write_state(ws: Path, doc: dict) -> None:
    from _common import atomic_write_text
    atomic_write_text(Path(ws) / STATE_REL,
                      json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


def _append_ledger(ws: Path, row: dict) -> None:
    path = Path(ws) / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _load_state(ws: Path) -> dict:
    """The last persisted decision state ({} on absence/corruption — the
    prior state is an audit aid, never a gate on the user's answer)."""
    try:
        doc = json.loads((Path(ws) / STATE_REL).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _ledger_row(ws: Path, event: str, tools: list[str],
                answer: str | None, mutated: bool,
                constraint: str) -> dict:
    return {"schema": SCHEMA, "event": event, "decision_id": DECISION_ID,
            "workspace": str(ws), "constraint": constraint,
            "tools": sorted(tools), "answer": answer,
            "task_spec_mutated": bool(mutated), "ts": _now()}


def _emit_pending(ws: Path, tools: list[str]) -> int:
    doc = build_pending_doc(ws, tools)
    state = {"schema": SCHEMA, "decision_id": DECISION_ID,
             "workspace": str(ws), "constraint": "forbidden",
             "tools": sorted(tools), "options": list(OPTIONS),
             "status": "pending", "answer": None,
             "task_spec_mutated": False, "asked_at": _now(),
             "resolved_at": None}
    _write_state(ws, state)
    _append_ledger(ws, _ledger_row(ws, "pending", tools, None, False,
                                   "forbidden"))
    print(decision_pending.pending_doc_json(doc))
    print("vm_detonation_choice: PENDING user decision — collect it via the "
          "agent's native question capability, then re-run with --resolve "
          "<answers.json>; the task_spec is untouched", file=sys.stderr)
    return decision_pending.PENDING_EXIT_CODE


def _apply_allow(ws: Path) -> int:
    """The ONE mutation path: constraints.vm_detonation -> allowed, through
    the sanctioned single-writer setter. Returns the setter's rc."""
    import ws_yaml
    return ws_yaml.main(["set", str(_spec_path(Path(ws))),
                         "constraints.vm_detonation", "allowed"])


def resolve(ws: Path, answers: dict[str, str]) -> int:
    """Apply one collected answer. Fail-closed with zero writes on any
    invalid shape; task_spec is untouched except by allow-for-task."""
    if DECISION_ID not in answers:
        print(f"vm_detonation_choice: answers carry no {DECISION_ID!r} "
              f"decision (got {sorted(answers)})", file=sys.stderr)
        return 2
    answer = answers[DECISION_ID]
    if answer not in OPTIONS:
        print(f"vm_detonation_choice: answer {answer!r} is not one of "
              f"{' | '.join(OPTIONS)}", file=sys.stderr)
        return 2
    try:
        state = constraint_state(read_spec(ws))
    except ValueError as exc:
        print(f"vm_detonation_choice: {exc}", file=sys.stderr)
        return 3
    if state != "forbidden":
        print(f"vm_detonation_choice: no forbidden vm_detonation constraint "
              f"to resolve (current: {state or 'absent'})", file=sys.stderr)
        return 2
    prior = _load_state(ws)
    tools = [str(t) for t in (prior.get("tools") or [])]
    mutated = False
    if answer == "allow-for-task":
        rc = _apply_allow(ws)
        if rc != 0:
            print(f"vm_detonation_choice: task_spec write refused (rc={rc})",
                  file=sys.stderr)
            return rc
        mutated = True
    constraint_after = "allowed" if mutated else "forbidden"
    resolved = {"schema": SCHEMA, "decision_id": DECISION_ID,
                "workspace": str(ws), "constraint": constraint_after,
                "tools": tools, "options": list(OPTIONS),
                "status": "resolved", "answer": answer,
                "task_spec_mutated": mutated,
                "asked_at": prior.get("asked_at"),
                "resolved_at": _now()}
    _write_state(ws, resolved)
    _append_ledger(ws, _ledger_row(ws, "resolved", tools, answer, mutated,
                                   constraint_after))
    print(json.dumps({"decision_id": DECISION_ID, "answer": answer,
                      "task_spec_mutated": mutated}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="vm_detonation constraint collision -> user choice "
                    "(kind=choice pending, --resolve re-entry)")
    parser.add_argument("workspace", help="analysis workspace root")
    parser.add_argument("--tool", action="append", default=[],
                        help="the gated tool the route needs (repeatable)")
    parser.add_argument("--resolve", metavar="PATH", default=None,
                        help="answers JSON ({'vm_detonation': '<option>'}) "
                             "collected by the agent")
    args = parser.parse_args(argv)
    ws = Path(args.workspace)
    if args.resolve:
        try:
            answers = decision_pending.load_answers(Path(args.resolve))
        except ValueError as exc:
            print(f"vm_detonation_choice: {exc}", file=sys.stderr)
            return 2
        return resolve(ws, answers)
    try:
        state = constraint_state(read_spec(ws))
    except ValueError as exc:
        print(f"vm_detonation_choice: {exc}", file=sys.stderr)
        return 3
    if state != "forbidden":
        print(json.dumps({"decision_id": DECISION_ID,
                          "constraint": state or "absent",
                          "pending": False}, ensure_ascii=False))
        return 0
    return _emit_pending(ws, args.tool)


if __name__ == "__main__":
    from _boot import force_utf8
    force_utf8()
    sys.exit(main())
