# -*- coding: utf-8 -*-
"""update_index — atomic facts/_INDEX.md maintenance (DESIGN §13.6).

_INDEX.md is the orchestrator's O(1) status-count source for cold-restart.
Format: one row per fact:
  F<id> | <status> | <claim_id> | <one-line conclusion>

#538 W-5: the row schema and its parser live in THE single module
(tools/_lib/index_schema.py) shared with digest_build.py — this file is a
write-side consumer: it validates through the shared validator before any
disk write, so a malformed row (e.g. free text in the status column) is
refused, never persisted (畸形行拒写).

Lines starting with '#' are comments (preserved across upserts).
All writes are atomic (tmp→rename) so concurrent/interleaved upserts don't lose rows.
"""
from __future__ import annotations

# issue 275 batch-3: fail-open handlers keep their liveness posture (never
# raise, never change the return shape) but must leave ONE trace - a stderr
# WARN naming the operation + reason, rate-limited to once per op until the
# reason changes (the _zof_warn pattern of issue 276; one ws per process,
# so op is the key).
import sys
from pathlib import Path

from kunglao_log import warn

# observability lifeline: emitted from the working face (main), never at
# import time (no workspace exists then).
import kunglao_log  # noqa: E402

_LIB_DIR = Path(__file__).resolve().parent.parent / "tools" / "_lib"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))
from index_schema import (  # noqa: E402,F401 — re-export face:
    # tests + consumers read update_index.parse_index_text / .IndexSchemaError
    FACT_STATUSES,
    IndexSchemaError,
    format_row,
    parse_index_text,
    read_index,
    validate_row,
)

SEP = ' | '


def count_by_status(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in read_index(path):
        counts[r['status']] = counts.get(r['status'], 0) + 1
    return counts


def upsert(path: Path, fact_id: str, status: str, claim_id: str, conclusion: str) -> None:
    """Insert or update the row for fact_id. Atomic write.

    Raises IndexSchemaError BEFORE touching disk when the row violates the
    single schema (#538: malformed status/ids never land on disk)."""
    validate_row(fact_id, status, claim_id, conclusion)
    rows = read_index(path)
    found = False
    for r in rows:
        if r['fact_id'] == fact_id:
            r['status'] = status
            r['claim_id'] = claim_id
            r['conclusion'] = conclusion
            found = True
            break
    if not found:
        rows.append({'fact_id': fact_id, 'status': status,
                     'claim_id': claim_id, 'conclusion': conclusion})
    _write(path, rows)


def _write(path: Path, rows: list[dict]) -> None:
    comments: list[str] = []
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if line.strip().startswith('#'):
                comments.append(line)
    out = list(comments)
    if comments and rows:
        out.append('')
    for r in rows:
        out.append(format_row(r))
    _atomic_write(path, '\n'.join(out) + '\n')


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


def _row_from_fact(path: Path) -> dict | None:
    """Derive one _INDEX row from a fact file's frontmatter through the
    existing lint_facts parser. None + warn on a malformed fact (missing
    frontmatter/status/claim_id/conclusion, schema violation)."""
    try:
        from lint_facts import _load_fact
        fm = _load_fact(path)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError) as exc:
        # a broken fact never crashes (warned, row skipped)
        warn("update_index.flush", f"{path.name}: unparsable "
             f"({type(exc).__name__}: {exc})")
        return None
    if not isinstance(fm, dict) or not fm:
        warn("update_index.flush", f"{path.name}: no fact frontmatter")
        return None
    fact_id = path.stem
    status = str(fm.get("status") or "").strip()
    claim_id = str(fm.get("claim_id") or "").strip()
    conclusion = " ".join(str(fm.get("title") or "").split())
    if status not in FACT_STATUSES or not claim_id or not conclusion:
        warn("update_index.flush", f"{path.name}: missing/invalid "
             f"status/claim_id/title — row not indexed")
        return None
    try:
        validate_row(fact_id, status, claim_id, conclusion)
    except IndexSchemaError as exc:
        warn("update_index.flush", f"{path.name}: {exc}")
        return None
    return {"fact_id": fact_id, "status": status,
            "claim_id": claim_id, "conclusion": conclusion}


def flush_missing(ws) -> list[str]:
    """Index every facts/F*.md present on disk but absent from
    facts/_INDEX.md (the stop-face late-fact backstop). Existing rows are
    left untouched; a malformed fact or index fails open with a warn.
    Idempotent: returns the added fact ids (empty when nothing is late)."""
    facts_dir = Path(ws) / "facts"
    if not facts_dir.is_dir():
        return []
    index_path = facts_dir / "_INDEX.md"
    try:
        rows = read_index(index_path)
    except (IndexSchemaError, OSError) as exc:
        warn("update_index.flush", f"facts/_INDEX.md unreadable/malformed "
             f"— flush skipped: {exc}")
        return []
    seen = {r["fact_id"] for r in rows}
    added: list[str] = []
    for path in sorted(facts_dir.glob("F*.md")):
        if path.name.startswith("_") or path.stem in seen:
            continue
        row = _row_from_fact(path)
        if row is None:
            continue
        rows.append(row)
        seen.add(path.stem)
        added.append(path.stem)
    if not added:
        return []
    try:
        _write(index_path, rows)
    except OSError as exc:
        warn("update_index.flush", f"facts/_INDEX.md unwritable: {exc}")
        return []
    warn("update_index.flush", f"indexed late fact(s): {', '.join(added)}")
    return added


def main(argv: list[str]) -> int:
    if len(argv) == 7 and argv[1] == 'upsert':
        _, _, path, fid, status, cid, conclusion = argv
        ws = Path(path).resolve().parent.parent
        try:
            kunglao_log.emit(ws, actor="update_index",
                             action="claim_migrate",
                             detail=f"upsert {fid}")
        except (ImportError, RuntimeError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            # observability never blocks (emit is contractually no-raise;
            # the tuple is the defense-in-depth floor)
            warn("update_index.main", f"{type(exc).__name__}: {exc}")
        upsert(Path(path), fid, status, cid, conclusion)
        return 0
    print('Usage: update_index.py upsert <index_path> <fact_id> <status> <claim_id> <conclusion>',
          file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
