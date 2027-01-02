# devkit/gc/gitnexus_client.py — the GitNexus CLI adapter (rc7 s0gc).
# A thin, failure-honest wrapper: every call carries a subprocess timeout
# (npx cold starts are slow; the CLI may be absent), and every failure is
# degraded to an explicit verdict ("unavailable") that evidence-only
# consumers must label on their reports — never an unlabelled keep-alive.
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

#: per-probe subprocess timeout (single queries have been observed >120s on
#: npx cold starts; the cap keeps one bad probe from stalling a leg)
DEFAULT_PROBE_TIMEOUT = 60
SHA40_RE = re.compile(r"\b[0-9a-f]{40}\b")
#: the safe re-index path — skips the agents.md/CLAUDE.md rewrite so it can
#: run inside the main checkout without touching context files
SAFE_REINDEX = "node .gitnexus/run.cjs analyze --skip-agents-md"

#: impact risk levels in ascending severity order
RISK_ORDER = ("UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL")
#: detect-changes summary line shapes (the CLI text face; language pinned)
_CHANGES_RE = re.compile(r"Changes:\s*(\d+)\s+files?,\s*(\d+)\s+symbols?")
_PROCESSES_RE = re.compile(r"Affected processes:\s*(\d+)")
_RISK_RE = re.compile(r"Risk level:\s*([A-Za-z]+)")
#: forced English for the text-only detect-changes formatter
_DETECT_ENV = {"GITNEXUS_LANG": "en"}

_IMPACT_KINDS = frozenset({"Function", "Class", "Method", "File"})


def _first_line(text: str) -> str:
    """First informative line; prefer an explicit Error: line over a stack."""
    stripped = (text or "").strip()
    if not stripped:
        return ""
    lines = stripped.splitlines()
    for line in lines:
        if "Error:" in line:
            return line.strip()[:200]
    return lines[0][:200]


def _kind_from_id(uid: str) -> str:
    prefix = str(uid or "").split(":", 1)[0]
    return prefix if prefix in _IMPACT_KINDS else ""


class GitNexusClient:
    """Caller-graph probe face over the GitNexus CLI."""

    def __init__(self, root: Path, timeout: int = DEFAULT_PROBE_TIMEOUT) -> None:
        self.root = root
        self.timeout = timeout

    def runner_present(self) -> bool:
        return (self.root / ".gitnexus" / "run.cjs").is_file()

    def context_probe(self, name: str) -> tuple[str, str]:
        """Incoming-call probe for one symbol: (verdict, indexed-commit).
        Verdicts: witness | zero-incoming | unavailable. Absent/broken
        runner or any subprocess failure degrades to 'unavailable'.

        The CLI answers in JSON (`{"status": "found", "incoming": {...}}`)
        or not-found prose; both faces parse here. The empty-incoming JSON
        object is the zero-incoming verdict — treating a found symbol with
        no incoming edges as a witness would keep-alive every dead symbol
        (the s0c triage hit exactly that: 152/152 false witnesses)."""
        if not self.runner_present():
            return "unavailable", ""
        try:
            proc = subprocess.run(
                ["node", str(self.root / ".gitnexus" / "run.cjs"),
                 "context", name, "--repo", str(self.root)],
                cwd=str(self.root), capture_output=True, text=True,
                timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired):
            return "unavailable", ""
        if proc.returncode != 0:
            return "unavailable", ""
        out = proc.stdout or ""
        commit_m = SHA40_RE.search(out)
        commit = commit_m.group(0) if commit_m else ""
        low = out.lower()
        if not out.strip() or "0 incoming" in low or "no incoming" in low \
                or "no results" in low or "no callers" in low:
            return "zero-incoming", commit
        if '"incoming": {}' in low or '"incoming":[]' in low:
            return "zero-incoming", commit
        return "witness", commit

    def _invoke(self, args: list[str], *, cwd: Path | None = None,
                env: dict | None = None) -> tuple[int, str, str]:
        """Run one bounded CLI query; a spawn failure is a nonzero verdict."""
        try:
            proc = subprocess.run(
                ["node", str(self.root / ".gitnexus" / "run.cjs"), *args,
                 "--repo", str(self.root)],
                cwd=str(cwd or self.root), capture_output=True, text=True,
                timeout=self.timeout, env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            return 127, "", f"{type(exc).__name__}: {exc}"
        return proc.returncode, proc.stdout or "", proc.stderr or ""

    def impact_probe(self, name: str, *, file_path: str = "",
                     kind: str = "", depth: int = 2, limit: int = 50,
                     include_tests: bool = True) -> dict:
        """Structured upstream blast radius for one symbol.

        Verdicts: ok | not-found | ambiguous | unavailable. not-found is
        the stale-index signal (the symbol is absent from the index);
        every subprocess / repository / parse failure degrades to
        'unavailable' with its reason recorded, never a silent empty
        result."""
        if not self.runner_present():
            return {"verdict": "unavailable",
                    "reason": f"no .gitnexus runner at {self.root}"}
        argv = ["impact", name, "--direction", "upstream",
                "--depth", str(depth), "--limit", str(limit)]
        if include_tests:
            argv.append("--include-tests")
        if file_path:
            argv += ["--file", file_path]
        if kind:
            argv += ["--kind", kind]
        rc, out, err = self._invoke(argv)
        if rc != 0:
            reason = _first_line(err or out) or f"runner rc={rc}"
            return {"verdict": "unavailable", "reason": reason}
        try:
            data = json.loads(out)
        except ValueError as exc:
            return {"verdict": "unavailable",
                    "reason": f"unparseable impact output: {exc}"}
        if not isinstance(data, dict):
            return {"verdict": "unavailable",
                    "reason": "impact output is not a JSON object"}
        return self._normalize_impact(data)

    @staticmethod
    def _normalize_impact(data: dict) -> dict:
        """Normalize the CLI impact JSON into the audit verdict shape."""
        error = data.get("error")
        if error:
            text = str(error)
            if "Target " in text and "not found" in text:
                return {"verdict": "not-found", "reason": text}
            return {"verdict": "unavailable", "reason": text}
        if data.get("status") == "ambiguous":
            return {
                "verdict": "ambiguous",
                "reason": str(data.get("message") or "ambiguous target"),
                "risk": str(data.get("maxRisk") or "UNKNOWN").upper(),
                "max_impacted": int(data.get("maxImpactedCount") or 0),
                "candidates": data.get("candidates") or [],
            }
        by_depth = data.get("byDepth")
        by_depth = by_depth if isinstance(by_depth, dict) else {}
        direct: list[dict] = []
        for item in by_depth.get("1") or []:
            if not isinstance(item, dict):
                continue
            direct.append({
                "name": str(item.get("name") or ""),
                "file_path": str(item.get("filePath") or ""),
                "kind": _kind_from_id(str(item.get("id") or "")),
                "relation": str(item.get("relationType") or ""),
                "confidence": item.get("confidence"),
            })
        deeper = sum(len(items) for depth, items in by_depth.items()
                     if str(depth) != "1" and isinstance(items, list))
        processes: list[dict] = []
        for proc in data.get("affected_processes") or []:
            if not isinstance(proc, dict):
                continue
            processes.append({
                "name": str(proc.get("name") or ""),
                "id": str(proc.get("id") or ""),
                "process_type": str(proc.get("processType")
                                    or proc.get("process_type") or ""),
            })
        target = data.get("target") if isinstance(data.get("target"), dict) \
            else {}
        summary = data.get("summary") if isinstance(data.get("summary"),
                                                    dict) else {}
        return {
            "verdict": "ok",
            "target": {
                "id": str(target.get("id") or ""),
                "name": str(target.get("name") or ""),
                "kind": str(target.get("type") or ""),
                "file_path": str(target.get("filePath") or ""),
            },
            "risk": str(data.get("risk") or "UNKNOWN").upper(),
            "impacted_count": int(data.get("impactedCount") or 0),
            "direct": direct,
            "deeper_count": deeper,
            "processes": processes,
            "affected_modules": data.get("affected_modules") or [],
            "summary": {
                "direct": int(summary.get("direct") or len(direct)),
                "processes_affected": int(summary.get("processes_affected")
                                          or len(processes)),
                "modules_affected": int(summary.get("modules_affected")
                                        or 0),
            },
        }

    def detect_changes_probe(self, scope: str = "compare",
                             base_ref: str = "",
                             cwd: Path | None = None) -> dict:
        """Map a diff to indexed symbols/processes via the CLI text face.

        The CLI formatter is text-only, so the English locale is pinned
        and the fixed summary lines are parsed; any other shape degrades
        to 'unavailable' with its reason recorded."""
        if not self.runner_present():
            return {"verdict": "unavailable",
                    "reason": f"no .gitnexus runner at {self.root}"}
        argv = ["detect-changes", "--scope", scope]
        if base_ref:
            argv += ["--base-ref", base_ref]
        env = os.environ.copy()
        env.update(_DETECT_ENV)
        rc, out, err = self._invoke(argv, cwd=cwd, env=env)
        if rc != 0:
            reason = _first_line(err or out) or f"runner rc={rc}"
            return {"verdict": "unavailable", "reason": reason}
        return self._normalize_detect_changes(out)

    @staticmethod
    def _normalize_detect_changes(text: str) -> dict:
        stripped = (text or "").strip()
        if not stripped:
            return {"verdict": "unavailable",
                    "reason": "empty detect-changes output"}
        if "No changes detected." in stripped:
            return {"verdict": "none", "changed_files": 0,
                    "changed_symbols": 0, "affected_processes": 0,
                    "risk": "NONE"}
        changes = _CHANGES_RE.search(stripped)
        processes = _PROCESSES_RE.search(stripped)
        risk = _RISK_RE.search(stripped)
        if not (changes and processes and risk):
            return {"verdict": "unavailable",
                    "reason": "detect-changes output: " + _first_line(stripped)}
        return {
            "verdict": "ok",
            "changed_files": int(changes.group(1)),
            "changed_symbols": int(changes.group(2)),
            "affected_processes": int(processes.group(1)),
            "risk": risk.group(1).upper(),
        }

    @staticmethod
    def reindex_recommendation(index: dict) -> str:
        """The scan-prompt the owner asked for: a non-fresh index yields the
        explicit safe-path re-index recommendation (evidence-only consumers
        print it; none of them may treat a stale index as clearing)."""
        status = str(index.get("status") or "missing")
        if status == "fresh":
            return ""
        if status == "stale":
            return (f"GitNexus index is {index.get('label') or status} — "
                    f"re-index recommended (safe path): {SAFE_REINDEX}")
        if status == "unverifiable":
            return ("GitNexus index unverifiable (no readable HEAD) — "
                    "re-index recommended (safe path): " + SAFE_REINDEX)
        return ("GitNexus index missing for this tree — generate it with "
                "`npx gitnexus analyze` (or the safe in-place path: "
                + SAFE_REINDEX + ")")
