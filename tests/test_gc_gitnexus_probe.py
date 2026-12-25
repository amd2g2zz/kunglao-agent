# -*- coding: utf-8 -*-
"""tests/test_gc_gitnexus_probe.py — the GitNexus caller-probe adapter.

Pins the context_probe verdict parsing: the CLI answers in JSON
(`{"status": "found", "incoming": {...}}`) and the verdict must come
from the incoming-edge face, not from "output looks non-empty". The
pre-rc7-s0c client read any found symbol as a witness — 152/152 false
keeps on the s0c triage (every dead symbol reported "witness").
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "devkit" / "gc"))

from gitnexus_client import GitNexusClient  # noqa: E402


def _client_with_output(monkeypatch, out: str, rc: int = 0) -> GitNexusClient:
    c = GitNexusClient(ROOT)
    monkeypatch.setattr(GitNexusClient, "runner_present",
                        lambda self: True, raising=True)

    class _Proc:
        returncode = rc
        stdout = out

    def _run(*a, **k):
        return _Proc()

    import subprocess
    monkeypatch.setattr(subprocess, "run", _run, raising=True)
    return c


def test_empty_incoming_json_is_zero_incoming(monkeypatch) -> None:
    out = ('{"status": "found", "incoming": {}, '
           '"outgoing": {"calls": [{"uid": "x"}]}}')
    c = _client_with_output(monkeypatch, out)
    assert c.context_probe("anything") == ("zero-incoming", "")


def test_nonempty_incoming_json_is_witness(monkeypatch) -> None:
    out = ('{"status": "found", "incoming": {"calls": '
           '[{"uid": "caller:1"}]}}')
    c = _client_with_output(monkeypatch, out)
    assert c.context_probe("anything") == ("witness", "")


def test_not_found_is_zero_incoming(monkeypatch) -> None:
    c = _client_with_output(monkeypatch, "no results for symbol x")
    assert c.context_probe("x") == ("zero-incoming", "")


def test_broken_cli_is_unavailable(monkeypatch) -> None:
    c = _client_with_output(monkeypatch, "", rc=1)
    assert c.context_probe("x") == ("unavailable", "")


def test_empty_output_is_zero_incoming(monkeypatch) -> None:
    c = _client_with_output(monkeypatch, "  ")
    assert c.context_probe("x") == ("zero-incoming", "")
