# -*- coding: utf-8 -*-
"""tests/test_ledger_retire_1004.py — the ledger RETIRE face is retired.

rc7 s0c legacy purge: the R4 retire face (cl.migrate + the CLI's
MIGRATION_SOURCES registry + the tombstone/dry-run/lock-span faces it
carried) is deleted — the consolidated family files have been the only
ledgers since the issue-1004 R3 schema cutover, and an un-migrated
legacy rel is workspace data to clean by hand. What remains is the
neg-pin battery:

  1. the retired faces no longer exist as attributes (migrate /
     migration_source_path / MIGRATION_SOURCES / dry_run);
  2. ``read()`` is family-only — no legacy parameter anywhere;
  3. no production source carries a removed compat name or a legacy rel
     literal (the sanctioned naming site is gone with the face);
  4. the CLI refuses every retire-shaped invocation (liveness only).
"""
from __future__ import annotations

import inspect
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests", ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import consolidated_ledger as cl  # noqa: E402

TS = "2026-12-09T00:00:00Z"

#: the legacy rel literals — forbidden in every production source (the
#: sanctioned naming site is gone with the retire face)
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
    r"|\binclude_legacy\b|\b_archive_dst\b|\barchive_dir\b"
    r"|\bMIGRATION_SOURCES\b|\bmigration_source_path\b")


def test_the_retired_faces_no_longer_exist():
    for attr in ("migrate", "migration_source_path"):
        assert not hasattr(cl, attr), \
            f"consolidated_ledger.{attr} is retired (rc7 s0c) — it is back"
    assert "dry_run" not in inspect.signature(cl.read).parameters
    assert "include_legacy" not in inspect.signature(cl.read).parameters


def test_the_read_path_is_family_only(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "runs" / "transitions.jsonl").write_text(
        '{"schema": "transition/1", "ts": "%s", "dispatch_id": "C-old"}\n'
        % TS, encoding="utf-8")
    live = {"schema": "transition/1", "ts": TS, "dispatch_id": "C-live"}
    assert cl.append(ws, "experience", live) is True
    assert cl.read(ws, "experience") == [live]


def test_no_production_source_carries_a_removed_name_or_legacy_rel():
    offenders: list[str] = []
    for base in (SCRIPTS, ROOT / "hooks"):
        for path in sorted(base.rglob("*.py")):
            if path.name == "conftest.py":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in REMOVED_NAME_RE.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                offenders.append(f"{path.relative_to(ROOT)}:{line}: "
                                 f"{match.group(0)}")
            for rel in LEGACY_RELS:
                if rel in text:
                    offenders.append(f"{path.relative_to(ROOT)}: {rel}")
    assert not offenders, (
        "production sources must not name a retired compat surface "
        "(the retire face is gone — no sanctioned naming site):\n"
        + "\n".join(offenders))


def test_the_cli_refuses_every_retire_shape(tmp_path, monkeypatch,
                                            capsys):
    monkeypatch.delenv(cl.STORE_ENV, raising=False)
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "runs" / "transitions.jsonl").write_text(
        '{"ts": "%s"}\n' % TS, encoding="utf-8")
    import pytest
    import consolidate_ledgers as cli  # noqa: PLC0415 — scripts on path

    for argv in (["--dry-run"], ["--retire-legacy"],
                 ["--retire-legacy", "--families", "experience"]):
        with pytest.raises(SystemExit) as ei:
            cli.main([str(ws), *argv])
        assert ei.value.code == 2, \
            f"retire-shaped invocation {argv} must refuse with exit 2"
        assert (ws / "runs" / "transitions.jsonl").is_file()
    # a bare invocation refuses through main's own guard (return 2)
    assert cli.main([str(ws)]) == 2
    assert (ws / "runs" / "transitions.jsonl").is_file()
    capsys.readouterr()  # the refusals print guidance; nothing else to pin
