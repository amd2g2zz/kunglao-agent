#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CI YAML lint — repo-owned so CI breakage reproduces locally (issue #147 P0).

Parses .github/workflows/*.yml with yaml.safe_load and prints any parse
error with line context. Exit 0 = all parse; 1 = at least one broken.
Also asserts the release workflow's quality_gates gate ids exist in the
GATES registry.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

from _hooks_path import load_module_by_path  # #863 Family B: loader delegation (#671 authority)

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def check_quality_gate_ids(wf: Path | None = None) -> bool:
    """#563: every gate id the release workflow names must exist in the
    quality_gates GATES registry — stale numbering fails loudly."""
    import re
    wf = Path(wf) if wf is not None else WORKFLOWS / "release-check.yml"
    qg = load_module_by_path(
        "qg", Path(__file__).resolve().parent.parent / "devkit" / "quality_gates.py")
    registry = set(qg.GATES)
    text = wf.read_text(encoding="utf-8") if wf.exists() else ""
    cited = {int(n) for n in re.findall(r"quality_gates\.py\s+((?:\d+\s*)+)", text)
             for n in n.split()} if text else set()
    missing = cited - registry
    if missing:
        print(f"SELF-FAIL: workflow cites gate ids {sorted(missing)} not in GATES "
              f"{sorted(registry)} (stale numbering)")
        return False
    return True


def main() -> int:
    broken = False
    for p in sorted(WORKFLOWS.glob("*.yml")):
        text = p.read_text(encoding="utf-8")
        try:
            yaml.safe_load(text)
        except yaml.YAMLError as exc:
            broken = True
            mark = getattr(exc, "problem_mark", None)
            line = mark.line + 1 if mark else "?"
            print(f"YAML BROKEN: {p} line {line}: {exc}", file=sys.stderr)
    if not check_quality_gate_ids():
        broken = True
    return 1 if broken else 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
