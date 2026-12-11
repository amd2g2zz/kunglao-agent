#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill_create.py — the in-chain skill authoring face.

Stages ONE candidate procedure skill from a SKILL.md source into
``<workspace>/.claude/skill-staging/<name>/``. Validation runs before any
directory exists: parseable YAML frontmatter, a name matching the
requested token, a non-empty description, and an executable cue
(``cue.check`` plus a positive ``cue.timeout``).

Staging is the ONLY write home. The active tree
(``<workspace>/.claude/skills/``) is never touched here: a candidate is
invisible to the loader until the settle pass's evidence-gated promotion
admits it. A candidate touching a gate, tool, credential or harness
surface declares ``sensitive`` in its frontmatter (or names the category
in its description/scope/tags) and is held until an ``owner_approval``
reference rides the same frontmatter.

Usage:
  python skill_create.py <workspace> <name> --from <SKILL.md>
  python skill_create.py <workspace> <name> --content '<SKILL.md text>'
  ... [--json]

Exit codes: 0 staged / 2 refused (reason on stderr).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rlvr import skill_store as store


def create(ws, name, skill_md: str, *, source: str = "") -> dict:
    """Validate then stage one candidate. Returns the store's created
    dict plus the source label, or a refusal naming the first failed
    check."""
    validation = store.validate_skill_md(name, skill_md)
    if not validation["ok"]:
        return {"created": False, "reason": validation["reason"],
                "skill": str(name), "source": source}
    try:
        result = store.create_candidate(ws, name, skill_md)
    except (ValueError, FileExistsError, OSError) as exc:
        return {"created": False, "reason": f"{type(exc).__name__}: {exc}",
                "skill": str(name), "source": source}
    return {**result, "source": source}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage a candidate skill under .claude/skill-staging")
    parser.add_argument("workspace")
    parser.add_argument("name")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--from", dest="from_path", metavar="SKILL_MD",
                        help="path to the candidate SKILL.md")
    source.add_argument("--content", help="inline SKILL.md text")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    ws = Path(args.workspace)
    if not ws.is_dir():
        print(f"skill_create: workspace is not a directory: {ws}",
              file=sys.stderr)
        return 2
    if args.from_path is not None:
        try:
            skill_md = Path(args.from_path).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"skill_create: cannot read {args.from_path}: {exc}",
                  file=sys.stderr)
            return 2
        source_label = str(args.from_path)
    else:
        skill_md = args.content
        source_label = "inline"

    result = create(ws, args.name, skill_md, source=source_label)
    if args.json:
        print(json.dumps(result, sort_keys=True))
    if not result.get("created"):
        print(f"skill_create: refused — {result.get('reason')}",
              file=sys.stderr)
        return 2
    if not args.json:
        print(f"staged {result['skill']} at {result['path']} "
              f"(staging only; promotion is evidence-gated)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
