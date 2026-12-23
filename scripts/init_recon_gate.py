#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""init_recon_gate.py — decide whether the external-prior recon face runs.

Called by kunglao-init-worker AFTER intake confirmation (the user and the
sample are settled), BEFORE the first analysis chain. The gate makes the
skip/ask decision mechanical so the worker never has to guess:

  decision = skip  benchmark / CTF / test-class target — recon is overhead;
                     do not ask the user (fast lane, owner directive)
  decision = lite  real target, web research supply (WebSearch is built in),
                     no CTI keys deployed — public-write-up aggregation only,
                     plus a WARN telling the user which keys to deploy before
                     the NEXT engagement (never blocks this run)
  decision = deep  real target AND CTI keys present — full intel face
                     available; the init-worker still asks the user
                     (deep / local-probe only / skip)

The gate NEVER runs external queries itself and NEVER blocks init
(exit 0 for every decision; the JSON carries the outcome).

CTI-key supply probe: environment variables (VT_API_KEY, KUNGLAO_VT_KEY,
ANYSEARCH_API_KEY, KUNGLAO_CTI_KEYS, MISP_API_KEY) plus the MCP registries
(workspace .mcp.json + user-level ~/.claude.json) for vt/anysearch/shodan/
misp server names. Missing everywhere => the WARN.

Usage:
  uv run python scripts/init_recon_gate.py <workspace>            # text
  uv run python scripts/init_recon_gate.py <workspace> --json     # JSON
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path as _P

sys.path.insert(0, str(_P(__file__).resolve().parent))
from runtime_switches import get_str
from pathlib import Path

CTI_KEY_ENV_VARS = (
    "VT_API_KEY", "KUNGLAO_VT_KEY", "VIRUSTOTAL_API_KEY",
    "ANYSEARCH_API_KEY", "KUNGLAO_CTI_KEYS", "MISP_API_KEY",
    "OTX_API_KEY",
)
CTI_MCP_NAME_RE = re.compile(r"virustotal|\bvt\b|anysearch|shodan|\bmisp\b",
                             re.IGNORECASE)
TEST_CLASS_RE = re.compile(
    r"\b(benchmark|ctf|challenge|test[-_ ]?class|unit[-_ ]?test|"
    r"synthetic|lab[-_ ]?exercise)\b", re.IGNORECASE)
WARN_DEPLOY_HINT = (
    "no CTI keys deployed (VT/AnySearch/OTX/MISP). Deploying them enables "
    "deeper prior-intel queries on the NEXT engagement; this run uses "
    "public-write-up aggregation only. Set any of: " +
    ", ".join(CTI_KEY_ENV_VARS) + " — or register a VT/AnySearch/Shodan/"
    "MISP MCP server.")


def _load_task_spec(ws: Path) -> dict:
    spec_path = ws / "task_spec.yaml"
    if not spec_path.is_file():
        return {}
    import yaml
    try:
        return yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, RecursionError) as exc:
        from kunglao_log import warn
        warn("init_recon_gate.spec", f"task_spec unreadable: "
                                     f"{type(exc).__name__}: {exc}")
        return {}


def _is_test_class(ws: Path, spec: dict) -> tuple[bool, str]:
    """Benchmark/CTF/test-class targets take the fast lane (no recon)."""
    haystacks = [
        str(spec.get("goal_verbatim") or ""),
        str(spec.get("scope") or ""),
        str(spec.get("analysis_type") or ""),
        str(spec.get("success_criteria") or ""),
        ws.name,
    ]
    for hay in haystacks:
        if hay and TEST_CLASS_RE.search(hay):
            return True, hay[:80]
    return False, ""


def _cti_keys_present() -> tuple[bool, list[str]]:
    found = []
    for var in CTI_KEY_ENV_VARS:
        val = get_str(var)
        if val and val.strip():
            found.append(var)
    if found:
        return True, found
    # MCP registries: workspace .mcp.json then user-level ~/.claude.json
    candidates = [Path(".mcp.json"), Path.home() / ".claude.json"]
    for mcp in candidates:
        try:
            doc = json.loads(mcp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            from kunglao_log import warn
            warn("init_recon_gate.mcp", f"{mcp} unreadable: "
                                        f"{type(exc).__name__}: {exc}")
            continue
        blob = json.dumps(doc) if isinstance(doc, dict) else ""
        if blob and CTI_MCP_NAME_RE.search(blob):
            found.append(str(mcp))
    return (bool(found), found)


def decide(ws: Path) -> dict:
    spec = _load_task_spec(ws)
    test_hit, hit_text = _is_test_class(ws, spec)
    if test_hit:
        return {"decision": "skip", "reason":
                f"test-class target (fast lane, no recon): {hit_text!r}",
                "warns": []}
    keys_ok, key_hits = _cti_keys_present()
    if keys_ok:
        return {"decision": "deep", "reason":
                "real target + CTI keys present — init-worker asks the "
                "user (deep intel / local-probe only / skip)",
                "warns": [], "cti_supply": key_hits}
    return {"decision": "lite", "reason":
            "real target, public-write-up aggregation only",
            "warns": [WARN_DEPLOY_HINT]}


def main() -> int:
    ap = argparse.ArgumentParser(
        description="External-prior recon decision gate (never blocks init)")
    ap.add_argument("workspace", help="kunglao workspace root")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    ws = Path(args.workspace).resolve()
    decision = decide(ws)
    if args.json:
        print(json.dumps(decision, ensure_ascii=False, indent=1))
    else:
        print(f"recon decision: {decision['decision']} — {decision['reason']}")
        for w in decision.get("warns") or []:
            print(f"WARN: {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
