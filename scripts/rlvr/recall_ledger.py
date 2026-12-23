#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/recall_ledger.py — the recall bookkeeping ledger (rc7 s0a Task 0.3).

One append-only JSONL per workspace at ``runs/recall-ledger.jsonl``: one
row per recalled CARD per verdict event, so the recall face stops being
事后汇报 (the worker DONE-line verdict had no accounting) and becomes a
measurable rank signal — ``rank`` is the (useful - misleading) / total
score the rerank face (s0b hybrid) and the compile-time recall (S3)
order cards by.

Row schema ``recall-ledger/1`` (every field always present):

    card            the recalled file path (the card identity)
    situation       the coarse situation grid key (hook path: null until
                    S1's situation_class lands; compile-time path: filled)
    operator_class  the step's operator class (hook path: null — no step
                    info; compile-time path: mandatory)
    step_idx        the plan step (hook path: null; compile-time: filled)
    verdict         useful | misleading | unused  (closed vocabulary)
    dispatch_id     the dispatch the row belongs to (hook path:
                    ``worker-status:<stem>`` provenance; compile-time:
                    the dispatch id)
    hybrid_rank     the hybrid-search rank (s0b fills it; null until then)
    rerank_rank     the rerank pass rank (s0b fills it; null until then)

Posture mirrors rlvr/consolidated_ledger: append-only (no rewrite face),
flock-guarded with an unlocked O_APPEND fallback where fcntl is
unavailable, refusal is ONE canonical warn + a receipt naming the reason,
reads tolerate absent/dirty lines. NOT a consolidated family (runs/ 行日志,
not a new family — plan NOT-Building list).
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from kunglao_log import warn  # canonical warn: ONE implementation

LEDGER_SCHEMA = "recall-ledger/1"
LEDGER_REL = Path("runs") / "recall-ledger.jsonl"
VERDICTS = ("useful", "misleading", "unused")


def _now_z() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ledger_path(ws) -> Path:
    return Path(ws) / LEDGER_REL


def _lock_path(p: Path) -> Path:
    return p.parent / f".{p.stem}.lock"


def _nonempty_str(value) -> str | None:
    """A non-empty stripped string, else None (the refusal marker; the
    per-module rlvr idiom)."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _validated_row(row: dict) -> tuple[dict | None, str | None]:
    """The append contract: (doc, None) when the row is legal, (None,
    reason) otherwise — each refusal ONE canonical warn at the caller."""
    card = _nonempty_str(row.get("card"))
    verdict = _nonempty_str(row.get("verdict"))
    dispatch_id = _nonempty_str(row.get("dispatch_id"))
    if not card:
        warn("rlvr.recall_ledger.append",
             f"refused: card must be a non-empty string "
             f"(got {row.get('card')!r})")
        return None, "invalid-card"
    if verdict not in VERDICTS:
        warn("rlvr.recall_ledger.append",
             f"refused: verdict {verdict!r} outside {VERDICTS}")
        return None, "invalid-verdict"
    if not dispatch_id:
        warn("rlvr.recall_ledger.append",
             "refused: dispatch_id must be a non-empty string")
        return None, "invalid-dispatch-id"
    doc = {
        "schema": LEDGER_SCHEMA,
        "ts": _nonempty_str(row.get("ts")) or _now_z(),
        "card": card,
        "situation": _nonempty_str(row.get("situation")),
        "operator_class": _nonempty_str(row.get("operator_class")),
        "step_idx": row.get("step_idx"),
        "verdict": verdict,
        "dispatch_id": dispatch_id,
        "hybrid_rank": row.get("hybrid_rank"),
        "rerank_rank": row.get("rerank_rank"),
    }
    return doc, None


def append(ws, row: dict) -> dict:
    """Append one verdict row (validated, fail-open loud). Returns
    {appended: bool, reason: str | None}; never raises into the producer.

    Refusals (each ONE warn): a non-dict row, an empty/absent card, a
    verdict outside the closed vocabulary, a missing dispatch_id, or a
    row that is not JSON-serializable."""
    if not isinstance(row, dict):
        warn("rlvr.recall_ledger.append",
             f"refused: row is {type(row).__name__}, not a mapping")
        return {"appended": False, "reason": "invalid-input"}
    doc, reason = _validated_row(row)
    if doc is None:
        return {"appended": False, "reason": reason}
    try:
        data = (json.dumps(doc, ensure_ascii=False) + "\n").encode("utf-8")
    except (TypeError, ValueError) as exc:
        warn("rlvr.recall_ledger.append",
             f"row not JSON-serializable ({type(exc).__name__}: {exc}) — "
             f"not appended")
        return {"appended": False, "reason": "not-serializable"}
    return _append_bytes(ledger_path(ws), data)


def _join_chunk(p: Path, data: bytes) -> bytes:
    """Start the appended row on its own line when the file lacks a final
    newline (an O_APPEND onto a unterminated line would glue two rows)."""
    try:
        if not p.exists():
            return data
        with p.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                return data
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                return b"\n" + data
    except OSError as exc:
        warn("rlvr.recall_ledger.lock",
             f"{type(exc).__name__}: {exc} — chunk joined blind")
    return data


@contextmanager
def _flock_hold(lock: Path) -> Iterator[None]:
    """Hold the ledger's lock file (flock; an unlocked O_APPEND fallback
    where fcntl is unavailable — ONE canonical warn on the fallback, the
    consolidated_ledger single-writer posture, never silent)."""
    lock.touch(exist_ok=True)
    fd = None
    try:
        import fcntl
        fd = lock.open("a", encoding="utf-8")
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX)
        except OSError as exc:
            warn("rlvr.recall_ledger.lock",
                 f"{type(exc).__name__}: {exc} — unlocked append")
            fd.close()
            fd = None
    except ImportError:
        fd = None  # Windows/CI: single-writer posture, O_APPEND stays atomic
    except OSError as exc:
        warn("rlvr.recall_ledger.lock",
             f"{type(exc).__name__}: {exc} — unlocked append")
        fd = None
    try:
        yield
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
            except OSError as exc:  # best-effort unlock
                warn("rlvr.recall_ledger.unlock",
                     f"{type(exc).__name__}: {exc}")
            fd.close()


def _append_bytes(p: Path, data: bytes) -> dict:
    """The locked O_APPEND write (the consolidated_ledger posture)."""
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        data = _join_chunk(p, data)
        with _flock_hold(_lock_path(p)):
            write_fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                               0o644)
            try:
                os.write(write_fd, data)
            finally:
                os.close(write_fd)
        return {"appended": True, "reason": None}
    except OSError as exc:
        warn("rlvr.recall_ledger.append",
             f"{p}: {type(exc).__name__}: {exc} — not appended")
        return {"appended": False, "reason": "write-failed"}


def read(ws) -> list[dict]:
    """All ledger rows, oldest first (file order). Tolerant: absent file
    -> [], a dirty line is skipped (a torn telemetry page is never a
    fabricated row)."""
    p = ledger_path(ws)
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        warn("rlvr.recall_ledger.read",
             f"{type(exc).__name__}: {exc} — rows read as empty")
        return []
    out: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def rank(ws, card_ids, operator_class: str | None = None) -> dict:
    """Per-card score over the named cards:
    (useful - misleading) / max(1, total rows for that card).

    ``operator_class`` narrows to the (situation, operator_class) fine
    grid rows (the compile-time face); without it the coarse card grid
    scores (the hook-path rows carry null operator_class). Cards with no
    rows score 0.0 — never a raise, never a negative-by-default."""
    wanted = {str(c) for c in (card_ids or [])}
    scores: dict[str, float] = {card: 0.0 for card in wanted}
    counts: dict[str, list[int]] = {
        card: [0, 0, 0] for card in wanted}  # useful, misleading, total
    for row in read(ws):
        card = str(row.get("card") or "")
        if card not in wanted:
            continue
        if operator_class is not None \
                and str(row.get("operator_class") or "") != operator_class:
            continue
        bucket = counts[card]
        verdict = str(row.get("verdict") or "")
        if verdict == "useful":
            bucket[0] += 1
        elif verdict == "misleading":
            bucket[1] += 1
        bucket[2] += 1
    for card, (useful, misleading, total) in counts.items():
        scores[card] = (useful - misleading) / max(1, total)
    return scores
