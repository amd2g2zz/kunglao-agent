# -*- coding: utf-8 -*-
"""Contract tests for the local hygiene battery gate.

The battery composes the repo-owned lint gates the CI lint-hygiene job
runs. Fixtures are built in tmp trees; the offending shapes live only in
string payloads, so this file's own comments and docstrings stay clean
for the formal-content lints.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEVKIT = ROOT / "devkit"
if str(DEVKIT) not in sys.path:
    sys.path.insert(0, str(DEVKIT))

import hygiene_battery as hb  # noqa: E402

CI_WORKFLOW = ROOT / ".github" / "workflows" / "release-check.yml"

# Payload sources: inert string literals for the scan under test, and the
# exact shapes the issue reports escaping to CI.
_TRACKER_DOCSTRING = '"""Probe helper.\n\nWording follows the tracker entry #451.\n"""\n'
_SILENT_HANDLER = "try:\n    value = compute()\nexcept ValueError:\n    pass\n"


def _write_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _write_ledger(root: Path, rel: str, schema: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"schema": schema, "files": {}},
                                   sort_keys=False), encoding="utf-8")


# --------------------------------------------------------- RED fixtures

def test_tracker_ref_in_new_docstring_fails_battery(tmp_path: Path,
                                                    capsys) -> None:
    _write_tree(tmp_path, {"tests/test_probe.py": _TRACKER_DOCSTRING})
    _write_ledger(tmp_path, "scripts/hygiene_baseline.yaml",
                  "comment-hygiene-baseline/1")

    rc = hb.run_battery(ROOT, scan_root=tmp_path,
                        checks=("comment_hygiene",))

    output = capsys.readouterr()
    text = output.out + output.err
    assert rc == 1, text
    assert "comment-hygiene:" in text
    assert "unbaselined: tests/test_probe.py" in text


def test_new_silent_handler_fails_battery(tmp_path: Path, capsys) -> None:
    _write_tree(tmp_path, {"scripts/probe.py": _SILENT_HANDLER})
    _write_ledger(tmp_path, "scripts/silent_except_baseline.yaml",
                  "silent-except-baseline/1")

    rc = hb.run_battery(ROOT, scan_root=tmp_path, checks=("silent_except",))

    output = capsys.readouterr()
    text = output.out + output.err
    assert rc == 1, text
    assert "silent-except:" in text
    assert "unbaselined: scripts/probe.py" in text


# ----------------------------------------------------------- green path

def test_battery_passes_on_current_tree(capsys) -> None:
    rc = hb.run_battery(ROOT)

    output = capsys.readouterr()
    text = output.out + output.err
    assert rc == 0, text
    for name in hb.check_names():
        assert f"[ok] {name}" in text, f"{name} did not report a pass"


# --------------------------------------------------------- fail closed

def test_missing_check_script_fails_closed(tmp_path: Path, capsys) -> None:
    (tmp_path / "scripts").mkdir()

    rc = hb.run_battery(tmp_path, checks=("comment_hygiene",))

    output = capsys.readouterr()
    text = output.out + output.err
    assert rc == 1, text
    assert "[fail] comment_hygiene" in text


# ------------------------------------------------------ CI/local parity

_PY_STEP = re.compile(r"uv run python (\S+\.py)")
_RUFF_STEP = re.compile(r"uv run ruff check\s+(.+)")


def _ci_lint_commands() -> list[tuple[str, str]]:
    doc = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    commands: list[tuple[str, str]] = []
    for step in doc["jobs"]["lint-hygiene"]["steps"]:
        for line in (step.get("run") or "").splitlines():
            py = _PY_STEP.search(line)
            ruff = _RUFF_STEP.search(line)
            if py:
                commands.append(("python", py.group(1)))
            elif ruff:
                commands.append(("ruff", ruff.group(1).strip()))
    return commands


def test_every_ci_lint_step_has_a_battery_check() -> None:
    commands = _ci_lint_commands()
    discovered = {cmd for _kind, cmd in commands}
    # Anchor: the two gates whose absence from the battery is reported.
    assert "scripts/comment_hygiene_lint.py" in discovered
    assert "scripts/silent_except_lint.py" in discovered

    battery_argvs = [check.argv(ROOT, ROOT) for check in hb.CHECKS]
    uncovered: list[str] = []
    for kind, cmd in commands:
        if kind == "ruff":
            covered = any("ruff" in argv and "check" in argv
                          for argv in battery_argvs)
        else:
            script = str(ROOT / cmd)
            covered = any(script in argv for argv in battery_argvs)
        if not covered:
            uncovered.append(cmd)

    assert not uncovered, (
        "CI lint-hygiene commands with no battery check: "
        f"{sorted(uncovered)}")
