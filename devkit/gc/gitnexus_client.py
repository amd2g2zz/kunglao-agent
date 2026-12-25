# devkit/gc/gitnexus_client.py — the GitNexus CLI adapter (rc7 s0gc).
# A thin, failure-honest wrapper: every call carries a subprocess timeout
# (npx cold starts are slow; the CLI may be absent), and every failure is
# degraded to an explicit verdict ("unavailable") that evidence-only
# consumers must label on their reports — never an unlabelled keep-alive.
from __future__ import annotations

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
