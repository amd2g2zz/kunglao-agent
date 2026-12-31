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
     face is RETIRED (rc7 s0c legacy purge): the family files have been
     the only ledgers since the issue-1004 R3 schema cutover — no dual
     read, no migrate, no archive; the retired-face neg-pins live in
     test_ledger_retire_1004.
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


# ------------------------------------------------- the liveness CLI face

def test_cli_liveness_reads_and_the_retire_face_refuses(tmp_path,
                                                        monkeypatch,
                                                        capsys):
    """rc7 s0c: the retire face is gone — the CLI is the liveness
    readout only; a bare or retire-shaped invocation refuses (exit 2)
    without touching any file."""
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = _ws(tmp_path)
    (ws / "runs" / "transitions.jsonl").write_text(
        json.dumps({"ts": TS, "dispatch_id": "C-1"}) + "\n", "utf-8")
    import consolidate_ledgers as cli  # noqa: PLC0415 — scripts on path

    # a bare invocation refuses — there is no migrate face to arm
    assert cli.main([str(ws)]) == 2
    assert (ws / "runs" / "transitions.jsonl").is_file()
    # the retired flags refuse at the parser (SystemExit 2)
    import pytest
    for flag in ("--dry-run", "--retire-legacy"):
        with pytest.raises(SystemExit) as ei:
            cli.main([str(ws), flag])
        assert ei.value.code == 2
    assert not (ws / "runs" / "experience.jsonl").exists()
    assert (ws / "runs" / "transitions.jsonl").is_file()
    # liveness: dead registered schemas report 0 (the alarm, never
    # silence), an unregistered legacy rel adds no bucket
    assert cli.main([str(ws), "--liveness"]) == 0
    out = capsys.readouterr().out
    assert "experience:transition/1\t0" in out
    assert "experience:step-record/1\t0" in out
    # bad args: missing workspace
    assert cli.main([str(tmp_path / "nope")]) == 2


def test_knowledge_family_rides_the_workspace_store_root(
        tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = tmp_path / "ws"
    p = cl.family_path(ws, "knowledge")
    assert p == ws / "runs" / "posterior" / "knowledge-store.jsonl"
    # the store face that survived the strategy-store retirement is the
    # posterior bank — one substrate, one path: a row the bank appends
    # lands exactly on the knowledge family file
    from rlvr import posterior_bank as pb

    bank = pb.PosteriorBank(ws)
    out = bank.append_store_row(method_family="static-decompile",
                                status="ROUND_CREDIT", credit=0.5,
                                arm_key="static-decompile|facts_snapshot|"
                                        "none|0")
    assert out["appended"] is True
    rows = [r for r in cl.read(ws, "knowledge",
                               schema_prefix="posterior-store")]
    assert len(rows) == 1
    assert rows[0]["method_family"] == "static-decompile"
    assert "credit_kind" not in rows[0]  # bank rows are store knowledge
    # ...and the bank read returns exactly that population (the
    # credit-series rows are the only exclusion)
    assert [r["method_family"] for r in bank.load_rows()] \
        == ["static-decompile"]
