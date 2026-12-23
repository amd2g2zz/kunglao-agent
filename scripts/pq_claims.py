#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pq_claims.py — the sanctioned claim-creation writer (PQ-answering claims).

Before this face existed, a PQ-answering claim (the row that links a
task_spec primary_question to the work that answers it) had NO sanctioned
writer: ws_yaml's set/append is scalar-only (_coerce refuses container
values — a claim row is a mapping), and the register's single-writer guard
refuses hand-typed YAML and direct Bash writes. The orchestrator
reverse-engineered the register schema from source and hand-edited the
register — the failure class this writer removes.

Contract
--------
- ``create_claim(ws, *, title, answers_question, status="OPEN")`` — one
  claim row in the established shape (``CLAIM_ROW_FIELDS``, the init
  scaffold seed's exact field set and order) plus the PQ link
  ``answers_question``; the id continues the register's single ID grammar.
  An unknown question id, a status outside status_defs' vocabulary, a
  missing/broken register or spec refuse loudly and write nothing.
  Idempotent on (answers_question, OPEN): an existing OPEN answering claim
  is returned untouched, never duplicated.
- ``mint_pq_claims(ws)`` — one OPEN claim per unanswered
  ``task_spec.primary_questions`` entry. A question counts as answered when
  ANY non-RETRACTED claim carries its ``answers_question`` link (a
  retraction withdraws the answer, the retraction semantics every
  readiness reader uses), so its question is re-seeded. One atomic
  register rewrite for the whole batch.
- ``seed_from_task_spec(ws)`` — the loop's claim-seeding seam: mint, then
  emit ONE ``pq_claims_minted`` row naming the created ids. Idempotent (a
  turn with nothing new mints nothing and emits nothing).

The write rides the same single-writer discipline as ws_yaml itself: load
the register through the shared register IO, append the mapping row, render
the body through ``ws_yaml.canonical_dump`` (the guard's round-trip
adjudication agrees by construction), re-emit the leading comment header
verbatim (the [initialized] marker and the template stamp), tmp + rename.

CLI:
  python3 pq_claims.py <ws> mint-pq
  python3 pq_claims.py <ws> create --title <text> --answers-question <qid>
                                  [--status OPEN]
Exit codes: 0 ok / 2 refused (the reason on stderr).
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

from _scriptlib import load_register_doc, register_path

#: The established claim row shape — the init scaffold seed's exact field
#: set and order (kunglao-init.seed_claims, the C-001 row). The creation
#: writer appends the PQ link ``answers_question`` after these fields;
#: adding or removing a field here is a REGISTER-FORMAT change, never a
#: writer detail.
CLAIM_ROW_FIELDS = ("id", "status", "claim_class", "boundary_type",
                    "evidence_tier_attempted", "promotion_attempts",
                    "depends_on", "evidence", "title")

#: PQ-answering claims are ANALYSIS claims, born as open observations.
#: ``scaffold`` is init's construction-verified exemption class (the
#: UNVERIFIED_EVIDENCE drift skip and the scaffold-only PROVEN refusal key
#: on it) — an analysis claim must never carry it. ``observation`` is the
#: lint vocabulary's OPEN boundary class.
PQ_CLAIM_CLASS = "analysis"
PQ_CLAIM_BOUNDARY_TYPE = "observation"


class ClaimCreationError(ValueError):
    """A refused claim creation — loud; nothing is written."""


def _legal_statuses() -> frozenset:
    """The claim-status vocabulary (status_defs — the single source)."""
    from status_defs import (ACTIVE_STATUSES, IN_PROGRESS_STATUSES,
                             PARTIAL_STATUSES, SUSPENDED, TERMINAL)
    return frozenset(TERMINAL | PARTIAL_STATUSES | IN_PROGRESS_STATUSES
                     | ACTIVE_STATUSES | SUSPENDED)


def _pq_ids(ws) -> dict:
    """(qid -> question text) from task_spec.primary_questions, through the
    canonical parse (the same face the intake confirm and every convergence
    reader use). No task_spec -> {} (nothing declared); an unparseable spec
    or an invalid question list refuses loudly — a malformed spec never
    degrades to an empty question set."""
    spec_path = Path(ws) / "task_spec.yaml"
    if not spec_path.is_file():
        return {}
    try:
        spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ClaimCreationError(
            f"task_spec.yaml unparseable — the PQ link cannot be "
            f"validated ({exc})") from exc
    if not isinstance(spec, dict):
        raise ClaimCreationError(
            f"task_spec.yaml must be a YAML mapping, got "
            f"{type(spec).__name__}")
    from convergence_check import _parse_primary_questions
    questions, err = _parse_primary_questions(spec)
    if err:
        raise ClaimCreationError(f"task_spec.primary_questions: {err}")
    return {str(qid): (text if isinstance(text, str) else "")
            for qid, text in questions}


def _validated_fields(ws, *, title, answers_question,
                      status) -> tuple[str, str, str]:
    """(title, qid, status_word) — every boundary check the creation face
    performs before any write."""
    title_text = str(title or "").strip()
    if not title_text:
        raise ClaimCreationError("title: a claim needs a non-empty title")
    qid = str(answers_question or "").strip()
    if not qid:
        raise ClaimCreationError(
            "answers_question: a claim needs its primary-question link")
    status_word = str(status or "").strip().upper()
    legal = _legal_statuses()
    if status_word not in legal:
        raise ClaimCreationError(
            f"status {status!r} is not in the claim-status vocabulary "
            f"(status_defs: {sorted(legal)})")
    questions = _pq_ids(ws)
    if not questions:
        raise ClaimCreationError(
            f"no task_spec.yaml primary_questions under {ws} — the PQ "
            f"link {qid!r} cannot be validated (a claim is never minted "
            f"against an undeclared question)")
    if qid not in questions:
        raise ClaimCreationError(
            f"answers_question {qid!r} is not a task_spec "
            f"primary_question (declared: {sorted(questions)})")
    return title_text, qid, status_word


def _load_claims_doc(ws) -> tuple[dict, str]:
    """(document, current text) of the workspace register. A missing,
    non-mapping or torn register refuses loudly — init owns register
    creation and a broken register is never rewritten over."""
    reg_path = register_path(Path(ws))
    if not reg_path.is_file():
        raise ClaimCreationError(
            f"no claim-register.yaml under {ws} — init scaffolds the "
            f"register; the creation writer never invents one")
    old_text = reg_path.read_text(encoding="utf-8")
    try:
        doc = load_register_doc(Path(ws))[0]
    except yaml.YAMLError as exc:
        raise ClaimCreationError(
            f"claim-register.yaml unparseable — refusing to rewrite it "
            f"({exc})") from exc
    if not isinstance(doc, dict):
        raise ClaimCreationError(
            "claim-register.yaml must parse as a YAML mapping (got "
            f"{type(doc).__name__}) — refusing to rewrite it")
    claims = doc.get("claims")
    if claims is None:
        doc["claims"] = claims = []
    elif not isinstance(claims, list):
        # a non-list claims field is a broken register — rewriting it
        # would silently drop whatever shape it carries
        raise ClaimCreationError(
            f"claim-register.yaml claims field is {type(claims).__name__}, "
            "not a list — refusing to rewrite it")
    return doc, old_text


def _claim_row(claims: list, *, title: str, answers_question: str,
               status: str) -> dict:
    """One claim row in the established shape (CLAIM_ROW_FIELDS) plus the
    PQ link; the id continues the register's single ID grammar."""
    from failure_analysis_gate import _next_claim_id  # single ID grammar
    row = {
        "id": _next_claim_id(claims),
        "status": status,
        "claim_class": PQ_CLAIM_CLASS,
        "boundary_type": PQ_CLAIM_BOUNDARY_TYPE,
        "evidence_tier_attempted": 0,
        "promotion_attempts": 0,
        "depends_on": [],
        "evidence": "",
        "title": title,
        "answers_question": answers_question,
    }
    assert tuple(row) == CLAIM_ROW_FIELDS + ("answers_question",), \
        "the creation row must be exactly the established field set + PQ link"
    return row


def _write_register(reg_path: Path, doc: dict, old_text: str) -> str:
    """The creation face's atomic register write — the ws_yaml single-
    writer rendering: canonical_dump body + the leading comment header
    re-emitted verbatim (the marker/stamp carrier), tmp + rename. Returns
    the written text."""
    import ws_yaml
    # _write_prefix is the single-sourced header re-emission (the same
    # cross-module private-import discipline the ID grammar uses).
    text = (ws_yaml._write_prefix(old_text, reg_path)
            + ws_yaml.canonical_dump(doc))
    tmp = reg_path.with_name(reg_path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(reg_path)
    return text


def _emit_creation_settlements(ws, new_text: str, old_text: str) -> None:
    """The register write's settlement leg (the ws_yaml trigger-bus
    discipline): a terminal birth settles exactly like a terminal
    transition; a non-terminal creation emits nothing. Fail-open — the
    event never moves the written state."""
    try:
        from register_proven_gate import emit_settlements
        emit_settlements(Path(ws), new_text, old_text,
                         actor="orchestrator")
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError, yaml.YAMLError,
            RecursionError) as exc:  # event face, never state
        print(f"[kunglao-agent] pq_claims WARN (fail-open): "
              f"settlement event emit failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def create_claim(ws, *, title: str, answers_question: str,
                 status: str = "OPEN") -> dict:
    """Create ONE claim through the sanctioned register writer.

    The row is exactly the established claim shape (``CLAIM_ROW_FIELDS``,
    the init scaffold seed) plus the PQ link ``answers_question``; the id
    continues the register's single ID grammar. ``answers_question`` must
    name a task_spec primary question — an unknown id refuses loudly and
    nothing is written. ``status`` must be in status_defs' vocabulary (a
    claim is normally born OPEN). Idempotent on (answers_question, OPEN):
    an existing OPEN answering claim is returned untouched, never
    duplicated. The register rewrite is the ws_yaml single-writer
    rendering, atomic (tmp + rename)."""
    ws = Path(ws)
    title_text, qid, status_word = _validated_fields(
        ws, title=title, answers_question=answers_question, status=status)
    doc, old_text = _load_claims_doc(ws)
    claims = doc["claims"]
    if status_word == "OPEN":
        duplicate = next(
            (c for c in claims
             if isinstance(c, dict)
             and str(c.get("answers_question") or "") == qid
             and str(c.get("status") or "").upper() == "OPEN"), None)
        if duplicate is not None:
            return duplicate  # one OPEN answering claim per question
    row = _claim_row(claims, title=title_text, answers_question=qid,
                     status=status_word)
    claims.append(row)
    text = _write_register(register_path(ws), doc, old_text)
    _emit_creation_settlements(ws, text, old_text)
    return row


def mint_pq_claims(ws) -> list:
    """Mint one OPEN claim per unanswered task_spec primary question.

    A question counts as answered when ANY non-RETRACTED claim carries its
    ``answers_question`` link — a retraction withdraws the answer (the
    retraction semantics every readiness reader uses), so its question is
    re-seeded. Returns the created rows ([] when every question already has
    its claim); a refused creation propagates loudly (seeding never
    half-reports). One atomic register rewrite for the whole batch — the
    loop's claim-seeding face calls this before a chain decision reads the
    register."""
    ws = Path(ws)
    questions = _pq_ids(ws)
    if not questions:
        return []
    from retract_claim import RETRACTED
    doc, old_text = _load_claims_doc(ws)
    claims = doc["claims"]
    answered = {
        str(c.get("answers_question") or "").strip()
        for c in claims
        if isinstance(c, dict)
        and str(c.get("answers_question") or "").strip()
        and str(c.get("status") or "").upper() != RETRACTED}
    minted: list = []
    for qid, text in questions.items():
        if qid in answered:
            continue
        row = _claim_row(claims, title=text or f"Primary question {qid}",
                         answers_question=qid, status="OPEN")
        claims.append(row)
        minted.append(row)
    if minted:
        written = _write_register(register_path(ws), doc, old_text)
        _emit_creation_settlements(ws, written, old_text)
    return minted


def _seed_candidate_prior(ws) -> None:
    """The candidate-support feeder on the loop seam: a real workspace
    with a task_spec gets the weak multi-family seed prior once (an
    existing seed is a no-op), so a live run's proposal support is not
    limited to the mock harness."""
    from rlvr import priors  # noqa: PLC0415 — lazy leaf
    priors.ensure_intake_prior(ws)


def seed_from_task_spec(ws) -> list:
    """The loop's claim-seeding seam (the task_spec -> claims promise):
    mint every unanswered primary question, then emit ONE
    ``pq_claims_minted`` row naming the created ids. Returns the created
    rows; idempotent — a turn with nothing new mints nothing and emits
    nothing. A refused seed propagates loudly: the loop never decides
    around questions it could not seed."""
    _seed_candidate_prior(ws)
    seeded = mint_pq_claims(Path(ws))
    if seeded:
        import kunglao_log
        kunglao_log.emit(Path(ws), actor="event_loop",
                         action="pq_claims_minted",
                         detail=", ".join(str(r.get("id") or "")
                                          for r in seeded))
    return seeded


# ------------------------------------------------------------------- CLI face

def main(argv: list[str] | None = None) -> int:
    """The sanctioned claim-creation CLI (the orchestrator's path).

    ``mint-pq`` is idempotent: one OPEN claim per unanswered
    task_spec.primary_questions entry, nothing when every question already
    has its answering claim. Exit codes: 0 ok / 2 refused (the reason on
    stderr)."""
    import argparse
    ap = argparse.ArgumentParser(
        prog="pq_claims.py",
        description="the sanctioned claim-creation writer — the register "
                    "is single-writer (canonical_dump body + the comment "
                    "header); hand-typing or Bash-writing it is refused")
    ap.add_argument("workspace", type=Path)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("mint-pq",
                   help="mint one OPEN claim per unanswered "
                        "task_spec.primary_questions entry (idempotent)")
    p_create = sub.add_parser("create",
                              help="create one PQ-answering claim")
    p_create.add_argument("--title", required=True)
    p_create.add_argument("--answers-question", required=True)
    p_create.add_argument("--status", default="OPEN")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "mint-pq":
            minted = mint_pq_claims(args.workspace)
            if not minted:
                print("pq_claims: nothing to mint (every primary "
                      "question already has its answering claim)")
                return 0
            print("pq_claims: minted " + ", ".join(
                f"{r['id']} -> {r['answers_question']}" for r in minted))
            return 0
        row = create_claim(args.workspace, title=args.title,
                           answers_question=args.answers_question,
                           status=args.status)
        print(f"pq_claims: claim {row['id']} answers "
              f"{row['answers_question']} ({row['status']})")
        return 0
    except ClaimCreationError as exc:
        print(f"pq_claims: refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
