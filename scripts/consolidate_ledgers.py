#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""consolidate_ledgers.py — the per-schema ledger liveness readout.

Issue #721 consolidates the 12+ JSONL ledgers into 4 by lifecycle
(runs/experience.jsonl, runs/settlement.jsonl, runs/telemetry.jsonl —
and knowledge-store.jsonl under the workspace's own store root). Since
the schema cutover every family's writers live on the consolidated
files, so this CLI is the per-schema liveness readout:

    python scripts/consolidate_ledgers.py <ws> --liveness  # per-schema counts

The one-time RETIRE face (--retire-legacy: append + verify + delete the
pre-consolidation rels via the migrate core and its source registry) is
retired (rc7 s0c legacy purge): the family files have been the only ledgers
since the R3 schema cutover, and an un-migrated legacy rel is workspace
data to clean by hand.

Exit: 0 ok; 2 bad args.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rlvr import consolidated_ledger as cl  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="consolidate_ledgers.py",
        description="the per-schema ledger liveness readout")
    ap.add_argument("workspace", help="the analysis workspace root")
    ap.add_argument("--liveness", action="store_true",
                    help="print per-schema row counts (family:schema) and "
                         "exit — includes registered-but-dead schemas at 0")
    ap.add_argument("--json", dest="json_out", default=None,
                    help="also write the liveness counts here")
    args = ap.parse_args(argv)

    ws = Path(args.workspace)
    if not ws.is_dir():
        print(f"error: workspace not found: {ws}", file=sys.stderr)
        return 2

    if not args.liveness:
        print("error: pass --liveness (the ledger retire face is retired "
              "— the family files are the only ledgers; an un-migrated "
              "legacy rel is workspace data to clean by hand)",
              file=sys.stderr)
        return 2
    counts = cl.liveness(ws)
    for key in sorted(counts):
        print(f"{key}\t{counts[key]}")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(counts, indent=2, sort_keys=True),
            encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
