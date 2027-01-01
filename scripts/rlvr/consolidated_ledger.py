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
order. The historical rel migration face (``migrate()`` + the R4 retire
CLI's source registry) is retired (rc7 s0c legacy purge): the
family files are the only ledgers, and an un-migrated legacy rel is
workspace data to clean by hand, never a face this module owns.

Fail-open + warn, house style: reads tolerate absent/dirty files ([]);
appends refuse loudly (ONE warn) but never raise into a producer.
"""
from __future__ import annotations

import hashlib
import json
import os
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
#: workspace, under WS_STORE_REL)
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
#: store root — rel-based read faces resolve it through store_root)
KNOWLEDGE_REL = "knowledge-store.jsonl"

#: the workspace-local store root rel (store_root(ws) resolves here;
#: rel-based faces — source_reliability, the devkit ``@knowledge/``
#: ledger prefix — resolve their files under this dir)
WS_STORE_REL = "runs/posterior"

#: the store root's env override (honored only when it points inside
#: the workspace)
STORE_ENV = "KUNGLAO_POSTERIOR_STORE"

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
    # bounded reward-face choice signal (retired), and the
    # per-rollout deadline timer with its coefficient audit row
    "telemetry": ("disposition/1", "disposition-signal/1",
                  "rollout-timer/1", "rollout-budget/1",
                  # issue-1005 S7: the orphan launch-sweep's resolution
                  # row (retired resolver mirrored it here — the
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
                  "judge-bonus-grading/1", "judge-bonus-saturated/1",
                  # the policy's decision receipt (the full selection
                  # record per sampled draw: decision_id + seed + code
                  # version + per-candidate posteriors) — the settlement
                  # join key face; a dead writer reads 0, never absent
                  "policy-decision-receipt/1",
                  # the claim-selection receipt ledger (rlvr.regret):
                  # every dispatch-selection/1 decision appended whole
                  # with decision_id + seed + code version — the
                  # append-only history the newest-wins pending record
                  # cannot keep; a dead writer reads 0, never absent
                  "dispatch-selection-receipt/1"),
    # issue-1004 R2c: the posterior store's three populations (the
    # cross-task bank rows, the ws-local credit series, the DTS rows —
    # one stamp), and the mined feature table all live in the knowledge
    # family file
    "knowledge": ("posterior-store/1", "feature-table/1",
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


def _inside(child: Path, parent: Path) -> bool:
    """Whether ``child`` is ``parent`` itself or lives under it
    (both real-path resolved; non-existent tails resolve lexically)."""
    c = child.expanduser().resolve()
    p = parent.expanduser().resolve()
    return c == p or p in c.parents


def store_root(ws) -> Path:
    """The learning-store root — resolves INSIDE the workspace
    (``<ws>/runs/posterior``). The declared switch override
    (KUNGLAO_POSTERIOR_STORE) is honored ONLY when it points inside the
    workspace (an eval arm relocating the store deeper within its own
    staged workspace); an override outside the workspace is REFUSED
    loud — the owner ruling keeps every learning store
    workspace-local, so a run can never read or write another
    project's memory — and the workspace-local default is used
    instead (nothing is touched at the refused path)."""
    import runtime_switches  # noqa: PLC0415 — leaf face, import-light
    ws_root = Path(ws).expanduser().resolve()
    default = ws_root / WS_STORE_REL
    env = runtime_switches.get_str(STORE_ENV).strip()
    if env:
        override = Path(env).expanduser()
        if _inside(override, ws_root):
            return override.resolve()
        warn("consolidated_ledger.store_root",
             f"{STORE_ENV}={env} points outside workspace {ws_root} — "
             f"refused (cross-project learning is off, every learning "
             f"store must resolve inside the workspace); using {default}")
    resolved_default = default.resolve()
    if not _inside(resolved_default, ws_root):
        raise ValueError(
            f"{default} resolves outside workspace {ws_root} (a symlink "
            f"may be planted at the store root) — refused: every "
            f"learning store must resolve inside the workspace")
    return resolved_default


def workspace_id_of(ws) -> str:
    """The cross-task identity of a workspace: a digest over the
    resolved absolute path (stable across the workspace's lifetime,
    same-named workspaces in different parents never collide — the
    former ``Path(ws).name`` identity aliased them). Same length
    convention as the feature key (12 hex)."""
    return hashlib.sha256(
        str(Path(ws).expanduser().resolve()).encode("utf-8")).hexdigest()[:12]


def family_path(ws, family: str) -> Path:
    """The consolidated file for one family. Every family is
    workspace-relative: the knowledge family lives under the
    workspace's own store root (cross-project off — a run touches no
    learning store outside its workspace), resolved by
    ``store_root(ws)`` (the single root resolver — an inside-workspace
    env override moves the family file with it). A workspace-less
    knowledge resolution cannot name a store and fails loud (the
    rootless shared-root faces retired with cross-project learning)."""
    if ws is None and family == "knowledge":
        raise ValueError(
            "knowledge family requires a workspace — cross-project "
            "learning is off, the store cannot resolve outside one")
    if family == "knowledge":
        return store_root(ws) / KNOWLEDGE_REL
    return Path(ws) / CONSOLIDATED[family]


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
            except OSError as exc:  # best-effort unlock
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
                except OSError as exc:  # best-effort unlock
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


