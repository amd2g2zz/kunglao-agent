# -*- coding: utf-8 -*-
"""rlvr/settlement_park.py — the informed park faces (issue 1281).

The settlement input doc's WRITER side, split out of the gate module:
the value-question resolver (register ``answers_question`` through the
task spec), the step window scan (mtime-windowed artifact discovery
through the scorer's exclusion wall), the path helpers, and
``park_input`` — the production writer that builds + parks the informed
input doc. The gate (``rlvr.settlement_gate``) owns the WRITE side:
identity, validation, mint, pricing. This module owns the doc's birth
and its reads. Zero judgment, zero ledger writes.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from kunglao_log import warn

from rlvr import settlement_scorer as scorer

#: the parked informed input doc and the ruling doc (path templates)
INPUT_REL = "runs/settlement-input-{step}.json"
VERDICT_REL = "runs/settlement-verdict-{step}.json"

def _default_rules_file() -> Path:
    """The repo-side settlement rules table: module-relative first, the
    CWD-anchored fallback second (a sandboxed copy relocates the module
    but keeps the repo as the working directory)."""
    here = (Path(__file__).resolve().parents[2]
            / "references" / "contracts" / "reward-rules.yaml")
    if here.is_file():
        return here
    return (Path.cwd() / "references" / "contracts"
            / "reward-rules.yaml")

_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _safe_step(step) -> str:
    """A parked path component must be a single safe token (the same
    traversal defense as the launch stash)."""
    from rlvr import launch_stash as _ir  # noqa: PLC0415 — lazy
    step = str(step or "").strip()
    if not _ir.safe_stash_token(step):
        raise ValueError(
            f"settlement gate: unsafe step token {step!r} — not a "
            f"parkable path component")
    return step


def input_rel(step) -> str:
    return INPUT_REL.format(step=_safe_step(step))


def verdict_rel(step) -> str:
    return VERDICT_REL.format(step=_safe_step(step))


def default_rules_path() -> str | None:
    """The repo-side settlement rules table when it exists (the doc may
    legally pin no rules — schema nullable)."""
    rules = _default_rules_file()
    return str(rules) if rules.is_file() else None


# --------------------------------------------------- the question face

#: the two value-function sources the resolver joins: the register row
#: carries ``answers_question`` (the pq id), the task spec maps that id
#: to the question text.
REGISTER_REL = "claim-register.yaml"
TASK_SPEC_REL = "task_spec.yaml"


def _yaml_doc(path: Path) -> dict:
    """Load one YAML mapping; a missing or unreadable file is ``{}``."""
    import ws_yaml  # noqa: PLC0415 — leaf face, import-light
    try:
        doc = ws_yaml.yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, ws_yaml.yaml.YAMLError):
        return {}
    return doc if isinstance(doc, dict) else {}


def claim_question(ws, claim) -> str:
    """The value question the claim answers, resolved register ->
    task_spec (register ``answers_question`` through the task spec).
    Any missing link degrades to "" — the settler judges artifacts,
    never a guessed question."""
    ws = Path(ws)
    qid = ""
    for row in (_yaml_doc(ws / REGISTER_REL).get("claims") or []):
        if isinstance(row, dict) and str(row.get("id") or "") == str(claim):
            qid = str(row.get("answers_question") or "").strip()
            break
    if not qid:
        return ""
    raw = _yaml_doc(ws / TASK_SPEC_REL).get("primary_questions")
    if isinstance(raw, dict):
        text = raw.get(qid)
        return (str(text).strip() if isinstance(text, str) else "") or qid
    for item in (raw or []):
        iqid, text = _question_text(item)
        if iqid and iqid == qid:
            return text
    return ""


def _question_text(item) -> tuple[str, str]:
    """(qid, text) for one raw ``primary_questions`` item — three
    accepted shapes: the template dict (``id`` plus ``q``/``question``),
    the legacy one-key mapping (qid -> free text), and a bare qid
    string (its own text)."""
    if isinstance(item, str):
        return item.strip(), item.strip()
    if not isinstance(item, dict) or not item:
        return "", ""
    if "id" in item:
        qid = str(item.get("id") or "").strip()
        text = str(item.get("q") or item.get("question") or "").strip()
        return qid, text or qid
    if len(item) == 1:
        qid, text = next(iter(item.items()))
        qid = str(qid or "").strip()
        return qid, str(text or "").strip() or qid
    return "", ""


# ------------------------------------------------------ the window scan

def _epoch(ts: str) -> float | None:
    """The house identity-ts format; anything else is an undecidable
    window (None — the caller degrades to an empty scan, never guesses)."""
    try:
        return datetime.strptime(str(ts), _TS_FMT).replace(
            tzinfo=timezone.utc).timestamp()
    except (ValueError, TypeError):
        return None


def step_window_artifacts(ws, since_ts: str,
                          until: datetime | None = None) -> list[str]:
    """The step's LEGAL raw artifacts: the window scan (files under
    evidence/, runs/, scripts/ whose mtime falls in (since_ts, until])
    filtered through the scorer's exclusion wall — the single filter
    point both the builder and the settlement gate use, so a forbidden
    face can never be listed even when the scan surfaced it."""
    until = until or _now_dt()
    try:
        since = _epoch(since_ts)
        if since is None or not isinstance(until, datetime):
            return []
        until_epoch = until.timestamp()
        base = Path(ws)
        out: list[str] = []
        for rel_root in ("evidence", "runs", "scripts"):
            root = base / rel_root
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*")):
                if not p.is_file():
                    continue
                try:
                    mtime = p.stat().st_mtime
                except OSError:
                    continue
                if since < mtime <= until_epoch:
                    rel = p.relative_to(base).as_posix()
                    if scorer.excluded_face(rel) is None:
                        out.append(rel)
        return sorted(out)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        warn("rlvr.settlement_gate.window",
             f"{type(exc).__name__}: {exc}")
        return []


# ------------------------------------------------------------ the park

def park_input(ws, claim, step_id, artifact_paths, *,
               verification=None, question=None, rules_path=None) -> dict:
    """Build + park the INFORMED input doc for one claim's step (the
    production writer — the ChainEnvironment SETTLE phase calls it).

    ``question`` defaults to the claim's resolved value question; an
    explicit ``question=""`` stays empty. ``verification`` defaults to
    the claim's canonical redteam record when one exists.

    Raises ValueError exactly where the builder raises (excluded face,
    missing artifact, an empty artifact list, unsafe step token) — the
    caller cages. Idempotent: identical bytes never rewrite. Returns
    ``{"claim", "step_id", "path", "doc", "parked", "reason"}``."""
    ws = Path(ws)
    rel = input_rel(step_id)  # also the step-safety gate
    if question is None:
        question = claim_question(ws, claim)
    doc = scorer.informed_input(
        ws, claim=str(claim), step_id=str(step_id),
        artifact_paths=list(artifact_paths or ()),
        verification=verification, question=str(question or ""),
        rules_path=default_rules_path() if rules_path is None
        else rules_path)
    p = ws / rel
    blob = json.dumps(doc, ensure_ascii=False, sort_keys=True) + "\n"
    if p.is_file() and p.read_text(encoding="utf-8") == blob:
        return {"claim": str(claim), "step_id": str(step_id), "path": rel,
                "doc": doc, "parked": False, "reason": "unchanged"}
    from _common import atomic_write_text
    atomic_write_text(p, blob, unique=True)
    return {"claim": str(claim), "step_id": str(step_id), "path": rel,
            "doc": doc, "parked": True, "reason": ""}
