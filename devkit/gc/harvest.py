# devkit/gc/harvest.py — the GC umbrella (#720 v2, demolition round).
# ONE command over the seven sweep legs (worktree / code / spec / test /
# doc / reconcile / semantic). Report-only by default: the aggregate lands
# as one JSON document (stdout or --out) with per-leg candidates in a shared
# shape — face / candidate / evidence coordinates / suggested disposition.
# --apply is PER-LEG authorized: each leg's destructive face keeps its own
# gate and the umbrella only forwards the flag the operator named. The code
# leg's index-freshness verdict rides at the top level so the aggregate can
# never hide a stale/missing GitNexus index behind per-leg output.
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

LEGS = ("worktree", "code", "spec", "test", "doc", "reconcile", "semantic")
LEG_MODULES = {
    "worktree": "worktree_gc",
    "code": "code_gc",
    "spec": "spec_gc",
    "test": "test_gc",
    "doc": "doc_gc",
    "reconcile": "reconcile_gc",
    "semantic": "semantic_gc",
}
JSON_LEGS = ("code", "doc", "reconcile", "semantic")


def _run_leg(root: Path, leg: str, apply: bool) -> dict:
    """Run one leg, capture its report. The JSON legs speak JSON natively;
    the other three speak text — the umbrella captures stdout verbatim and
    marks the shape so the reader knows what it is reading."""
    import importlib
    mod = importlib.import_module(LEG_MODULES[leg])
    if leg in JSON_LEGS:
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                mod.scan(root, as_json=True)
            except Exception as exc:  # noqa: BLE001 — one leg never kills the sweep
                return {"leg": leg, "error": f"{type(exc).__name__}: {exc}"}
        try:
            return json.loads(buf.getvalue())
        except json.JSONDecodeError:
            return {"leg": leg, "error": f"{leg}_gc emitted non-JSON"}
    # text legs: capture stdout verbatim
    import io
    import contextlib
    buf = io.StringIO()
    rc = 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            if leg == "worktree":
                rc = mod.scan(root, apply)
            elif leg == "spec":
                rc = mod.scan(root, apply)
            elif leg == "test":
                rc = mod.scan(root)  # test_gc scan takes no apply
        except Exception as exc:  # noqa: BLE001
            return {"leg": leg, "error": f"{type(exc).__name__}: {exc}"}
    return {"leg": leg, "exit": rc, "report": buf.getvalue().splitlines()}


def harvest(root: Path, legs: list[str], apply: bool,
            out: Path | None) -> int:
    report = {
        "leg": "harvest", "generated": C.today(),
        "head": (C.git(root, "rev-parse", "HEAD").stdout or "").strip(),
        "apply": apply,
        "legs": {leg: _run_leg(root, leg, apply) for leg in legs},
    }
    code_leg = report["legs"].get("code")
    if isinstance(code_leg, dict) and code_leg.get("index"):
        report["index"] = code_leg["index"]
    elif "code" in report["legs"]:
        report["index"] = {"status": "unavailable",
                           "label": "unavailable (code leg did not produce a "
                                    "freshness verdict)"}
    else:
        report["index"] = {"status": "not-scanned",
                           "label": "not-scanned (code leg not requested)"}
    blob = json.dumps(report, ensure_ascii=False, indent=2)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(blob, encoding="utf-8")
        print(f"harvest: wrote {out}")
        for leg in legs:
            body = report["legs"][leg]
            counts = body.get("counts", {})
            if counts:
                shown = counts.get("candidates", counts.get(
                    "total", counts.get("stale_suspect", "?")))
                print(f"  {leg}: {shown} candidate(s)")
            elif "report" in body:
                print(f"  {leg}: {len(body['report'])} report line(s)")
        return 0
    print(blob)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="harvest — the GC umbrella: all seven sweep legs, one "
                    "report (per-leg --apply authorization)")
    p.add_argument("--legs", default=",".join(LEGS),
                   help="comma list from: " + ",".join(LEGS))
    p.add_argument("--apply", action="store_true",
                   help="forward apply to the legs that support it "
                        "(spec/test/worktree archivals; code/doc/reconcile/"
                        "semantic are report-only)")
    p.add_argument("--out", type=Path, default=None,
                   help="write the aggregate JSON here (default: stdout)")
    a = p.parse_args(argv)
    legs = [s.strip() for s in a.legs.split(",") if s.strip()]
    bad = [s for s in legs if s not in LEGS]
    if bad:
        print(f"harvest: unknown legs {bad} (known: {LEGS})", file=sys.stderr)
        return 2
    return harvest(C.repo_root(), legs, a.apply, a.out)


if __name__ == "__main__":
    sys.exit(main())
