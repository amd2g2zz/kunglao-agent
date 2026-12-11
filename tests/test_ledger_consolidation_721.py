# -*- coding: utf-8 -*-
"""tests/test_ledger_consolidation_721.py — the 4-file ledger
consolidation (issue #721): one consolidation core — append-only, row
schema stamps, flock; the append-only migration; per-schema liveness
counters.

The card's pins:

  1. Row schema stamps in the consolidated files — `append()` refuses a
     stampless row (an unattributable row in a multi-schema file is the
     orphan-store bug class #721 exists to kill).
  2. Migration APPENDS, never rewrites — after the rows land in the
     family file (values preserved; a schema stamp is the only
     structural addition, and only where a pre-stamp row lacked it) the
     legacy rel and its ledger lock are DELETED; no runs/archive is
     created. A re-run reports the rel absent and appends nothing. The
     migration source list is EXPLICIT (the R4 CLI's MIGRATION_SOURCES
     registry — the Issue 1004 R3 schema cutover deleted the in-core
     compat window, so no dual-read pins remain: the family read is the
     ONE read; the R4 suite pins the retire semantics in
     test_ledger_retire_1004).
  3. Per-schema liveness counters are visible — every registered schema
     reports a count (a dead schema reads 0, never silently absent).

The knowledge family rides the guarded cross-task root
(strategy_store.store_root — KUNGLAO_POSTERIOR_STORE override), pinned
here so the two resolvers can never drift.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, SCRIPTS.parent / "tests", ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import consolidated_ledger as cl  # noqa: E402

TS = "2026-10-16T00:00:00Z"

#: the migration source list — single-sourced from the R4 CLI surface
#: (the issue-1004 R3 schema cutover moved the registry there)
import consolidate_ledgers as _cli  # noqa: E402
SOURCES = _cli.MIGRATION_SOURCES


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _lines(p: Path) -> list[dict]:
    return [json.loads(ln) for ln in p.read_text("utf-8").splitlines()
            if ln.strip()]


# ---------------------------------------------------- pin 1: row stamps

def test_consolidated_files_carry_row_schema_stamps(tmp_path):
    ws = _ws(tmp_path)
    row = {"schema": "step-record/1", "ts": TS, "session_id": "s1",
           "tool": "Bash"}
    assert cl.append(ws, "experience", row) is True
    p = ws / "runs" / "experience.jsonl"
    assert p.is_file()
    assert _lines(p) == [row]
    # the flock guard rides the house lock-file pattern
    assert (ws / "runs" / ".experience.lock").exists()
    # a stampless row is REFUSED — the file stays attributable
    before = p.read_text("utf-8")
    assert cl.append(ws, "experience", {"ts": TS,
                                        "dispatch_id": "C-1"}) is False
    assert p.read_text("utf-8") == before
    # an unknown family is refused (ONE warn, never a raise)
    assert cl.append(ws, "nope", row) is False
    # a non-dict is refused
    assert cl.append(ws, "experience", ["schema"]) is False


def test_appends_stay_well_formed_under_concurrency(tmp_path):
    ws = _ws(tmp_path)
    n_threads, per_thread = 4, 10

    def _writer(t: int):
        for i in range(per_thread):
            assert cl.append(ws, "experience", {
                "schema": "step-record/1", "ts": TS,
                "session_id": f"s{t}", "tool": f"t{i}"}) is True

    threads = [threading.Thread(target=_writer, args=(t,))
               for t in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    rows = _lines(ws / "runs" / "experience.jsonl")
    assert len(rows) == n_threads * per_thread  # no torn/merged lines
    assert all(r["schema"] == "step-record/1" for r in rows)


# ------------------------------------------- pin 2: append-only migration

def test_migration_appends_then_deletes_the_legacy_rels(tmp_path,
                                                        monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    runs = ws / "runs"
    obs = {"schema": "q-cell-obs/1", "ts": TS, "source": "settlement",
           "signature_hash": "sig", "method_family": "web-re",
           "claim": "C-1", "credit": 1.0}
    step = {"schema": "step-record/1", "ts": TS, "session_id": "s1",
            "tool": "Bash"}
    ev = {"schema": "evidence-item/1", "ts": TS, "id": "e1",
          "kind": "confirm"}
    (runs / "transitions.jsonl").write_text(
        json.dumps({"ts": TS, "dispatch_id": "C-1", "r_incr": 0.5}) + "\n"
        + json.dumps({"ts": TS, "dispatch_id": "C-2", "r_incr": -1.0})
        + "\n", "utf-8")
    (runs / "q-cell-log.jsonl").write_text(json.dumps(obs) + "\n", "utf-8")
    (runs / "step-ledger.jsonl").write_text(json.dumps(step) + "\n",
                                            "utf-8")
    (runs / "evidence-credit.jsonl").write_text(json.dumps(ev) + "\n",
                                                "utf-8")
    for name in ("transitions", "q-cell-log", "step-ledger",
                 "evidence-credit"):
        (runs / f".{name}.lock").write_text("", "utf-8")

    report = cl.migrate(ws, sources=SOURCES)
    # the legacy rels and their locks are DELETED — never archived
    for name in ("transitions.jsonl", "q-cell-log.jsonl",
                 "step-ledger.jsonl", "evidence-credit.jsonl"):
        assert not (runs / name).exists(), name
    for name in ("transitions", "q-cell-log", "step-ledger",
                 "evidence-credit"):
        assert not (runs / f".{name}.lock").exists(), name
    assert not (runs / "archive").exists()
    # every historical row survives; intra-schema order preserved; the
    # missing stamp is the ONLY structural addition
    rows = _lines(runs / "experience.jsonl")
    assert rows == [
        {"ts": TS, "dispatch_id": "C-1", "r_incr": 0.5,
         "schema": "transition/1"},
        {"ts": TS, "dispatch_id": "C-2", "r_incr": -1.0,
         "schema": "transition/1"},
        obs, step, ev,
    ]
    assert report["experience"]["runs/transitions.jsonl"]["appended"] == 2
    assert report["experience"]["runs/transitions.jsonl"]["status"] \
        == "retired"

    # a re-run appends NOTHING (idempotent — never a duplicated history)
    again = cl.migrate(ws, sources=SOURCES)
    assert _lines(runs / "experience.jsonl") == rows
    assert again["experience"]["runs/transitions.jsonl"]["status"] \
        == "absent"

    # dry-run writes nothing at all
    dry_ws = _ws(tmp_path / "d")
    (dry_ws / "runs" / "transitions.jsonl").write_text(
        json.dumps({"ts": TS, "dispatch_id": "C-9"}) + "\n", "utf-8")
    dry = cl.migrate(dry_ws, sources=SOURCES, dry_run=True)
    assert dry["experience"]["runs/transitions.jsonl"]["status"] \
        == "dry-run"
    assert not (dry_ws / "runs" / "experience.jsonl").exists()
    assert (dry_ws / "runs" / "transitions.jsonl").is_file()


def test_migration_never_guesses_a_second_schema_stamp(tmp_path,
                                                       monkeypatch):
    """A rel with TWO registered stamps (step-ledger: step-record/1+2)
    copying an unstamped row must NOT invent a stamp — verbatim copy."""
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    (ws / "runs" / "step-ledger.jsonl").write_text(
        json.dumps({"ts": TS, "session_id": "s1"}) + "\n", "utf-8")
    cl.migrate(ws, sources=SOURCES)
    assert not (ws / "runs" / "step-ledger.jsonl").exists()
    rows = _lines(ws / "runs" / "experience.jsonl")
    assert rows == [{"ts": TS, "session_id": "s1"}]  # verbatim, no guess


def test_per_schema_liveness_counters_visible(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    live = cl.liveness(ws)
    # every registered experience schema is visible; the dead ones read 0
    for stamp in ("transition/1", "q-cell-obs/1", "step-record/1",
                  "step-record/2", "evidence-item/1",
                  "credit-amendment/1"):
        assert live[f"experience:{stamp}"] == 0
    assert cl.append(ws, "experience",
                     {"schema": "step-record/2", "ts": TS}) is True
    assert cl.append(ws, "experience",
                     {"schema": "step-record/2", "ts": TS}) is True
    # a foreign stamp still shows (attribution beats the registry)
    assert cl.append(ws, "experience",
                     {"schema": "claim-ref/9", "ts": TS}) is True
    live = cl.liveness(ws)
    assert live["experience:step-record/2"] == 2
    assert live["experience:step-record/1"] == 0  # dead schema = alarm
    assert live["experience:claim-ref/9"] == 1
    # a legacy rel on disk adds no bucket (the schema cutover deleted
    # the compat window — issue-1004 R3; the retired file's rows are
    # invisible to every live read)
    (ws / "runs" / "transitions.jsonl").write_text(
        json.dumps({"ts": TS}) + "\n", "utf-8")
    assert "experience:(no-schema)" not in cl.liveness(ws)


def test_append_refuses_unserializable_and_malformed_stamps(tmp_path):
    """Review hardening (t5-721-core F1/F3): a non-serializable row and
    a non-string / unstripped / blank stamp are REFUSED — ONE warn,
    never a raise, never a half-write."""
    ws = _ws(tmp_path)
    p = ws / "runs" / "experience.jsonl"
    assert cl.append(ws, "experience",
                     {"schema": "step-record/1", "ts": TS,
                      "reads": {TS}}) is False          # a set is not JSON
    assert cl.append(ws, "experience", {"schema": 123, "ts": TS}) is False
    assert cl.append(ws, "experience",
                     {"schema": " s/1 ", "ts": TS}) is False
    assert cl.append(ws, "experience", {"schema": "  ", "ts": TS}) is False
    assert not p.exists()                                 # no half-write


def test_read_unknown_family_fails_open(tmp_path):
    """F2 symmetry: append() refuses an unknown family gracefully — read()
    must too (no KeyError escapes into a consumer)."""
    ws = _ws(tmp_path)
    assert cl.read(ws, "nope") == []


def test_read_accepts_a_tuple_of_prefixes(tmp_path):
    ws = _ws(tmp_path)
    assert cl.append(ws, "experience",
                     {"schema": "step-record/1", "ts": TS}) is True
    assert cl.append(ws, "experience",
                     {"schema": "evidence-item/1", "ts": TS}) is True
    assert cl.append(ws, "experience",
                     {"schema": "q-cell-obs/1", "ts": TS}) is True
    got = cl.read(ws, "experience",
                  schema_prefix=("step-record", "evidence-item"))
    assert sorted(r["schema"] for r in got) == ["evidence-item/1",
                                                "step-record/1"]


# ------------------------------------------------------- the migration CLI

def test_cli_retires_reports_and_reads_liveness(tmp_path, monkeypatch,
                                                capsys):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    (ws / "runs" / "transitions.jsonl").write_text(
        json.dumps({"ts": TS, "dispatch_id": "C-1"}) + "\n", "utf-8")
    import consolidate_ledgers as cli  # noqa: PLC0415 — scripts on path

    # a bare invocation is refused — the retire is destructive
    assert cli.main([str(ws)]) == 2
    assert (ws / "runs" / "transitions.jsonl").is_file()
    # dry-run writes nothing
    assert cli.main([str(ws), "--dry-run"]) == 0
    assert (ws / "runs" / "transitions.jsonl").is_file()
    assert "dry-run" in capsys.readouterr().out
    # the real retire appends + verifies + deletes; never an archive
    assert cli.main([str(ws), "--retire-legacy"]) == 0
    assert not (ws / "runs" / "transitions.jsonl").exists()
    assert not (ws / "runs" / "archive").exists()
    assert "retired" in capsys.readouterr().out
    # liveness: the migrated row is visible under its stamp, and a dead
    # registered schema still reports 0 (the alarm, never silence)
    assert cli.main([str(ws), "--liveness"]) == 0
    out = capsys.readouterr().out
    assert "experience:transition/1\t1" in out
    assert "experience:step-record/1\t0" in out
    # bad args: missing workspace / unknown family
    assert cli.main([str(tmp_path / "nope")]) == 2
    assert cli.main([str(ws), "--retire-legacy",
                     "--families", "bogus"]) == 2


def test_knowledge_family_rides_the_workspace_store_root(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = tmp_path / "ws"
    p = cl.family_path(ws, "knowledge")
    assert p == ws / "runs" / "posterior" / "knowledge-store.jsonl"
    from rlvr import strategy_store as ss  # noqa: PLC0415 — the pin
    assert p == ss.store_root(ws) / "knowledge-store.jsonl"
