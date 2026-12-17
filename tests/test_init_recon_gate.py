# -*- coding: utf-8 -*-
"""Tests for scripts/init_recon_gate.py — the external-prior recon
decision gate (skip / lite / deep + CTI-key WARN)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "scripts" / "init_recon_gate.py"
PLAYBOOK = ROOT / "references" / "methods" / "external-prior-recon.md"


def _load():
    spec = importlib.util.spec_from_file_location("init_recon_gate", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ws_with(base: Path, name: str, text: str) -> Path:
    ws = base / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "task_spec.yaml").write_text(text, encoding="utf-8")
    return ws


REAL_SPEC = (
    "goal_verbatim: reverse engineer the vendored libnative.so request "
    "signing routine and document the algorithm\n"
    "scope: static + dynamic analysis of the sample\n"
    "success_criteria: the signing algorithm is reproduced byte-exact\n")
BENCH_SPEC = (
    "goal_verbatim: solve this CTF challenge binary and find the flag\n"
    "scope: benchmark exercise\n")


# ---- decision matrix -------------------------------------------------------

def test_real_target_lite_with_warn(tmp_path, monkeypatch) -> None:
    gate = _load()
    ws = _ws_with(tmp_path, "ws-real", REAL_SPEC)
    for var in ("VT_API_KEY", "KUNGLAO_CTI_KEYS"):
        monkeypatch.delenv(var, raising=False)
    d = gate.decide(ws)
    assert d["decision"] == "lite"
    assert d["warns"], "missing CTI keys must produce a deploy WARN"
    assert "VT_API_KEY" in d["warns"][0]


def test_real_target_deep_when_keys_present(tmp_path, monkeypatch) -> None:
    gate = _load()
    ws = _ws_with(tmp_path, "ws-real-deep", REAL_SPEC)
    monkeypatch.setenv("VT_API_KEY", "test-key")
    d = gate.decide(ws)
    assert d["decision"] == "deep"
    assert not d["warns"]
    assert d["cti_supply"] == ["VT_API_KEY"]


def test_benchmark_target_skips_without_asking(tmp_path, monkeypatch) -> None:
    gate = _load()
    ws = _ws_with(tmp_path, "ws-bench", BENCH_SPEC)
    monkeypatch.delenv("VT_API_KEY", raising=False)
    d = gate.decide(ws)
    assert d["decision"] == "skip"
    assert not d["warns"], "skip lane never warns — fast lane, no question"


def test_test_class_in_ws_name_skips(tmp_path, monkeypatch) -> None:
    gate = _load()
    ws = _ws_with(tmp_path, "ws-benchmark-lab",
                  "goal_verbatim: analyze the vendored firmware image\n")
    monkeypatch.delenv("VT_API_KEY", raising=False)
    d = gate.decide(ws)
    assert d["decision"] == "skip", "ws name carries 'benchmark' — fast lane"


def test_missing_task_spec_is_lite_not_skip(tmp_path, monkeypatch) -> None:
    gate = _load()
    ws = tmp_path / "ws-plain"
    ws.mkdir()
    monkeypatch.delenv("VT_API_KEY", raising=False)
    d = gate.decide(ws)
    assert d["decision"] == "lite", (
        "no task_spec => not provably test-class => recon offer stands")


# ---- CLI contract ----------------------------------------------------------

def test_cli_json_and_never_blocks(tmp_path, monkeypatch) -> None:
    ws = _ws_with(tmp_path, "ws-cli", REAL_SPEC)
    monkeypatch.delenv("VT_API_KEY", raising=False)
    r = subprocess.run(
        ["uv", "run", "--frozen", "python", str(GATE), str(ws), "--json"],
        capture_output=True, text=True)
    assert r.returncode == 0, "the gate never blocks init"
    doc = json.loads(r.stdout)
    assert doc["decision"] in ("skip", "lite", "deep")


# ---- playbook contract (the method card the worker follows) ---------------

def test_playbook_exists_and_carries_noise_controls() -> None:
    assert PLAYBOOK.is_file(), "external-prior-recon playbook missing"
    text = PLAYBOOK.read_text(encoding="utf-8")
    for needle in ("corroborated", "single-source", "contested",
                   "falsifier", "echo hedge", "prior_useful",
                   "intel-noise-dominant"):
        assert needle.lower() in text.lower(), (
            f"playbook missing noise-control: {needle}")
    # B4-1 boundary: no banned CTI-agent tokens (names split here so this
    # test file itself never trips tests/test_no_cti_agents.py), no
    # file-upload face
    banned = ("cti-" + "correlator", "shodan" + "-host")
    for token in banned:
        assert token not in text, f"playbook carries banned token {token}"
    assert "NEVER leaves the machine" in text
