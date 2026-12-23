# -*- coding: utf-8 -*-
"""tests/test_ledger_retire_1004.py — Issue 1004 R4: the retire path.

The migration face is a RETIRE, not an archive: every legacy row is
appended into its family's consolidated file, the append is verified
(row counts + native stamps), then the legacy rel AND its ledger lock
are deleted. ``runs/archive`` is never created.

Pins:

  1. every registered legacy rel retires: rows land in the family file
     with their native stamps, the source and its lock are deleted, and
     no ``runs/archive`` appears;
  2. a re-run is idempotent — every rel reads absent, the family bytes
     are unchanged, nothing is appended twice;
  3. ``--dry-run`` writes and deletes nothing;
  4. a rel carrying a foreign stamp refuses the retirement (nothing is
     appended, the source stays);
  5. ``read()`` is family-only — no legacy parameter exists anywhere in
     the read path;
  6. no production source carries a removed compat name or a legacy rel
     literal;
  7. the consolidated family lock spans the append+verify+delete span
     (the deadlock guard: appending under the held lock must not
     re-acquire it);
  8. revocation after full migration never resurrects a revoked row,
     and the revoke face never writes a legacy rel.
"""
from __future__ import annotations

import inspect
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests", ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import consolidate_ledgers as cli  # noqa: E402 — the R4 CLI surface
from rlvr import consolidated_ledger as cl  # noqa: E402

TS = "2026-12-09T00:00:00Z"

#: the registry is the single source; the explicit list pins its FULL
#: membership (a dropped rel would silently stop retiring)
LEGACY_RELS = (
    # experience
    "runs/transitions.jsonl", "runs/q-cell-log.jsonl",
    "runs/step-ledger.jsonl", "runs/evidence-credit.jsonl",
    "runs/method-family-log.jsonl",
    # settlement
    "runs/rollout-ledger.jsonl", "runs/attributed-waste.jsonl",
    "cost_events.jsonl",
    # telemetry
    "runs/interventions.jsonl", "runs/predictions.jsonl",
    "runs/situation-stream.jsonl", "runs/strategy-log.jsonl",
    # knowledge
    "posterior-store.jsonl", "marl-negative.jsonl",
    "runs/feature-table.jsonl", "runs/posterior-store.jsonl",
)

#: the removed compat names — no production source may carry them
REMOVED_NAME_RE = re.compile(
    r"\.LEGACY\b|\bSWITCHED\b|\bDEFAULT_MIGRATION\b|\bARCHIVE_DIR_REL\b"
    r"|\binclude_legacy\b|\b_archive_dst\b|\barchive_dir\b")

#: surfaces allowed to name a legacy rel / removed name: the R4 CLI's
#: own registry is the migration source list
SANCTIONED_SURFACES = ("scripts/consolidate_ledgers.py",)


def _ws(tmp_path: Path, name: str = "ws") -> Path:
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    return ws


def _seed(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8")


def _seed_every_rel(ws: Path) -> dict[str, dict[str, list[dict]]]:
    """One stamped + one unstamped row per rel, plus the rel's lock file.
    Returns the rows seeded per family per rel (the expectation set)."""
    seeded: dict[str, dict[str, list[dict]]] = {}
    for family, rels in cli.MIGRATION_SOURCES.items():
        seeded[family] = {}
        for rel, schemas in rels.items():
            rows = [
                {"schema": schemas[0], "ts": TS, "rel": rel, "n": 1},
                {"ts": TS, "rel": rel, "n": 2},  # unstamped
            ]
            src = ws / rel
            _seed(src, rows)
            lock = src.parent / f".{src.stem}.lock"
            lock.write_text("", encoding="utf-8")
            seeded[family][rel] = rows
    return seeded


def _effective(rows: list[dict], schemas: tuple[str, ...]) -> list[dict]:
    """What the migration must land for one rel: a missing stamp is added
    only when the rel registers exactly one schema."""
    out = []
    for row in rows:
        if str(row.get("schema") or "").strip():
            out.append(row)
        elif len(schemas) == 1:
            out.append({**row, "schema": schemas[0]})
        else:
            out.append(row)  # verbatim — never a guessed stamp
    return out


def _canon(row: dict) -> str:
    return json.dumps(row, sort_keys=True, ensure_ascii=False)


# ------------------------------------------------------------ 0. the registry

def test_the_registry_names_every_legacy_rel():
    rels = [rel for fam in cli.MIGRATION_SOURCES.values() for rel in fam]
    assert sorted(rels) == sorted(LEGACY_RELS)


# ------------------------------------------------- 1. the full retire fixture

def test_every_legacy_rel_retires_into_its_family_and_is_deleted(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    seeded = _seed_every_rel(ws)

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    # every rel retired with its row counts
    for family, rels in seeded.items():
        for rel, rows in rels.items():
            entry = report[family][rel]
            assert entry["status"] == "retired", (family, rel, entry)
            assert entry["rows"] == len(rows), (family, rel)
            assert entry["appended"] == len(rows), (family, rel)
            src = ws / rel
            assert not src.exists(), f"legacy rel survived: {src}"
            assert not (src.parent / f".{src.stem}.lock").exists(), rel
    # no archive, ever
    assert not (ws / "runs" / "archive").exists()
    # the rows are readable from the consolidated files under native stamps
    for family, rels in seeded.items():
        got = Counter(_canon(r) for r in cl.read(ws, family))
        for rel, rows in rels.items():
            stamps = cli.MIGRATION_SOURCES[family][rel]
            for row in _effective(rows, stamps):
                assert got[_canon(row)] >= 1, (family, rel, row)
                if str(row.get("schema") or "").strip():
                    assert str(row["schema"]).startswith(tuple(stamps)), \
                        (family, rel, row["schema"])


# ------------------------------------------------------- 2. idempotent rerun

def test_a_rerun_retires_nothing_more_and_changes_no_byte(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    _seed_every_rel(ws)
    assert cl.migrate(ws, sources=cli.MIGRATION_SOURCES)
    family_files = {f: cl.family_path(ws, f) for f in cl.FAMILIES}
    before = {f: p.read_bytes() if p.is_file() else None
              for f, p in family_files.items()}

    again = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    for family, rels in cli.MIGRATION_SOURCES.items():
        for rel in rels:
            assert again[family][rel]["status"] == "absent", (family, rel)
    after = {f: p.read_bytes() if p.is_file() else None
             for f, p in family_files.items()}
    assert after == before
    assert not (ws / "runs" / "archive").exists()


# ------------------------------------------------------ 3. dry-run mutates 0

def test_a_dry_run_writes_and_deletes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    seeded = _seed_every_rel(ws)
    before = {p.relative_to(ws).as_posix(): p.read_bytes()
              for p in ws.rglob("*") if p.is_file()}

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES, dry_run=True)

    for family, rels in seeded.items():
        for rel, rows in rels.items():
            entry = report[family][rel]
            assert entry["status"] == "dry-run", (family, rel, entry)
            assert entry["appended"] == len(rows), (family, rel)
    after = {p.relative_to(ws).as_posix(): p.read_bytes()
             for p in ws.rglob("*") if p.is_file()}
    assert after == before  # no appends, no deletes, no new locks
    assert not (ws / "runs" / "archive").exists()


# ------------------------------------------------- 4. foreign stamp refuses

def test_a_foreign_stamp_refuses_the_rel_without_appending(tmp_path,
                                                           monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    src = ws / "runs" / "q-cell-log.jsonl"
    _seed(src, [{"schema": "foreign/9", "ts": TS, "claim": "C-1"}])

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    entry = report["experience"]["runs/q-cell-log.jsonl"]
    assert entry["status"] == "unverified", entry
    assert src.is_file()  # never deleted on a failed verification
    assert not cl.family_path(ws, "experience").exists()
    assert not (ws / "runs" / "archive").exists()


def test_a_malformed_source_line_refuses_the_rel(tmp_path, monkeypatch):
    """A line the append cannot carry must never ride a delete: the
    source is refused whole, its good rows are not partially appended."""
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    src = ws / "runs" / "q-cell-log.jsonl"
    src.write_text(
        json.dumps({"schema": "q-cell-obs/1", "ts": TS}) + "\n"
        + "{not json\n", encoding="utf-8")

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    entry = report["experience"]["runs/q-cell-log.jsonl"]
    assert entry["status"] == "unverified", entry
    assert src.is_file()
    assert not cl.family_path(ws, "experience").exists()


def test_an_undecodable_source_refuses_the_rel(tmp_path, monkeypatch):
    """Invalid UTF-8 must refuse the delete: decoding with replacement
    characters would silently rewrite the values before migration."""
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    src = ws / "runs" / "q-cell-log.jsonl"
    src.write_bytes(b'{"schema": "q-cell-obs/1", "v": "\xff\xfe"}\n')

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    entry = report["experience"]["runs/q-cell-log.jsonl"]
    assert entry["status"] == "unverified", entry
    assert src.is_file()
    assert not cl.family_path(ws, "experience").exists()


def test_an_unreadable_source_refuses_the_rel(tmp_path, monkeypatch):
    import os
    if not hasattr(os, "geteuid") or os.geteuid() == 0:
        import pytest
        pytest.skip("file permissions are not enforced for root")
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    src = ws / "runs" / "q-cell-log.jsonl"
    _seed(src, [{"schema": "q-cell-obs/1", "ts": TS}])
    src.chmod(0)
    try:
        report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)
    finally:
        src.chmod(0o600)

    entry = report["experience"]["runs/q-cell-log.jsonl"]
    assert entry["status"] == "unverified", entry
    assert src.is_file()
    assert not cl.family_path(ws, "experience").exists()


# -------------------------------------- 5. the read path is family-only

def test_the_read_path_has_no_legacy_parameter(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    assert "include_legacy" not in inspect.signature(cl.read).parameters
    ws = _ws(tmp_path)
    _seed(ws / "runs" / "transitions.jsonl",
          [{"schema": "transition/1", "ts": TS, "dispatch_id": "C-old"}])
    live = {"schema": "transition/1", "ts": TS, "dispatch_id": "C-live"}
    assert cl.append(ws, "experience", live) is True
    assert cl.read(ws, "experience") == [live]


# ------------------------------------------------ 6. the removed-name scan

def _production_sources() -> list[Path]:
    out = [p for base in (SCRIPTS, ROOT / "hooks")
           for p in sorted(base.rglob("*.py"))]
    return [p for p in out
            if p.name != "conftest.py"
            and not any(s in p.as_posix() for s in SANCTIONED_SURFACES)]


def test_no_production_source_carries_a_removed_name_or_legacy_rel():
    offenders: list[str] = []
    for path in _production_sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in REMOVED_NAME_RE.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(ROOT)}:{line}: "
                             f"{match.group(0)}")
        for rel in LEGACY_RELS:
            if rel in text:
                offenders.append(f"{path.relative_to(ROOT)}: {rel}")
        if "migration_source_path(" in text \
                and path.name != "consolidated_ledger.py":
            offenders.append(f"{path.relative_to(ROOT)}: migration_source_path call")
    assert not offenders, (
        "production sources must not name a removed compat surface "
        "(the R4 CLI registry is the only sanctioned naming site):\n"
        + "\n".join(offenders))


# ------------------------------------- 7. the lock spans the retire span

def test_migrate_appends_under_the_held_family_lock_without_deadlock(
        tmp_path, monkeypatch):
    """The per-rel span holds the family lock; the append inside it must
    not re-acquire the same flock (a self-deadlock). A pre-existing
    family row and lock make the lock real."""
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    prior = {"schema": "transition/1", "ts": TS, "dispatch_id": "C-prior"}
    assert cl.append(ws, "experience", prior) is True
    _seed(ws / "runs" / "transitions.jsonl",
          [{"schema": "transition/1", "ts": TS, "dispatch_id": "C-new"}])

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert report["experience"]["runs/transitions.jsonl"]["status"] \
        == "retired"
    assert cl.read(ws, "experience", schema_prefix="transition") == [
        prior,
        {"schema": "transition/1", "ts": TS, "dispatch_id": "C-new"},
    ]


# ------------------------------------------ 8. revocation after migration

def test_revoke_after_full_migration_never_resurrects(tmp_path, monkeypatch):
    from rlvr import crystallize as crystallize_mod
    from rlvr.strategy_store import workspace_id_of
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl", [
        {"schema": "marl-negative/1", "ts": TS, "workspace_id": mine,
         "claim_ref": "C-9", "method_family": "old", "fails": 1},
        {"schema": "marl-negative/1", "ts": TS, "workspace_id": mine,
         "claim_ref": "C-keep", "method_family": "keep", "fails": 2}])
    assert cl.migrate(ws, sources=cli.MIGRATION_SOURCES)
    assert not (ws / "marl-negative.jsonl").exists()

    out = crystallize_mod.revoke_claim(ws, "C-9")
    assert out["negatives_removed"] == 1
    # the pre-move rel is gone; a re-run can resurrect nothing
    assert cl.migrate(ws, sources=cli.MIGRATION_SOURCES)
    rows = cl.read(ws, "knowledge", schema_prefix="marl-negative")
    assert [r["claim_ref"] for r in rows] == ["C-keep"]


def test_revoke_never_rewrites_a_legacy_rel(tmp_path, monkeypatch):
    """The revoke face is family-only after the cutover: a pre-move rel
    left on disk is never read or rewritten (the migration is its only
    consumer — the R4 CLI)."""
    from rlvr import crystallize as crystallize_mod
    from rlvr.strategy_store import workspace_id_of
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    src = ws / "marl-negative.jsonl"
    _seed(src, [{"schema": "marl-negative/1", "ts": TS,
                 "workspace_id": mine, "claim_ref": "C-9",
                 "method_family": "old", "fails": 1}])
    before = src.read_bytes()

    out = crystallize_mod.revoke_claim(ws, "C-9")

    assert out == {"negatives_removed": 0, "broadcasts_removed": 0}
    assert src.read_bytes() == before
    # the revoke records its tombstone family-only; the pre-move row is
    # neither read nor rewritten by the revoke face
    derived = [r for r in cl.read(ws, "knowledge")
               if str(r.get("schema") or "") != cl.REVOCATION_SCHEMA]
    assert derived == []


# ------------------------------------------------------------- 9. the CLI

def test_the_cli_requires_an_explicit_mode(tmp_path):
    ws = _ws(tmp_path)
    _seed(ws / "runs" / "transitions.jsonl",
          [{"schema": "transition/1", "ts": TS, "dispatch_id": "C-1"}])

    assert cli.main([str(ws)]) == 2  # a destructive retire needs the flag
    assert (ws / "runs" / "transitions.jsonl").is_file()


def test_the_cli_dry_run_reports_and_the_retire_legacy_flag_deletes(
        tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    _seed(ws / "runs" / "transitions.jsonl",
          [{"ts": TS, "dispatch_id": "C-1"}])

    assert cli.main([str(ws), "--dry-run"]) == 0
    assert (ws / "runs" / "transitions.jsonl").is_file()
    assert "dry-run" in capsys.readouterr().out

    assert cli.main([str(ws), "--retire-legacy"]) == 0
    assert not (ws / "runs" / "transitions.jsonl").exists()
    assert not (ws / "runs" / "archive").exists()
    assert "retired" in capsys.readouterr().out

    assert cli.main([str(ws), "--retire-legacy"]) == 0  # idempotent
    assert "absent" in capsys.readouterr().out


def test_the_cli_exits_3_on_an_unverified_rel(tmp_path, monkeypatch,
                                              capsys):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    _seed(ws / "runs" / "q-cell-log.jsonl",
          [{"schema": "foreign/9", "ts": TS}])

    assert cli.main([str(ws), "--retire-legacy"]) == 3

    assert (ws / "runs" / "q-cell-log.jsonl").is_file()
    assert "unverified" in capsys.readouterr().out
