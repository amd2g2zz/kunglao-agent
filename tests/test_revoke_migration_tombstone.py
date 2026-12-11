# -*- coding: utf-8 -*-
"""tests/test_revoke_migration_tombstone.py — the revocation tombstone.

A derived-knowledge row can be revoked BEFORE the one-time ledger retire:
the revocation rewrite is family-only, so the pre-move rels still carry
the row and the retire would append it back as live. The fix is a
durable revocation record (a ``revocation/1`` tombstone in the knowledge
family) that the retire path consults and applies under the family lock.

Pins:

  1. revoke -> retire never resurrects the revoked negative or broadcast
     (the window this file exists to close);
  2. the revocation predicate is the revoke face's own: the credit
     series and foreign-workspace rows are never tombstoned;
  3. the retire reports what it dropped (report + CLI), and a dry-run
     reports it without writing or deleting;
  4. the tombstone is one durable record per claim (retried revokes do
     not duplicate it) and is registered for liveness;
  5. a failed tombstone write skips the rewrite — rows are never
     dropped without a record;
  6. a re-run after a tombstoned retire stays idempotent (byte-stable,
     every rel absent), and a revoke that lands AFTER the retire still
     behaves family-only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests", ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import consolidate_ledgers as cli  # noqa: E402
from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import crystallize  # noqa: E402
from rlvr.strategy_store import workspace_id_of  # noqa: E402

TS = "2026-12-09T00:00:00Z"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _seed(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8")


def _neg(mine: str, claim: str | None) -> dict:
    row = {"schema": "marl-negative/1", "ts": TS, "workspace_id": mine,
           "method_family": "dead", "fails": 1}
    if claim is not None:
        row["claim_ref"] = claim
    return row


def _bank(mine: str, claim: str, **extra) -> dict:
    return {"schema": "posterior-store/1", "ts": TS, "workspace_id": mine,
            "claim": claim, "method_family": "m", "credit": 1.0, **extra}


def _negative_claims(ws: Path) -> list[str]:
    return [str(r.get("claim_ref"))
            for r in cl.read(ws, "knowledge", schema_prefix="marl-negative")]


def _bank_claims(ws: Path) -> list[str]:
    return [str(r.get("claim"))
            for r in cl.read(ws, "knowledge",
                             schema_prefix="posterior-store")
            if not r.get("credit_kind")]


# ------------------------------------- 1. the revoke-before-retire window

def test_a_revoke_before_the_retire_never_resurrects_the_negative(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl",
          [_neg(mine, "C-gone"), _neg(mine, "C-keep")])

    out = crystallize.revoke_claim(ws, "C-gone")
    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert out == {"negatives_removed": 0, "broadcasts_removed": 0}
    assert _negative_claims(ws) == ["C-keep"]
    assert report["knowledge"]["marl-negative.jsonl"]["dropped"] == 1


def test_a_revoke_before_the_retire_never_resurrects_the_broadcast(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "posterior-store.jsonl",
          [_bank(mine, "C-gone"), _bank(mine, "C-keep")])

    crystallize.revoke_claim(ws, "C-gone")
    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert _bank_claims(ws) == ["C-keep"]
    assert report["knowledge"]["posterior-store.jsonl"]["dropped"] == 1


# --------------------------------- 2. the revocation predicate is exact

def test_the_credit_series_is_never_tombstoned(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "posterior-store.jsonl",
          [_bank(mine, "C-gone", credit_kind="step")])

    crystallize.revoke_claim(ws, "C-gone")
    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert report["knowledge"]["posterior-store.jsonl"]["dropped"] == 0
    assert [r.get("credit_kind") for r in cl.read(
        ws, "knowledge", schema_prefix="posterior-store")] == ["step"]


def test_a_foreign_workspace_row_is_never_tombstoned(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    _seed(ws / "marl-negative.jsonl", [_neg("other-workspace", "C-gone")])

    crystallize.revoke_claim(ws, "C-gone")
    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert report["knowledge"]["marl-negative.jsonl"]["dropped"] == 0
    assert _negative_claims(ws) == ["C-gone"]


# ------------------------------- 3. the drop is reported, never silent

def test_the_retire_report_counts_the_tombstoned_rows(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl",
          [_neg(mine, "C-gone"), _neg(mine, "C-keep")])

    crystallize.revoke_claim(ws, "C-gone")
    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    entry = report["knowledge"]["marl-negative.jsonl"]
    assert entry == {"status": "retired", "rows": 2, "appended": 1,
                     "dropped": 1}


def test_a_dry_run_reports_the_tombstone_and_writes_nothing(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl", [_neg(mine, "C-gone")])
    crystallize.revoke_claim(ws, "C-gone")
    before = {p.relative_to(ws).as_posix(): p.read_bytes()
              for p in ws.rglob("*") if p.is_file()}

    report = cl.migrate(ws, sources=cli.MIGRATION_SOURCES, dry_run=True)

    entry = report["knowledge"]["marl-negative.jsonl"]
    assert (entry["status"], entry["dropped"]) == ("dry-run", 1)
    after = {p.relative_to(ws).as_posix(): p.read_bytes()
             for p in ws.rglob("*") if p.is_file()}
    assert after == before


def test_the_cli_reports_the_dropped_rows(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl", [_neg(mine, "C-gone")])
    crystallize.revoke_claim(ws, "C-gone")

    rc = cli.main([str(ws), "--retire-legacy"])

    assert rc == 0
    assert "dropped=1" in capsys.readouterr().out


# -------------------------------------------- 4. one durable record

def test_the_tombstone_is_recorded_once_per_claim(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl", [_neg(mine, "C-gone")])

    crystallize.revoke_claim(ws, "C-gone")
    crystallize.revoke_claim(ws, "C-gone")

    marks = cl.read(ws, "knowledge", schema_prefix=cl.REVOCATION_SCHEMA)
    assert len(marks) == 1
    assert (marks[0]["workspace_id"], marks[0]["claim"]) == (mine, "C-gone")


def test_the_tombstone_is_a_registered_knowledge_schema(tmp_path,
                                                        monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)

    crystallize.revoke_claim(ws, "C-gone")

    assert cl.REVOCATION_SCHEMA in cl.NATIVE_SCHEMAS["knowledge"]
    assert cl.liveness(ws)[f"knowledge:{cl.REVOCATION_SCHEMA}"] == 1


# ----------------------------- 5. no record, no rewrite (fail-closed)

def test_a_failed_tombstone_append_skips_the_rewrite(tmp_path, monkeypatch):
    """A rewrite without a durable record is the window itself: when the
    tombstone cannot be written, the derived rows must survive so a
    later retry can still reconcile them."""
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    assert cl.append(ws, "knowledge", _neg(mine, "C-gone"))
    monkeypatch.setattr(cl, "append_locked",
                        lambda *_a, **_k: False)

    out = crystallize.revoke_claim(ws, "C-gone")

    assert out == {"negatives_removed": 0, "broadcasts_removed": 0}
    assert _negative_claims(ws) == ["C-gone"]


# ------------------------------ 6. idempotence and the post-retire revoke

def test_a_second_retire_changes_no_byte_after_a_tombstoned_run(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl",
          [_neg(mine, "C-gone"), _neg(mine, "C-keep")])
    crystallize.revoke_claim(ws, "C-gone")
    assert cl.migrate(ws, sources=cli.MIGRATION_SOURCES)
    before = cl.family_path(ws, "knowledge").read_bytes()

    again = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert again["knowledge"]["marl-negative.jsonl"]["status"] == "absent"
    assert cl.family_path(ws, "knowledge").read_bytes() == before


def test_a_revoke_after_the_retire_stays_family_only(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    mine = workspace_id_of(ws)
    _seed(ws / "marl-negative.jsonl",
          [_neg(mine, "C-gone"), _neg(mine, "C-keep")])
    assert cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    out = crystallize.revoke_claim(ws, "C-gone")
    again = cl.migrate(ws, sources=cli.MIGRATION_SOURCES)

    assert out["negatives_removed"] == 1
    assert _negative_claims(ws) == ["C-keep"]
    assert again["knowledge"]["marl-negative.jsonl"]["status"] == "absent"
