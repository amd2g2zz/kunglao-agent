#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""retirement_gate.py — 机器绑定治理门（#861）。

退役/弃用必须由机器执行，不由 prose 承诺（#819 关单审计 D2：priority.py
DEPRECATED=True 但 external_kicker 仍在活体调用——"关单未删码"复发形态）。

检查（对 hooks/ + scripts/ + experiments/ **递归**扫描，含 rlvr/ 等子包；tests/ 豁免）：
  1. RETIRED 正则散副本：`DISPATCH_RE` 标识符出现在 owner/白名单之外
     （owner = hooks/lib_kunglao.py 单源；
     #863-d 起 dispatch_gate 的 compat re-export 已退役，白名单不再含它）
  2. DEPRECATED = True 模块的活体 caller：import/from-import 出现在
     其他 scripts/hooks/experiments 模块 → 记 finding（已知债务入基线文件）。
     子包模块按限定名检测（`import rlvr.foo` / `from rlvr.foo` /
     `from rlvr import foo` 三种形态）。experiments/ 是 tracked 且被测试
     执行的消费面，必须与 scripts/、hooks/ 同级扫描。

基线棘轮：`scripts/.retirement-gate-baseline.txt`，每行一个 finding key；
findings ⊆ baseline → exit 0（已知债务，挂账 #867 清偿）；新 finding → exit 1。
"""
from __future__ import annotations

import argparse
import subprocess
import json
import re
import sys
from pathlib import Path

RETIRE_MARK = "DISPATCH_RE"
OWNER_ALLOWLIST = {
    "hooks/lib_kunglao.py",  # canonical owner (drift block included)
}
SELF = "scripts/retirement_gate.py"
DEPRECATED_RE = re.compile(r"^DEPRECATED\s*=\s*True\b", re.MULTILINE)


def _import_res(mod: str) -> "list[re.Pattern]":
    """Every import form that reaches one module.

    ``from <mod> import`` / ``import <mod>`` cover a top-level script
    module; the same two forms cover a dotted package module; the package
    form ``from rlvr import <name>`` needs its own pattern.
    """
    pats = [re.compile(
        r"^\s*(?:import\s+" + re.escape(mod) + r"\b|from\s+"
        + re.escape(mod) + r"\b)", re.MULTILINE)]
    if "." in mod:
        pkg, _, name = mod.rpartition(".")
        pats.append(re.compile(
            r"^\s*from\s+" + re.escape(pkg) + r"\s+import\s+"
            r"(?:\([^)]*\b" + re.escape(name) + r"\b|[^#\n]*\b"
            + re.escape(name) + r"\b)", re.MULTILINE))
    return pats


def _py_files(root: Path) -> dict:
    out: dict = {}
    for sub in ("hooks", "scripts", "experiments"):
        d = root / sub
        if d.is_dir():
            for f in sorted(d.rglob("*.py")):
                if "__pycache__" in f.parts:
                    continue
                out[f.relative_to(root).as_posix()] = f
    # gitignored paths are not repo surface (the eval-corpus local-only
    # ruling): a repo-local run workspace copy of a gate script must not
    # re-trigger the deprecated-caller ratchet on a dev machine. Batch
    # check-ignore; on any git failure (bare env) fail open to unfiltered.
    rels = sorted(out)
    try:
        probe = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin"],
            input="\n".join(rels), capture_output=True, text=True, timeout=30)
        ignored = set(probe.stdout.split())
    except (OSError, subprocess.SubprocessError):
        ignored = set()
    if ignored:
        out = {k: v for k, v in out.items() if k not in ignored}
    return out


def _module_name(rel: str) -> str:
    """The import name of a scanned module: a scripts/ top-level script is
    bare; a scripts/<pkg>/<mod>.py submodule is ``<pkg>.<mod>``."""
    parts = Path(rel).with_suffix("").parts
    if len(parts) == 2 and parts[0] in ("scripts", "hooks"):
        return parts[1]
    if len(parts) == 3 and parts[0] == "scripts":
        return parts[1] + "." + parts[2]
    return Path(rel).stem


def scan(root: Path, baseline: list) -> dict:
    files = _py_files(root)
    findings: list = []
    for rel, f in files.items():
        if rel in OWNER_ALLOWLIST or rel == SELF:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if RETIRE_MARK in text:
            findings.append("retired_regex_copy:" + rel)
    deprecated = {}
    for rel, f in files.items():
        if rel.startswith("scripts/") and DEPRECATED_RE.search(
                f.read_text(encoding="utf-8", errors="replace")):
            deprecated[rel] = f
    for rel, f in deprecated.items():
        mod = _module_name(rel)
        pats = _import_res(mod)
        for rel2, f2 in files.items():
            if rel2 == rel or rel2 == SELF:
                continue
            text2 = f2.read_text(encoding="utf-8", errors="replace")
            if any(p.search(text2) for p in pats):
                findings.append("deprecated_live_caller:" + mod
                                + "<-" + rel2)
    keys = sorted(set(findings))
    new = [k for k in keys if k not in baseline]
    return {"ok": not new, "findings": keys, "new_findings": new,
            "baseline_count": len(baseline)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--baseline", default="scripts/.retirement-gate-baseline.txt")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = Path(a.repo).resolve()
    bpath = root / a.baseline
    baseline: list = []
    if bpath.exists():
        baseline = [ln.strip() for ln in
                    bpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
    r = scan(root, baseline)
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
    else:
        for k in r["findings"]:
            mark = "BASELINE" if k in baseline else "NEW"
            print("[" + mark + "] " + k)
        print("ok" if r["ok"] else "new findings present - retire them or extend baseline")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
