#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env_doc.py — the generated env reference doc (single source: the
runtime-switch registry).

The registry (scripts/runtime_switches.py) is the ONE place that
declares a switch's name, type, default, owning face, safety direction
and doc. This generator renders it into docs/env-switches.md so a human
never has to read the registry to learn a dial's semantics, default,
owning face, or safety direction — the fix for "a var nobody can see
steering the run" (#1274): the reference doc is GENERATED, never
hand-edited (the file banner says so; a hand edit dies on the next
regen and the CI pin goes red first).

CI pin: tests/test_env_governance_1274.py re-renders and byte-compares
against the committed doc — a registry change without a doc regen is a
red test, so the doc cannot rot.

CLI:
  uv run python devkit/env_doc.py --check   # exit 0 current / 1 stale
  uv run python devkit/env_doc.py --write   # regenerate docs/env-switches.md

The generator is stdlib-only at import time; it imports the registry by
path so the devkit face stays import-light.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "docs" / "env-switches.md"
REGISTRY_REL = "scripts/runtime_switches.py"

#: direction -> human header (registry DIRECTIONS order)
_SECTION_ORDER = ("supply", "protection", "learning", "ops")
_SECTION_HEADERS = {
    "supply": ("supply — knowledge/context supply faces",
               "silence defaults ON: a missing supply face silently "
               "starves every rollout"),
    "protection": ("protection — guards and bounds",
                   "silence defaults ON: a missing guard is the failure "
                   "it exists to prevent"),
    "learning": ("learning — learning-state and ablation faces",
                 "silence defaults OFF: an arm that forgets to declare a "
                 "learning switch would silently learn (or silently "
                 "ablate) and contaminate every comparison read"),
    "ops": ("ops — timeouts, paths, host configuration",
            "no polarity rule; the default is documented per switch"),
}

_BANNER = """<!--
GENERATED FILE — do not edit.
Source: {registry} (the runtime-switch registry, the single source of
truth). Regenerate with:
  uv run python devkit/env_doc.py --write
A registry change without a doc regen is a red test
(tests/test_env_governance_1274.py, the doc <-> registry CI pin).
-->
# Environment variable reference

Every declared runtime switch with its semantics, default, owning face
and safety direction. Effective values may be steered per run; the
`kunglao-status` panel and the loop startup line print the switches a
run actually steers (the active-overrides face). Raw reads outside the
registry are allowlisted below; anything else fails closed.
"""


class EnvDocGenerator:
    """Renders the generated env reference doc from the registry."""

    def __init__(self) -> None:
        sys.path.insert(0, str(ROOT / "scripts"))
        import runtime_switches  # noqa: PLC0415 — path-relative import
        self._rs = runtime_switches
        self._registry = runtime_switches.EnvRegistry()

    def render(self) -> str:
        """Deterministic markdown: registry declaration order (grouped
        by direction), fixed column set, no timestamps."""
        switches = self._registry.switches()
        out = [_BANNER.format(registry=REGISTRY_REL)]
        allow = self._registry.allowlisted()
        n_host = sum(1 for s in switches.values() if s.host_fact)
        out.append(f"Declared switches: {len(switches)} "
                   f"({n_host} host environment facts, "
                   f"{len(allow)} raw-read allowlist names).\n")
        grouped = self._registry.by_direction()
        for direction in _SECTION_ORDER:
            rows = [s for s in grouped[direction] if not s.host_fact]
            if not rows:
                continue
            header, polarity = _SECTION_HEADERS[direction]
            out.append(f"## {header}\n")
            out.append(polarity + "\n")
            out.append("| Name | Type | Default | Declared | Owner | Semantics |")
            out.append("|---|---|---|---|---|---|")
            for switch in rows:
                out.append(
                    f"| `{switch.name}` | {switch.type} | "
                    f"`{self._fmt(switch.default)}` | {switch.declared} | "
                    f"`{switch.owner}` | {self._fmt(switch.doc)} |")
            out.append("")
        host_rows = [s for s in switches.values() if s.host_fact]
        if host_rows:
            out.append("## Host environment facts\n")
            out.append("Declared so the raw-read scanner can prove the "
                       "name is declared; the code MIRRORS the host "
                       "environment through them — they are not operator "
                       "steering dials and the overrides observer never "
                       "lists them.\n")
            out.append("| Name | Type | Owner | Semantics |")
            out.append("|---|---|---|---|")
            for switch in host_rows:
                out.append(
                    f"| `{switch.name}` | {switch.type} | "
                    f"`{switch.owner}` | {self._fmt(switch.doc)} |")
            out.append("")
        out.append("## Raw-read allowlist\n")
        out.append("Environment snapshots deliberately not routed through "
                   "the registry; each call site owns its fallback "
                   "semantics.\n")
        out.append("| Name | Call sites | Reason |")
        out.append("|---|---|---|")
        for name in sorted(allow):
            spec = self._rs.SWITCHES[name]
            sites = ", ".join(f"`{s}`" for s in sorted(allow[name]))
            out.append(f"| `{name}` | {sites} | {self._fmt(spec.doc)} |")
        out.append("")
        return "\n".join(out) + "\n"

    @staticmethod
    def _fmt(value) -> str:
        text = str(value)
        return text.replace("|", "\\|").replace("\n", " ")

    def is_current(self) -> bool:
        """True when the committed doc byte-matches the render."""
        if not DOC_PATH.is_file():
            return False
        return self.render() == DOC_PATH.read_text(encoding="utf-8")

    def write(self) -> Path:
        """Regenerate the committed doc (atomic replace)."""
        text = self.render()
        DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DOC_PATH.with_name(DOC_PATH.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(DOC_PATH)
        return DOC_PATH


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="regenerate/check the generated env reference doc "
                    "(source: scripts/runtime_switches.py)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true",
                   help="regenerate docs/env-switches.md")
    g.add_argument("--check", action="store_true",
                   help="exit 0 when the committed doc is byte-current, 1 "
                        "when stale")
    args = ap.parse_args(argv)
    generator = EnvDocGenerator()
    if args.write:
        print(f"env_doc: wrote {generator.write()}")
        return 0
    if generator.is_current():
        print("env_doc: docs/env-switches.md is byte-current")
        return 0
    print("env_doc: docs/env-switches.md is STALE — run "
          "uv run python devkit/env_doc.py --write", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
