#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/consolidated_ledger.py — the 4-file ledger consolidation core (issue-721).

Twelve-plus JSONL ledgers fragmented ONE logical stream (what happened /
how it closed / what was observed / what is known) across 12+ physical
files. The determinism wall never lived in file separation — it lives in
the ROW contracts (append-only, ``<name>/N`` schema stamps, identity ts,
flock), and the pre-consolidation step ledger already hosted
step-record/1 AND step-record/2 in one file (the precedent). This module
is the core:

    runs/experience.jsonl   WHAT HAPPENED    (the learning feed)
    runs/settlement.jsonl   HOW IT CLOSED    (the credit)
    runs/telemetry.jsonl    WHAT WAS OBSERVED (audit)
    runs/posterior/knowledge-store.jsonl  WHAT IS KNOWN (workspace-local
                                          store — cross-project off)

Row contracts (unchanged, now enforced HERE):

  - append-only: no rewrite path exists in this module;
  - every row carries a ``<name>/N`` schema stamp — ``append`` REFUSES a
    stampless row (an unattributable row inside a multi-schema file is
    the orphan-store bug class issue-721 exists to kill): ONE warn + False;
  - single-writer appends take ``.<stem>.lock`` in the file's own dir via
    the house lock-file pattern: the knowledge family takes the strict
    platform lock it shares with the revocation rewrite and is REFUSED
    (False, one warn) when no real lock can be taken; the other families
    keep flock (POSIX fcntl) with an unlocked O_APPEND fallback where
    fcntl is unavailable (single writes stay atomic, CI is single-tenant);
  - identity ts lives on the rows — this module adds nothing to a row.

Post-cutover read contract: every writer was moved onto the family files
by R2a/R2b/R2c, so ``read()`` returns exactly one consolidated file's
rows — no alternate branch, no include flag, chronology IS file
order. The one remaining migration face is ``migrate()``: its per-rel
SOURCE LIST is explicit (``sources``), owned by the R4 retire CLI
(scripts/consolidate_ledgers.py), which appends the historical rows into
the family files, verifies the row counts + native stamps, and then
DELETES the source rel and its ledger lock — never archives.

Fail-open + warn, house style: reads tolerate absent/dirty files ([]);
appends refuse loudly (ONE warn) but never raise into a producer.
"""
from __future__ import annotations

import json
import os
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from kunglao_log import iter_jsonl, warn  # canonical warn: ONE implementation

FAMILIES = ("experience", "settlement", "telemetry", "knowledge",
            "chains")

#: the revocation tombstone — one row per (workspace, claim) the revoke
#: face records, so the one-time retire can drop a revoked pre-move row
#: against the record instead of appending it back as live
REVOCATION_SCHEMA = "revocation/1"

#: family -> consolidated file (all ws-relative — the knowledge family
#: is workspace-local too: every learning store resolves inside the
#: workspace, under strategy_store.WS_STORE_REL)
CONSOLIDATED: dict[str, str] = {
    "experience": "runs/experience.jsonl",
    "settlement": "runs/settlement.jsonl",
    "telemetry": "runs/telemetry.jsonl",
    "knowledge": "runs/posterior/knowledge-store.jsonl",
    # the rollout-chain index (one subagent session = one chain; an
    # index over the step/settlement rows, never a content copy)
    "chains": "runs/rollout-chains.jsonl",
}

#: the knowledge family's file name (resolved under the workspace's
#: store root — rel-based read faces resolve it through
#: strategy_store.store_root)
KNOWLEDGE_REL = "knowledge-store.jsonl"

#: family -> every registered stamp. Two origins, one contract:
#:   - schemas BORN in a consolidated file (no pre-consolidation series);
#:   - schemas whose writers were MOVED onto the family files by the
#:     issue-1004 family moves (R2a settlement / R2b telemetry / R2c
#:     knowledge) — their pre-move series land here through the R4
#:     migration carrying their original stamp.
#: ``liveness()`` pre-seeds every registered stamp at 0: a schema whose
#: writer dies must read DEAD, never be absent (an unregistered stamp is
#: invisible).
NATIVE_SCHEMAS: dict[str, tuple[str, ...]] = {
    "experience": ("case-observation/1", "case-amendment/1",
                   # issue-796: the Φ-tree economy rows (resolution /
                   # elimination / signed clawback / calibration) are
                   # born in the consolidated experience file
                   "hypothesis-resolution/1", "hypothesis-elimination/1",
                   "phi-clawback/1", "phi-calibration/1",
                   # the strategic route choice (FIGHT/BYPASS/INVEST +
                   # propensity) is the learning feed's action face — a
                   # dead writer must read 0, never be absent
                   "strategic-action/1",
                   # the dispatch-gate reject face (issue-1005 S8): the
                   # gate's rc=2 tail appends the row the decision
                   # machine's feedback reads — a dead writer must read
                   # 0, never be absent
                   "dispatch-reject/1",
                   # the moved writers' series (issue-1004 R2a/R2b/R2c
                   # moved them onto this file; the stamps ride the
                   # migrated rows)
                   "transition/1", "q-cell-obs/1",
                   "step-record/1", "step-record/2",
                   "evidence-item/1", "credit-amendment/1",
                   # the pre-move method-family usage side-ledger
                   # (retired into this family by the R4 CLI)
                   "method-family-usage/1",
                   # the live family writers' stamps (registered so a
                   # dead writer reads 0, never absent): the censored
                   # row (q_cells, the #955 link-12 face) and the
                   # q-cell action/result trajectory rows (q_cells'
                   # _append_v2)
                   "censored/1", "q-cell-action/1", "q-cell-result/1"),
    # issue-802: the blind settlement wire row (the settler-identity
    # liveness evidence) is born in the consolidated file
    "settlement": ("settlement-wire/1",
                   # the cost-event rows (cost_gate + the capture hook)
                   # write the settlement family directly — registered so
                   # a dead writer reads 0, never absent
                   "cost-event/1",
                   # the moved writers' series (issue-1004 R2a)
                   "rollout-ledger/1", "attributed-waste/1",
                   # the distillation attempt row (rlvr.distill_rollout
                   # — the self-distill trajectory credit feed; a dead
                   # writer must read 0, never absent)
                   "distill-rollout/1"),
    # the one evidence-gated disposition row per episode (rlvr.disposition
    # mirrors it here, so a dead writer must read 0, never be absent), its
    # bounded reward-face choice signal (rlvr.disposition_reward), and the
    # per-rollout deadline timer with its coefficient audit row
    "telemetry": ("disposition/1", "disposition-signal/1",
                  "rollout-timer/1", "rollout-budget/1",
                  # issue-1005 S7: the orphan launch-sweep's resolution
                  # row (rlvr.orphan_resolver mirrors it here — the
                  # close-path audit face; pre-seeded at 0 so a dead
                  # resolver reads DEAD, never absent)
                  "orphan-resolution/1",
                  # issue-1004 R2b: the strategy-log dispatch rows (the
                  # dispatch-gate writer) write the telemetry family
                  # directly — registered so a dead writer reads 0,
                  # never absent
                  "strategy-log/1",
                  # the moved writers' series (issue-1004 R2b)
                  "intervention/1", "prediction-ledger/1", "situation/1",
                  # the pricing face's probe-price row (rlvr.pricing —
                  # the issue-801-shaped probe-consumption account; a
                  # dead writer must read 0, never absent)
                  "probe-price/1",
                  # the judge capped-bonus face (script-primary reward
                  # + judge extra bonus): the per-grading telemetry row
                  # (the saturation detector's only state) and the
                  # saturation signal (the growth loop's mint-claim
                  # trigger) — registered so a dead writer reads 0,
                  # never absent
                  "judge-bonus-grading/1", "judge-bonus-saturated/1"),
    # issue-1004 R2c: the posterior store's three populations (the
    # cross-task bank rows, the ws-local credit series, the DTS rows —
    # one stamp), the negative-knowledge rows, and the mined feature
    # table all live in the knowledge family file
    "knowledge": ("posterior-store/1", "marl-negative/1",
                  "feature-table/1",
                  # the revocation tombstone (the revoke face's durable
                  # record; the retire path reconciles against it)
                  REVOCATION_SCHEMA),
    # the rollout-chain index rows (born in a consolidated file — a
    # dead chain writer must read 0, never be absent)
    "chains": ("rollout-chain/1",),
}

#: family -> every registered stamp (liveness reports all of them; a dead
#: schema reads 0 — visible, never silently absent)
REGISTERED: dict[str, tuple[str, ...]] = {
    family: NATIVE_SCHEMAS.get(family, ()) for family in FAMILIES
}

NO_SCHEMA = "(no-schema)"

#: the store root's env override (mirrors strategy_store.STORE_ENV —
#: the resolver single source is strategy_store.store_root; the override
#: is honored only when it points inside the workspace)
STORE_ENV = "KUNGLAO_POSTERIOR_STORE"


def family_path(ws, family: str) -> Path:
    """The consolidated file for one family. Every family is
    workspace-relative: the knowledge family lives under the
    workspace's own store root (cross-project off — a run touches no
    learning store outside its workspace), delegated to
    ``strategy_store.store_root(ws)`` (the single root resolver — an
    inside-workspace env override moves the family file with it). A
    workspace-less knowledge resolution cannot name a store and fails
    loud (the rootless shared-root faces retired with cross-project
    learning)."""
    if ws is None and family == "knowledge":
        raise ValueError(
            "knowledge family requires a workspace — cross-project "
            "learning is off, the store cannot resolve outside one")
    if family == "knowledge":
        from rlvr import strategy_store as _ss  # noqa: PLC0415 — lazy (cycle)
        return _ss.store_root(ws) / KNOWLEDGE_REL
    return Path(ws) / CONSOLIDATED[family]


def migration_source_path(ws, family: str, rel: str) -> Path:
    """One MIGRATION-SOURCE rel. All rels resolve ws-relative: the
    knowledge family is workspace-local, so the guarded-root rels of
    the pre-cross-project era resolve under the workspace as well —
    which reads absent (a workspace never carried the global store
    inside it), making the migration a no-op for them (no cross-project
    carry-in by design; the global store file itself is simply no
    longer touched). A ``None`` ws cannot name a workspace: the
    ws-scoped ``runs/`` rels degrade to the module dir's sibling — that
    sibling does not exist as a workspace, so the degraded rel reads
    empty."""
    return Path(ws if ws is not None else
                Path(__file__).resolve().parent) / rel


def _lock_path(p: Path) -> Path:
    return p.parent / f".{p.stem}.lock"


@contextmanager
def family_lock(ws, family: str):
    """Exclusive hold of the family file's consolidated lock — the
    mutating-but-not-appending faces (the revocation rewrite) run
    INSIDE it so a concurrent ``append`` between their read and their
    atomic write can never be lost (issue-1004 R2c review fix). The
    knowledge family always takes a real lock shared with append; an
    unavailable lock refuses the rewrite. Other families retain their
    existing append-only fallback posture."""
    p = family_path(ws, family)
    p.parent.mkdir(parents=True, exist_ok=True)
    lock = _lock_path(p)
    if family == "knowledge":
        from platform_matrix import exclusive_file_lock
        with exclusive_file_lock(lock):
            yield
        return
    lock.touch(exist_ok=True)
    fd = None
    try:
        try:
            import fcntl
            fd = lock.open("a", encoding="utf-8")
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX)
            except OSError as exc:
                warn("rlvr.consolidated_ledger.lock",
                     f"{type(exc).__name__}: {exc} — unlocked hold")
                fd.close()
                fd = None
        except ImportError:
            fd = None  # Windows/CI: single-writer posture, no flock
        except OSError as exc:
            warn("rlvr.consolidated_ledger.lock",
                 f"{type(exc).__name__}: {exc} — unlocked hold")
            fd = None
        yield
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
            except Exception as exc:  # noqa: BLE001 — best-effort unlock
                warn("rlvr.consolidated_ledger.unlock",
                     f"{type(exc).__name__}: {exc}")
            fd.close()


def _missing_final_newline(p: Path) -> bool:
    """True when a non-empty file's last byte is not a newline. O_APPEND
    would glue the next row onto that line, and the joined line then
    parses as neither row (the read face loses both)."""
    try:
        with p.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                return False
            fh.seek(-1, os.SEEK_END)
            return fh.read(1) != b"\n"
    except OSError:
        return False


def _joined_chunk(p: Path, data: bytes) -> bytes:
    """The chunk a row append must write (see ``_missing_final_newline``):
    the row starts on its own line."""
    return b"\n" + data if _missing_final_newline(p) else data


def _raw_append(p: Path, data: bytes) -> None:
    """The one-shot lockless O_APPEND write (the caller holds the posture)."""
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def _locked_append(p: Path, data: bytes, *, locked: bool = False) -> bool:
    """Append one chunk under the file lock. The knowledge family takes
    the strict platform lock it shares with the revocation rewrite: when
    no real lock can be taken the append is refused (False, one warn).
    The other families keep flock (POSIX) with an unlocked O_APPEND
    fallback where fcntl is unavailable (the rollout-ledger pattern).
    ``locked=True`` is the lock-held internal face (the retire path and
    the revoke face's tombstone): the caller already holds
    ``family_lock``, so the chunk is O_APPEND-written without
    re-acquiring the same lock (a nested flock would deadlock).
    Never raises."""
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        data = _joined_chunk(p, data)
        if locked:
            _raw_append(p, data)
            return True
        lock = _lock_path(p)
        if p.name == KNOWLEDGE_REL:
            from platform_matrix import exclusive_file_lock
            with exclusive_file_lock(lock), p.open("ab") as stream:
                stream.write(data)
            return True
        lock.touch(exist_ok=True)
        fd = None
        try:
            import fcntl
            fd = lock.open("a", encoding="utf-8")
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX)
            except OSError as exc:
                warn("rlvr.consolidated_ledger.lock",
                     f"{type(exc).__name__}: {exc} — unlocked append")
                fd.close()
                fd = None
        except ImportError:
            fd = None  # Windows/CI: O_APPEND write stays atomic
        except OSError as exc:
            warn("rlvr.consolidated_ledger.lock",
                 f"{type(exc).__name__}: {exc} — unlocked append")
            fd = None
        try:
            _raw_append(p, data)
            return True
        finally:
            if fd is not None:
                try:
                    fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
                except Exception as exc:  # noqa: BLE001 — best-effort unlock
                    warn("rlvr.consolidated_ledger.unlock",
                         f"{type(exc).__name__}: {exc}")
                fd.close()
    except OSError as exc:
        warn("rlvr.consolidated_ledger.append",
             f"{p}: {type(exc).__name__}: {exc}")
        return False


def _append_payload(family: str, row: dict) -> bytes | None:
    """The append contract's validation + serialization, shared by the
    locking and the lock-held faces: an unknown family, a row without a
    non-empty whitespace-free STRING ``schema`` stamp, or a
    non-serializable row is refused (ONE warn, None) — the multi-schema
    file stays attributable, and an unstripped stamp can never go
    invisible to its own filtered read."""
    if family not in CONSOLIDATED:
        warn("rlvr.consolidated_ledger.append",
             f"unknown family {family!r} — row not appended")
        return None
    stamp = row.get("schema") if isinstance(row, dict) else None
    if (not isinstance(row, dict) or not isinstance(stamp, str)
            or not stamp.strip() or stamp != stamp.strip()):
        warn("rlvr.consolidated_ledger.append",
             f"refused a row without a valid <name>/N schema stamp for "
             f"{family!r} (got {stamp!r}): stamps must be non-empty, "
             f"whitespace-free strings — the attribution contract of the "
             f"multi-schema family files")
        return None
    try:
        return (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    except (TypeError, ValueError) as exc:
        warn("rlvr.consolidated_ledger.append",
             f"row not JSON-serializable for {family!r} "
             f"({type(exc).__name__}: {exc}) — not appended")
        return None


def append(ws, family: str, row: dict) -> bool:
    """Append one row to the family's consolidated file (flock-guarded,
    append-only). The ROW CONTRACT is enforced here (``_append_payload``):
    a row without a non-empty, whitespace-free STRING ``schema`` stamp is
    refused (ONE warn, False). Fail-open: never raises into a producer
    (a non-serializable row is refused, not propagated)."""
    data = _append_payload(family, row)
    if data is None:
        return False
    try:
        return _locked_append(family_path(ws, family), data)
    except ValueError as exc:  # workspace-less knowledge store — loud
        warn("rlvr.consolidated_ledger.append",
             f"{family!r}: {exc} — not appended")
        return False


def append_locked(ws, family: str, row: dict) -> bool:
    """``append`` for a caller that ALREADY holds ``family_lock(ws,
    family)`` — a mutation and its durable record land in one critical
    section (re-taking the same lock would self-deadlock). Same row
    contract and fail-open posture as ``append``."""
    data = _append_payload(family, row)
    if data is None:
        return False
    try:
        return _locked_append(family_path(ws, family), data, locked=True)
    except ValueError as exc:  # workspace-less knowledge store — loud
        warn("rlvr.consolidated_ledger.append",
             f"{family!r}: {exc} — not appended")
        return False


def _read_rows(p: Path) -> list[dict]:
    """Tolerant JSONL read (absent/dirty -> what parses)."""
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        warn("ledger_rows_read",
             f"{type(exc).__name__}: {exc} — rows read as empty")
        return []
    return [row for row in iter_jsonl(text.splitlines())
            if isinstance(row, dict)]


def _prefixes(schema_prefix: str | tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(schema_prefix, str):
        return (schema_prefix,)
    return tuple(schema_prefix)


def _stamp_kept(row: dict, prefixes: tuple[str, ...] | None) -> bool:
    if prefixes is None:
        return True
    stamp = str(row.get("schema") or "")
    return any(stamp.startswith(p) for p in prefixes)


def read(ws, family: str, *,
         schema_prefix: str | tuple[str, ...] | None = None) -> list[dict]:
    """All rows of one family, oldest first (file order — since the
    issue-1004 R3 schema cutover the consolidated file is the only
    face, so append order IS chronology). ``schema_prefix`` keeps a
    multi-schema file readable through its stamps (``"step-record"``
    catches /1 and /2; a tuple is any-of). An unknown family reads []
    with ONE warn (the append() refusal symmetry — fail-open on both
    faces)."""
    if family not in CONSOLIDATED:
        warn("rlvr.consolidated_ledger.read",
             f"unknown family {family!r} — no rows read")
        return []
    prefixes = None if schema_prefix is None else _prefixes(schema_prefix)
    try:
        path = family_path(ws, family)
    except ValueError as exc:  # workspace-less knowledge store — loud
        warn("rlvr.consolidated_ledger.read",
             f"{family!r}: {exc} — no rows read")
        return []
    return [row for row in _read_rows(path)
            if _stamp_kept(row, prefixes)]


def liveness(ws) -> dict[str, int]:
    """Per-schema row counts across the four consolidated files — the
    only faces since the issue-1004 R3 schema cutover. Every registered
    schema reports a count — a dead schema reads 0 (visible), never
    silently absent; foreign/unknown stamps and unstamped rows count
    under their own keys. Keys: ``"<family>:<schema>"``."""
    counts: dict[str, int] = {}
    for family in FAMILIES:
        for stamp in REGISTERED.get(family, ()):
            counts[f"{family}:{stamp}"] = 0
    for family in FAMILIES:
        for row in read(ws, family):
            stamp = str(row.get("schema") or "") or NO_SCHEMA
            key = f"{family}:{stamp}"
            counts[key] = counts.get(key, 0) + 1
    return counts


# --------------------------------------------------------- the migration

def _canonical(row: dict) -> str:
    return json.dumps(row, sort_keys=True, ensure_ascii=False)


def _stamp_row(row: dict, schemas: tuple[str, ...]) -> dict:
    """Migration stamping, deliberately timid: a row that already
    carries a schema copies verbatim; an unstamped row gets a stamp ONLY
    when its rel registers exactly ONE schema — a two-schema rel's
    unstamped row is copied verbatim, never guessed."""
    if str(row.get("schema") or "").strip():
        return row
    if len(schemas) == 1:
        return {**row, "schema": schemas[0]}
    return row


def _retire_lock_path(src: Path) -> Path:
    """The legacy rel's own ledger lock (the house ``.<stem>.lock``
    pattern) — retired with the rel."""
    return src.parent / f".{src.stem}.lock"


def _native_stamp(row: dict, schemas: tuple[str, ...]) -> bool:
    """Retire verification, stamp face: a stamped row must carry a stamp
    registered for its rel (prefix match — ``step-record`` catches /1
    and /2); an unstamped row is allowed only as the multi-schema rel's
    sanctioned verbatim anomaly (``_stamp_row`` already stamped every
    single-schema row)."""
    stamp = str(row.get("schema") or "")
    if not stamp.strip():
        return len(schemas) > 1
    return any(stamp.startswith(s) for s in schemas)


def _append_verbatim(target: Path, row: dict, *,
                     locked: bool = False) -> bool:
    """MIGRATION-ONLY bypass of the append() stamp gate: a row whose
    stamp cannot be inferred (its rel registers multiple schemas) is
    copied VERBATIM — history is never dropped and never guessed. ONE
    loud warn names the anomaly; liveness counts the row under
    ``(no-schema)``, so it stays visible. The public append() contract
    is unchanged."""
    warn("rlvr.consolidated_ledger.migrate",
         f"copied an UNSTAMPED row verbatim into {target.name} — its rel "
         f"registers multiple schemas, no stamp can be inferred; the row "
         f"will count under {NO_SCHEMA} in liveness")
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    return _locked_append(target, data, locked=locked)


def _existing_counts(target: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in _read_rows(target):
        key = _canonical(row)
        counts[key] = counts.get(key, 0) + 1
    return counts


def _read_source_rows(p: Path) -> tuple[list[dict] | None, int]:
    """STRICT migration-source read: every non-blank line must parse to a
    JSON object. Returns ``(rows, nonblank_lines)``, or ``(None, n)``
    when the file is unreadable or any line is malformed — the caller
    REFUSES the rel, because deleting a source whose lines were dropped
    would lose history (the live target reads stay tolerant; a deletion
    authorization does not)."""
    try:
        # strict decode: replacement characters would let a corrupted
        # value parse and then ride the delete — a deletion
        # authorization never rewrites bytes silently
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        warn("rlvr.consolidated_ledger.migrate",
             f"{p}: unreadable ({type(exc).__name__}: {exc}) — rel NOT "
             f"retired")
        return None, 0
    rows: list[dict] = []
    bad = 0
    nonblank = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        nonblank += 1
        try:
            row = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(row, dict):
            bad += 1
            continue
        rows.append(row)
    if bad:
        warn("rlvr.consolidated_ledger.migrate",
             f"{p}: {bad} malformed line(s) — rel NOT retired (deleting it "
             f"would drop history)")
        return None, nonblank
    return rows, nonblank


def _append_plan(stamped: list[dict], target: Path) -> list[dict]:
    """The rows still missing from the target (canonical-JSON multiset —
    an already-migrated row is not re-appended, so a crash-rerun is
    idempotent)."""
    existing = _existing_counts(target)
    to_append: list[dict] = []
    for row in stamped:
        key = _canonical(row)
        if existing.get(key, 0) > 0:
            existing[key] -= 1
        else:
            to_append.append(row)
    return to_append


def _append_all(target: Path, rows: list[dict]) -> list[bool]:
    """Append the planned rows under the caller-held family lock; an
    unstamped row (the multi-schema rel anomaly) copies verbatim."""
    results = []
    for row in rows:
        if str(row.get("schema") or "").strip():
            data = (json.dumps(row, ensure_ascii=False)
                    + "\n").encode("utf-8")
            results.append(_locked_append(target, data, locked=True))
        else:
            results.append(_append_verbatim(target, row, locked=True))
    return results


def _missing_from_target(stamped: list[dict], target: Path) -> dict:
    """Verification: every source row's multiset count is present in the
    target. A non-empty result refuses the delete."""
    expected = Counter(_canonical(row) for row in stamped)
    actual = _existing_counts(target)
    return {key: need - actual.get(key, 0)
            for key, need in expected.items()
            if actual.get(key, 0) < need}


def _delete_source(src: Path) -> bool:
    """Delete the legacy rel and its ledger lock (lock first: a failed
    lock delete leaves the rel for the idempotent re-run)."""
    try:
        lock = _retire_lock_path(src)
        if lock.exists():
            lock.unlink()
        src.unlink()
        return True
    except OSError as exc:
        warn("rlvr.consolidated_ledger.migrate",
             f"{src}: delete failed ({type(exc).__name__}: {exc}) — "
             f"rows are in the family file, the rel stays")
        return False


def _revocation_marks(target: Path) -> list[dict]:
    """The revocation tombstones recorded in the family file — the
    durable records the retire path reconciles a source rel against
    (written under the same family lock)."""
    return [row for row in _read_rows(target)
            if str(row.get("schema") or "") == REVOCATION_SCHEMA]


def _drop_revoked(rows: list[dict],
                  marks: list[dict]) -> tuple[list[dict], int]:
    """Split the migration rows into kept and tombstoned (the dropped
    count). The predicate is the revocation face's own: the row must be
    a derived-knowledge row for the marked claim under the same
    workspace identity. A row the revocation could not claim — another
    workspace, the credit series, an unattributed legacy row — is kept,
    so the retire never drops beyond the recorded revocation."""
    wanted = {(m.get("workspace_id"), m.get("claim"))
              for m in marks
              if isinstance(m.get("workspace_id"), str)
              and m.get("workspace_id")
              and isinstance(m.get("claim"), str) and m.get("claim")}
    if not wanted:
        return rows, 0
    from rlvr import crystallize  # noqa: PLC0415 — lazy (cycle)
    kept: list[dict] = []
    dropped = 0
    for row in rows:
        claim = crystallize.derived_claim(row)
        if claim is not None and (row.get("workspace_id"), claim) in wanted:
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


def _retire_rel(ws, family: str, rel: str, schemas,
                target: Path, dry_run: bool) -> dict | None:
    """One rel's retire step (None = absent). The caller holds the
    family lock except on the dry-run report."""
    src = migration_source_path(ws, family, rel)
    if not src.is_file():
        return None
    source_rows, nonblank = _read_source_rows(src)
    if source_rows is None:
        return {"status": "unverified", "rows": nonblank, "appended": 0}
    stamped = [_stamp_row(row, schemas) for row in source_rows]
    if not all(_native_stamp(row, schemas) for row in stamped):
        warn("rlvr.consolidated_ledger.migrate",
             f"{src}: a row carries a stamp this rel does not register "
             f"{schemas} — rel NOT retired, nothing appended")
        return {"status": "unverified", "rows": len(source_rows),
                "appended": 0}
    kept, dropped = stamped, 0
    if family == "knowledge":
        kept, dropped = _drop_revoked(stamped, _revocation_marks(target))
        if dropped:
            warn("rlvr.consolidated_ledger.migrate",
                 f"{src}: {dropped} row(s) dropped — a revocation "
                 f"tombstone in the family file records the claim as "
                 f"revoked; the tombstone is the drop's record")
    to_append = _append_plan(kept, target)
    if dry_run:
        return {"status": "dry-run", "rows": len(source_rows),
                "appended": len(to_append), "dropped": dropped}
    results = _append_all(target, to_append)
    if not all(results):
        return {"status": "partial", "rows": len(source_rows),
                "appended": sum(1 for r in results if r),
                "dropped": dropped}
    missing = _missing_from_target(kept, target)
    if missing:
        warn("rlvr.consolidated_ledger.migrate",
             f"{src}: {len(missing)} row(s) missing from the family file "
             f"after the append — rel NOT retired")
        return {"status": "unverified", "rows": len(source_rows),
                "appended": len(to_append), "dropped": dropped}
    if not _delete_source(src):
        return {"status": "partial", "rows": len(source_rows),
                "appended": len(to_append), "dropped": dropped}
    return {"status": "retired", "rows": len(source_rows),
            "appended": len(to_append), "dropped": dropped}


def _retire_family(ws, family: str, rels, target: Path,
                   dry_run: bool) -> dict[str, dict]:
    """The per-rel retire loop; the caller holds the family lock (the
    read -> append -> verify -> delete span is one critical section, so
    a concurrent revocation rewrite cannot slip between the read and the
    append)."""
    fam: dict[str, dict] = {}
    for rel, schemas in rels.items():
        entry = _retire_rel(ws, family, rel, schemas, target, dry_run)
        fam[rel] = entry if entry is not None else {
            "status": "absent", "rows": 0, "appended": 0}
    return fam


def migrate(ws, families=None, *,
            sources: dict[str, dict[str, tuple[str, ...]]],
            dry_run: bool = False) -> dict:
    """The one-time retire migration, per rel: every source row is
    APPENDED into the family's consolidated file (values preserved; a
    missing stamp added per ``_stamp_row``), the append is VERIFIED —
    every source row present in the target multiset, every stamp native
    to the rel — and then the source rel AND its ledger lock are
    DELETED. No ``runs/archive`` is ever created. Idempotent: rows the
    target already carries are not re-appended, and a re-run over a
    retired rel reports ``absent``. ``dry_run`` reports without writing
    or deleting. The whole per-family span holds ``family_lock``, so a
    concurrent revocation rewrite cannot resurrect a revoked row into
    the append. Knowledge-family source rows a revocation recorded as
    revoked (a ``revocation/1`` tombstone in the family file) are
    DROPPED against that record instead of being appended back as live;
    the count rides the report's ``dropped`` field, so no row is
    dropped without a record. ``sources`` is the EXPLICIT per-family
    source list
    (family -> {rel: the stamps its rows may carry}) — the registry
    lives in the R4 CLI surface
    (scripts/consolidate_ledgers.MIGRATION_SOURCES). ``families`` narrows
    the run (None = every family).
    Returns {family: {rel: {status, rows, appended, dropped}}} with
    status in absent|dry-run|retired|unverified|partial."""
    report: dict[str, dict] = {}
    for family in (families or FAMILIES):
        rels = sources.get(family, {})
        if not rels:
            report[family] = {}
            continue
        target = family_path(ws, family)
        present = [rel for rel in rels
                   if migration_source_path(ws, family, rel).is_file()]
        if dry_run or not present:
            report[family] = _retire_family(ws, family, rels, target,
                                            dry_run=dry_run)
            continue
        try:
            with family_lock(ws, family):
                report[family] = _retire_family(ws, family, rels, target,
                                                dry_run=False)
        except OSError as exc:
            warn("rlvr.consolidated_ledger.migrate",
                 f"{family}: family lock unavailable "
                 f"({type(exc).__name__}: {exc}) — nothing migrated for "
                 f"this family")
            report[family] = {rel: {"status": "partial", "rows": 0,
                                    "appended": 0} for rel in rels}
    return report
