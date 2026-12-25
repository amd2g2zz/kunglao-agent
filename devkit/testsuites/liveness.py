# -*- coding: utf-8 -*-
"""devkit/testsuites/liveness.py — the post-run liveness audit.

Spec sentence (owner 12-25): after a run, reconcile the ledger —
settled>0, promotion>0, posterior bump>0, settler identity 100% — any
zero is a liveness red (the learning loop starved: eighteen real hours
produced settled=0 / promotion=0 under a green CI, which is exactly the
"green = working" false equivalence this package exists to kill).

Aggregation rides duckdb when importable for the settlement leg (the
CLI face is
``uv run --with duckdb python devkit/testsuites/liveness.py --ws <ws>``);
when duckdb is absent the audit folds through the documented stdlib
engine with ONE canonical warn naming the degraded executor — the
rc1_econ_replay sanctioned posture (DuckDB-first, same schema both
engines, never a silent degradation). The register/posterior legs are
plain JSONL/YAML reads in both engines (same quantities).

Audit contract (identical under both engines):
  - settled_count       settlement-wire rows with settled=true
  - promotion_count     register claims holding a decisive pass status
  - posterior_bump      posterior-store rows (the settled credit banked)
  - identity_rate       settled wire rows with non-empty identity / all
                        settled wire rows (1.0 when none settled)

Red rule: any zero quantity, or identity_rate < 1.0.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: the canonical warn face (ONE implementation, scripts/kunglao_log.py).
#: Import-first: pytest.ini's pythonpath already carries scripts/ for the
#: test session, and the CLI face gets it from the repo checkout — a
#: sys.path insertion happens ONLY when scripts/ is genuinely absent
#: (a bare `python devkit/testsuites/liveness.py --ws ...`), so the
#: #770 shared-name twin guard never sees a session path change.
try:
    from kunglao_log import warn
except ImportError:  # pragma: no cover — the bare-python CLI shape
    _TS_DIR = Path(__file__).resolve().parent
    _REPO = _TS_DIR.parents[2]
    for _p in (_REPO, _REPO / "scripts"):
        sp = str(_p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    from kunglao_log import warn

#: the decisive pass statuses counted as promotion (the register face)
PROMOTION_STATUSES = ("PROVEN", "VERIFIED")


@dataclass(frozen=True)
class LivenessReport:
    """The four audit quantities + the verdict."""
    settled_count: int
    promotion_count: int
    posterior_bump: int
    identity_rate: float
    engine: str
    violations: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations

    def as_dict(self) -> dict:
        return {"settled_count": self.settled_count,
                "promotion_count": self.promotion_count,
                "posterior_bump": self.posterior_bump,
                "identity_rate": round(self.identity_rate, 4),
                "engine": self.engine,
                "ok": self.ok,
                "violations": list(self.violations)}


def _read_jsonl(path: Path) -> list[dict]:
    try:
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows
    except OSError:
        return []


def _read_register(ws: Path) -> list[dict]:
    try:
        import yaml
        doc = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(encoding="utf-8"))
    except (OSError, ImportError, ValueError):
        return []
    claims = (doc or {}).get("claims")
    return [c for c in claims if isinstance(c, dict)] if isinstance(
        claims, list) else []


class LivenessAudit:
    """The four-quantity reconciliation over one workspace's ledgers."""

    def __init__(self, ws: Path, *, warn_sink=None) -> None:
        self._ws = Path(ws)
        self._warn = warn_sink

    def _warn_once(self, msg: str) -> None:
        if self._warn is not None:
            self._warn(msg)

    def audit(self) -> LivenessReport:
        """Run the reconciliation; every zero quantity is a violation."""
        settled_rows, engine = self._settled_wire_rows()
        settled = sum(1 for r in settled_rows if r.get("settled"))
        identity_ok = sum(1 for r in settled_rows
                          if r.get("settled")
                          and str(r.get("identity") or "").strip())
        rate = (identity_ok / settled) if settled else 1.0
        promoted = sum(1 for c in _read_register(self._ws)
                       if str(c.get("status") or "").upper()
                       in PROMOTION_STATUSES)
        bumps = self._posterior_bump_count(engine)
        violations: list[str] = []
        if settled <= 0:
            violations.append("liveness: settled=0 — no settlement fired")
        if promoted <= 0:
            violations.append(
                "liveness: promotion=0 — no claim reached a decisive "
                "pass status")
        if bumps <= 0:
            violations.append(
                "liveness: posterior bump=0 — nothing banked into the "
                "posterior store")
        if rate < 1.0:
            violations.append(
                f"liveness: settler identity {identity_ok}/{settled} "
                f"({rate:.2%}) — settlements without identity")
        return LivenessReport(settled_count=settled,
                              promotion_count=promoted,
                              posterior_bump=bumps, identity_rate=rate,
                              engine=engine, violations=violations)

    # -- engines ------------------------------------------------------------

    def _settled_wire_rows(self) -> tuple[list[dict], str]:
        """The settlement-wire rows, duckdb-first; stdlib fold names the
        degradation with ONE canonical warn."""
        path = self._ws / "runs" / "settlement.jsonl"
        try:
            import duckdb  # noqa: PLC0415 — the primary engine, lazy
        except ImportError:
            self._warn_once(
                "liveness audit: duckdb unavailable — documented stdlib "
                "fold (same schema); run `uv run --with duckdb python "
                "devkit/testsuites/liveness.py --ws <ws>` for the SQL "
                "engine")
            return self._stdlib_wire_rows(path), "stdlib-fold"
        return self._duckdb_wire_rows(path, duckdb), "duckdb"

    def _duckdb_wire_rows(self, path: Path, duckdb) -> list[dict]:
        if not path.is_file():
            return []
        con = duckdb.connect()
        try:
            cur = con.execute(
                "SELECT json_extract_string(j, '$.claim') AS claim, "
                "json_extract_string(j, '$.identity') AS identity, "
                "json_extract_string(j, '$.oracle_verdict') AS verdict "
                "FROM (SELECT json AS j FROM read_json_objects(?)) WHERE "
                "json_extract(j, '$.schema') = ? "
                "AND json_extract(j, '$.settled') = true",
                [str(path), "settlement-wire/1"])
            return [{"claim": c, "identity": i, "oracle_verdict": v}
                    for c, i, v in cur.fetchall()]
        finally:
            con.close()

    def _stdlib_wire_rows(self, path: Path) -> list[dict]:
        return [r for r in _read_jsonl(path)
                if r.get("schema") == "settlement-wire/1"]

    def _posterior_bump_count(self, engine: str) -> int:
        path = self._ws / "runs" / "posterior" / "knowledge-store.jsonl"
        rows = _read_jsonl(path)
        return sum(1 for r in rows
                   if r.get("schema") == "posterior-store/1")


def _build_parser():
    """The CLI parser (split out so the CLI contract is assertable)."""
    import argparse
    ap = argparse.ArgumentParser(
        prog="liveness.py",
        description="post-run liveness audit (settled / promotion / "
                    "posterior bump / settler identity 100%)")
    ap.add_argument("--ws", required=True, help="workspace path")
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI: audit one workspace; exit 0 green / 1 red / 2 usage."""
    ap = _build_parser()
    args = ap.parse_args(argv)
    audit = LivenessAudit(Path(args.ws), warn_sink=lambda m: warn(
        "devkit.testsuites.liveness", m))
    report = audit.audit()
    print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    return 0 if report.ok else 1


if __name__ == "__main__":  # pragma: no cover — operator CLI
    raise SystemExit(main())
