#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""arm_oracle_cases.py — compile the intake anchors into armed oracle
cases (the reward source).

The compiler turns the intake contract into ``oracle/cases/*.yaml`` docs
carrying ALL five arming fields (CASE_ARMING_FIELDS):
one case per primary question, each linked to its own OPEN hypothesis
pair so the runner's admission lints resolve the linkage.

    uv run python scripts/arm_oracle_cases.py --ws <workspace>

What a compiled case claims:

  - ``target_pq`` is the QUESTION TEXT declared by the primary_questions
    entry (``question`` or ``q``; legacy string entries carry it
    directly), never a serialized mapping;
  - ``expected`` pins ``verdict: PASS`` — the declared completion
    anchor's projection through the registered oracle client;
  - ``evidence_refs`` resolve to ``evidence/intake-anchors.yaml``, the
    anchor artifact this compiler writes from task_spec.yaml and
    goal-operationalization.yaml (a declaration, not an invented fact);
  - ``verification`` is the runner's quantified contract: a
    hook-observable verdict state, canary agreement with the declared
    anchor, an ``all`` threshold, and the question it feeds;
  - ``hypotheses``: each question gets a PASS arm and a FAIL arm in the
    ``pq-<qid>`` competitor group; the case links the PASS arm, green
    raises it, red raises the FAIL arm. Both arms are minted here with
    no candidate strings invented, so the runner's cross-candidate and
    live-group lints resolve without a second writer.

Idempotent: existing case files are never touched and existing arm
hypotheses are reused by their body marker. The compiler validates every
doc through the admission lints and through the runner's full
``load_cases`` lints over a staging directory BEFORE writing any case; a
doc it cannot make lawful refuses the whole compile with a named reason
(non-zero exit), never a silently retired case.
"""
from __future__ import annotations

#: the five arming fields a compiled case must carry (the acceptance
#: net and the admission lints arm on the same tuple)
CASE_ARMING_FIELDS = ("channel", "hypothesis_ref", "update_map",
                      "expected", "mutations")

import argparse
import re
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

CASES_REL = Path("oracle") / "cases"
ANCHORS_REL = Path("evidence") / "intake-anchors.yaml"
ANCHORS_SCHEMA = "oracle-case-anchors/1"
HYPOTHESES_REL = Path("hypotheses")
CLAIM_PLACEHOLDER = "C-PENDING"
PASS_ROLE = "pass"
FAIL_ROLE = "fail"
ROLES = (PASS_ROLE, FAIL_ROLE)
QUESTION_KEYS = ("question", "q")
ARM_MARKER_FMT = "oracle-case-arm:{token}:{role}"
METHOD_TO_CHANNEL = {
    "reproduction": "replay",
    "replay-evidence": "replay",
    "replay": "replay",
    "static": "probe",
    "probe": "probe",
    "manual": "probe",
}

_HYP_ID_RE = re.compile(r"H-(\d+)$")
_FRONT_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.DOTALL)


class _CompileRefusal(ValueError):
    """The anchors cannot yield a lawful case — loud, never written."""


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _arming_field_present(doc: dict, field: str) -> bool:
    """One arming field non-empty: ``expected`` must carry the runner's
    canonical entry list (ONE shape law — the executor owns it, see
    ``oracle_runner.expected_shape_error``); mappings/lists must be
    non-empty; scalars must be non-blank strings."""
    value = doc.get(field)
    if field == "expected":
        from oracle_runner import expected_shape_error  # the one law

        return expected_shape_error(value) is None
    if isinstance(value, (dict, list)):
        return bool(value)
    return bool(str(value or "").strip())


def armed_case_ids(ws: Path) -> set[str]:
    """Case ids whose oracle/cases/*.yaml doc is ARMED (every field in
    CASE_ARMING_FIELDS present and non-empty). Deterministic file order;
    a broken or non-mapping case doc is skipped (an unreadable case is
    never armed). Fail-open: never raises into the tick."""
    cdir = Path(ws) / "oracle" / "cases"
    if not cdir.is_dir():
        return set()
    out: set[str] = set()
    for path in sorted(cdir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(
                path.read_text(encoding="utf-8", errors="replace")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(doc, dict):
            continue
        if not all(_arming_field_present(doc, f)
                   for f in CASE_ARMING_FIELDS):
            continue
        cid = str(doc.get("id") or path.stem).strip()
        if cid:
            out.add(cid)
    return out


# ------------------------------------------------------------- questions

def _question_entry(item, index: int) -> dict:
    """One primary_questions item -> {"qid": str|None, "text": str}.

    Shapes (the canonical parse's, plus the text face):
      - string: the text itself, no declared id;
      - dict with ``id``: the text comes from ``question`` then ``q``;
      - legacy one-key mapping: key = id, value = text (value may be null).
    A dict that declares no question text is refused: the target cannot
    silently fall back to the id or the serialized mapping.
    """
    if isinstance(item, str):
        text = item.strip()
        if not text:
            raise _CompileRefusal(
                f"primary_questions item {index} is an empty string")
        return {"qid": None, "text": text}
    if not isinstance(item, dict):
        raise _CompileRefusal(
            f"primary_questions item {index} is {type(item).__name__}; "
            f"expected a string or a mapping")
    if "id" in item:
        qid = item.get("id")
        if not isinstance(qid, str) or not qid.strip():
            raise _CompileRefusal(
                f"primary_questions item {index}: `id` must be a "
                f"non-empty string, got {qid!r}")
        qid = qid.strip()
        for key in QUESTION_KEYS:
            text = item.get(key)
            if isinstance(text, str) and text.strip():
                return {"qid": qid, "text": text.strip()}
        raise _CompileRefusal(
            f"primary_questions item {index} (id {qid!r}) declares no "
            f"question text in 'question' or 'q' — target_pq must be the "
            f"declared question, not the id or a serialized mapping")
    if len(item) != 1:
        raise _CompileRefusal(
            f"primary_questions item {index}: a mapping without 'id' must "
            f"have exactly one key (the legacy form), got {list(item)!r}")
    key, value = next(iter(item.items()))
    if not isinstance(key, str) or not key.strip():
        raise _CompileRefusal(
            f"primary_questions item {index}: key {key!r} is not a "
            f"non-empty string")
    if value is not None and not isinstance(value, str):
        raise _CompileRefusal(
            f"primary_questions item {index} (id {key!r}): value "
            f"{value!r} is not a string or null")
    text = value.strip() if isinstance(value, str) else ""
    return {"qid": key.strip(), "text": text or key.strip()}


def _parse_questions(raw) -> list[dict]:
    """task_spec primary_questions -> [{"index", "qid", "text"}]."""
    if raw is None or raw == [] or raw == {}:
        return []
    if isinstance(raw, dict):
        items = [{key: value} for key, value in raw.items()]
    elif isinstance(raw, list):
        items = raw
    else:
        raise _CompileRefusal(
            f"primary_questions must be a list or mapping, got "
            f"{type(raw).__name__}")
    questions: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(items, 1):
        parsed = _question_entry(item, index)
        if parsed["qid"] is not None:
            if parsed["qid"] in seen:
                raise _CompileRefusal(
                    f"primary_questions: duplicate question id "
                    f"{parsed['qid']!r}")
            seen.add(parsed["qid"])
        questions.append({"index": index, "qid": parsed["qid"],
                          "text": parsed["text"]})
    return questions


def _load_anchors(ws: Path) -> dict:
    spec = _load_yaml(Path(ws) / "task_spec.yaml")
    goal = _load_yaml(Path(ws) / "goal-operationalization.yaml")
    criterion = str(spec.get("success_criterion") or "").strip() or \
        str(goal.get("goal_verbatim") or "").strip()
    goal_verbatim = str(spec.get("goal_verbatim") or "").strip() or \
        str(goal.get("goal_verbatim") or "").strip()
    acceptance = [str(a).strip() for a in
                  (goal.get("acceptance") or []) if str(a).strip()]
    return {
        "questions": _parse_questions(spec.get("primary_questions")),
        "method": str(spec.get("verification_method") or "").strip(),
        "criterion": criterion,
        "goal_verbatim": goal_verbatim,
        "acceptance": acceptance,
    }


# ----------------------------------------------------------- hypotheses

def _case_id(index: int) -> str:
    return f"case-pq-{index:02d}"


def _token(question: dict) -> str:
    """The competition token: the declared id, else the case id (string
    entries declare no id)."""
    return question["qid"] or _case_id(question["index"])


def _marker(token: str, role: str) -> str:
    return ARM_MARKER_FMT.format(token=token, role=role)


def _scan_hypotheses(ws: Path) -> list[dict]:
    """Tolerant read of every ``hypotheses/*.md`` file the compiler needs
    for allocation: id, status, group, body. The store's seal line is
    frontmatter and never reaches the body."""
    root = Path(ws) / HYPOTHESES_REL
    if not root.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(root.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        fields: dict[str, str] = {}
        body = ""
        match = _FRONT_RE.match(text)
        if match:
            for line in match.group(1).splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    fields[key.strip()] = value.strip()
            body = match.group(2)
        rows.append({
            "id": fields.get("id", ""), "status": fields.get("status",
                                                            "open"),
            "group": fields.get("competitor_group", ""),
            "body": body, "stem": path.stem,
        })
    return rows


def _used_numbers(rows: list[dict]) -> set[int]:
    used: set[int] = set()
    for row in rows:
        for candidate in (row["id"], row["stem"]):
            match = _HYP_ID_RE.fullmatch(candidate or "")
            if match:
                used.add(int(match.group(1)))
    return used


def _assign_hypothesis_ids(rows: list[dict],
                           questions: list[dict]) -> dict[tuple, str]:
    """(token, role) -> hypothesis id, reusing OPEN arm hypotheses by
    their body marker and allocating the next free numeric ids for the
    rest. Read-only: the caller decides whether to persist."""
    by_marker: dict[tuple, str] = {}
    for row in rows:
        if row["status"] != "open" or not row["id"]:
            continue
        for question in questions:
            token = _token(question)
            for role in ROLES:
                if _marker(token, role) in row["body"]:
                    by_marker.setdefault((token, role), row["id"])
    used = _used_numbers(rows)
    next_n = 1
    out: dict[tuple, str] = {}
    for question in questions:
        token = _token(question)
        for role in ROLES:
            key = (token, role)
            if key in by_marker:
                out[key] = by_marker[key]
                continue
            while next_n in used:
                next_n += 1
            out[key] = f"H-{next_n:03d}"
            used.add(next_n)
            next_n += 1
    return out


def _hypothesis_body(question: dict, role: str) -> str:
    token = _token(question)
    lines: list[str] = []
    if question["qid"] and not any(ch.isspace() for ch in question["qid"]):
        lines.append(f"pq:{question['qid']}")
    lines.append(_marker(token, role))
    lines.append("")
    verdict = "PASS" if role == PASS_ROLE else "FAIL"
    lines.append(
        f"The armed oracle case {_case_id(question['index'])} realizes "
        f"primary question {question['text']!r}: a {verdict} verdict from "
        f"the registered oracle client is evidence this arm predicts.")
    return "\n".join(lines) + "\n"


def _next_free_id(used: set[int], preferred: str | None) -> str:
    match = _HYP_ID_RE.fullmatch(preferred or "")
    if match and int(match.group(1)) not in used:
        return preferred
    n = 1
    while n in used:
        n += 1
    return f"H-{n:03d}"


def _ensure_hypotheses(ws: Path, anchors: dict,
                       id_map: dict[tuple, str]) -> tuple[dict, int]:
    """Create the missing PASS/FAIL arm hypotheses. Returns the resolved
    id map and the created count; every write goes through the store's
    own sealed writer. The caller's map is never mutated."""
    from hypothesis_store import Hypothesis, HypothesisStore

    store = HypothesisStore(Path(ws) / HYPOTHESES_REL)
    rows = _scan_hypotheses(ws)
    used = _used_numbers(rows)
    resolved = dict(id_map)
    created = 0
    for question in anchors["questions"]:
        token = _token(question)
        for role in ROLES:
            marker = _marker(token, role)
            open_ids = sorted(
                row["id"] for row in rows
                if row["status"] == "open" and row["id"]
                and marker in row["body"])
            if open_ids:
                resolved[(token, role)] = open_ids[0]
                continue
            preferred = resolved.get((token, role))
            while True:
                hyp_id = _next_free_id(used, preferred)
                try:
                    store.create(Hypothesis(
                        id=hyp_id, claim_id=CLAIM_PLACEHOLDER,
                        competitor_group=f"pq-{token}", candidates=[],
                        status="open",
                        predicted_observation=(
                            f"the oracle verdict for {token!r} is "
                            f"{'PASS' if role == PASS_ROLE else 'FAIL'}"),
                        body=_hypothesis_body(question, role)))
                    break
                except FileExistsError:
                    used.add(int(_HYP_ID_RE.fullmatch(hyp_id).group(1)))
                    preferred = None
            rows.append({"id": hyp_id, "status": "open",
                         "group": f"pq-{token}",
                         "body": _hypothesis_body(question, role),
                         "stem": hyp_id})
            used.add(int(_HYP_ID_RE.fullmatch(hyp_id).group(1)))
            resolved[(token, role)] = hyp_id
            created += 1
    return resolved, created


# ----------------------------------------------------------- case docs

def _build_docs(anchors: dict,
                id_map: dict[tuple, str]) -> list[dict]:
    channel = METHOD_TO_CHANNEL.get(anchors["method"].lower(), "probe")
    docs: list[dict] = []
    for question in anchors["questions"]:
        token = _token(question)
        pass_id = id_map[(token, PASS_ROLE)]
        fail_id = id_map[(token, FAIL_ROLE)]
        docs.append({
            "id": _case_id(question["index"]),
            "channel": channel,
            "target_pq": question["text"],
            "hypothesis_ref": pass_id,
            "update_map": {"green_up": [pass_id], "red_up": [fail_id]},
            "expected": [{
                "field": "verdict", "value": "PASS",
                "evidence_refs": [str(ANCHORS_REL)],
            }],
            "mutations": [{"field": "verdict", "kind": "omit"}],
            "verification": {
                "artifact": "oracle client compute()['verdict'] against "
                            "the declared completion anchor",
                "artifact_kind": "hook-state",
                "criterion": "canary-agreement",
                "threshold": {"all": True},
                "feeds_decision": question["text"],
            },
        })
    return docs


def _check_admission(docs: list[dict]) -> None:
    """The semantic admission lints the runner applies — refused before
    any case file exists."""
    import oracle_case_admission as oca

    for doc in docs:
        violations = oca.lint_case(doc)
        if violations:
            raise _CompileRefusal(
                f"case {doc['id']} cannot be made lawful: "
                + " | ".join(violations))


def _validate_with_runner(ws: Path, docs: list[dict]) -> None:
    """The runner's full load-time lint battery over a staging directory.
    Catches everything the semantic lint cannot see on its own — evidence
    ref resolution, hypothesis linkage, the live competition width, and
    the action-signature dedup — without touching the real case dir."""
    import oracle_runner as orun

    runs = Path(ws) / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".oracle-case-staging-",
                                    dir=runs))
    try:
        for doc in docs:
            (staging / f"{doc['id']}.yaml").write_text(
                yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                encoding="utf-8")
        loaded = orun.load_cases(staging)
        if sorted(case["id"] for case in loaded) != sorted(
                doc["id"] for doc in docs):
            raise _CompileRefusal(
                "the staged case set did not load completely")
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# ------------------------------------------------------------- artifacts

def _anchor_document(anchors: dict) -> dict:
    return {
        "schema": ANCHORS_SCHEMA,
        "generated_by": "scripts/arm_oracle_cases.py",
        "goal_verbatim": anchors["goal_verbatim"],
        "success_criterion": anchors["criterion"],
        "verification_method": anchors["method"],
        "acceptance": anchors["acceptance"],
        "primary_questions": [
            {"id": question["qid"] or _case_id(question["index"]),
             "question": question["text"]}
            for question in anchors["questions"]],
    }


def _write_anchor_evidence(ws: Path, anchors: dict) -> Path:
    from _common import atomic_write_text

    path = Path(ws) / ANCHORS_REL
    atomic_write_text(
        path, yaml.safe_dump(_anchor_document(anchors),
                             allow_unicode=True, sort_keys=False))
    return path


def compile_cases(ws: Path) -> list[dict]:
    """Return the case docs for this workspace ([] when the anchors are
    blank — the caller refuses). Raises _CompileRefusal when the anchors
    are present but cannot yield a lawful case. Read-only."""
    ws = Path(ws)
    anchors = _load_anchors(ws)
    if not anchors["questions"] or not anchors["criterion"]:
        return []
    id_map = _assign_hypothesis_ids(_scan_hypotheses(ws),
                                    anchors["questions"])
    docs = _build_docs(anchors, id_map)
    _check_admission(docs)
    return docs


def arm(ws: Path) -> tuple[int, str]:
    """Write the anchor evidence, mint the arm hypotheses, validate the
    compiled docs through the runner's own lints, then write the missing
    case files. Returns (rc, message); a refusal writes no case doc."""
    ws = Path(ws)
    try:
        anchors = _load_anchors(ws)
    except _CompileRefusal as exc:
        return 1, f"refused: {exc}"
    if not anchors["questions"] or not anchors["criterion"]:
        return 1, ("anchors blank (no primary_questions or no success "
                   "criterion) — a workspace that cannot produce a "
                   "reward source is not analyzable under RLVR")
    try:
        _check_admission(_build_docs(
            anchors, _assign_hypothesis_ids(_scan_hypotheses(ws),
                                            anchors["questions"])))
    except _CompileRefusal as exc:
        return 1, f"refused: {exc}"
    try:
        _write_anchor_evidence(ws, anchors)
        id_map = _assign_hypothesis_ids(_scan_hypotheses(ws),
                                        anchors["questions"])
        id_map, _created = _ensure_hypotheses(ws, anchors, id_map)
        docs = _build_docs(anchors, id_map)
        _check_admission(docs)
        _validate_with_runner(ws, docs)
    except _CompileRefusal as exc:
        return 1, f"refused: {exc}"
    except (OSError, ValueError) as exc:
        return 1, f"refused: {type(exc).__name__}: {exc}"
    out_dir = ws / CASES_REL
    out_dir.mkdir(parents=True, exist_ok=True)
    from _common import atomic_write_text

    written = skipped = 0
    for doc in docs:
        out = out_dir / f"{doc['id']}.yaml"
        if out.exists():
            skipped += 1
            continue
        atomic_write_text(
            out, yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))
        written += 1
    return 0, (f"armed {written} oracle case(s) "
               f"({skipped} already present) in {CASES_REL}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ws", required=True)
    args = ap.parse_args(argv)
    rc, msg = arm(Path(args.ws))
    print(f"arm_oracle_cases: {msg}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
