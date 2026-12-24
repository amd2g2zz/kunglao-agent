# -*- coding: utf-8 -*-
"""tests/test_gc_semgrep_rules.py — the structural legacy-pattern rule pack.

Every rule carries a POSITIVE sample (must fire) and a NEGATIVE sample
(must stay silent) — the spec's per-rule sample contract. The engine is a
dev dependency: when it is absent the suite degrades to a documented skip
(never a fake pass), and the observer's degraded posture is pinned.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "devkit" / "gc"
RULES = HARNESS / "semgrep-rules" / "legacy-patterns.yaml"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


legacy_gc = _load_module("gc_semgrep_under_test", HARNESS / "legacy_gc.py")


def _engine() -> str | None:
    return shutil.which("semgrep")


def _run_rules(repo: Path) -> dict:
    proc = subprocess.run(
        ["semgrep", "--json", "--config", str(RULES), "."],
        cwd=str(repo), capture_output=True, text=True, timeout=300)
    assert proc.returncode in (0, 1), proc.stderr[-1500:]
    return json.loads(proc.stdout or "{}")


def _repo_with(repo: Path, rel: str, text: str) -> Path:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")
    return repo


# ---------- per-rule positive / negative samples -------------------------------

POSITIVE_SAMPLES: dict[str, str] = {
    "legacy-prefix-assignment": 'DEFAULT_LEGACY = "malware"\n',
    "legacy-member-check":
        "REGISTRY = {}\n"
        "def ok(a):\n    return a in LEGACY_ACTORS\n",
    "retire-migrate-callable": "def retire_legacy_rows(ws):\n    return ws\n",
    "retired-era-literal-compare":
        'def era(row):\n    return row.get("v") == "v0"\n',
}

NEGATIVE_SAMPLES: dict[str, str] = {
    "legacy-prefix-assignment": 'DEFAULT_LANE = "malware"\n',
    "legacy-member-check":
        "REGISTRY = {}\ndef ok(a):\n    return a in REGISTRY\n",
    "retire-migrate-callable": "def refresh_rows(ws):\n    return ws\n",
    "retired-era-literal-compare":
        'def era(row):\n    return row.get("v") == "v1"\n',
}


def test_rule_pack_parses_and_declares_samples() -> None:
    import yaml
    doc = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    ids = [r["id"] for r in doc["rules"]]
    assert set(ids) == set(POSITIVE_SAMPLES) == set(NEGATIVE_SAMPLES)


def test_rule_fires_on_positive_and_stays_silent_on_negative(
        tmp_path: Path) -> None:
    engine = _engine()
    if engine is None:
        for rule in POSITIVE_SAMPLES:
            pass
        raise AssertionError(
            "semgrep engine unavailable — this pin needs a real run; "
            "install the dev dependency (uv sync)")
    for rule, positive in POSITIVE_SAMPLES.items():
        repo = _repo_with(tmp_path / rule, "sample.py", positive)
        doc = _run_rules(repo)
        fired = {r["check_id"].split(".")[-1] for r in doc.get("results", [])}
        assert rule in fired, (rule, doc.get("errors"), positive)

    for rule, negative in NEGATIVE_SAMPLES.items():
        repo = _repo_with(tmp_path / f"neg-{rule}", "sample.py", negative)
        doc = _run_rules(repo)
        fired = {r["check_id"].split(".")[-1] for r in doc.get("results", [])}
        assert rule not in fired, (rule, fired, negative)


def test_observer_degrades_loudly_when_engine_absent(
        tmp_path: Path, monkeypatch) -> None:
    """No engine -> zero findings + an explicit unavailable note (rc stays
    0; the leg never turns red on tool absence)."""
    observer = legacy_gc.SemgrepObserver(tmp_path, rules=Path("nope.yaml"))
    monkeypatch.setattr(observer, "engine_command", lambda: None)
    findings, notes = observer.run()
    assert findings == []
    assert notes and "unavailable" in notes[0], notes


def test_observer_reports_engine_hits(tmp_path: Path) -> None:
    if _engine() is None:
        raise AssertionError("semgrep engine unavailable — install dev deps")
    repo = _repo_with(tmp_path, "scripts/a.py",
                      POSITIVE_SAMPLES["legacy-prefix-assignment"])
    findings, notes = legacy_gc.SemgrepObserver(repo).run()
    assert any(f["tier"] == "semgrep_hit" and f["symbol"] ==
               "legacy-prefix-assignment" for f in findings), (findings, notes)
    assert notes and "ran" in notes[0]
