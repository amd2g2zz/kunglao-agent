#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""oracle_client_producer.py — the growth loop's client producer.

The measured gap: nothing in the repo created ``<ws>/oracle/client.py``.
The cadence requires a registered implementation-under-test; without one
every armed case starves at ``client_not_registered`` (loud warn, all
pending) — the reward channel never produced a verdict, and the
"registered client beats per-call args" contract had no producer.

The producer closes the input side, mechanically:

  1. EMIT    — a deterministic scaffold client implementing the
              ``compute(params) -> dict`` contract the runner's
              load_client admits, declaring the strict liveness era
              (``LIVENESS_CONTRACT = 2`` + the ``liveness_marker``) so
              every result routes through the versioned-semantics face.
  2. VALIDATE — the scaffold is staged and loaded through the runner's
              OWN faces (load_client + probe_quality_gate) BEFORE it
              lands; a source that does not load or exposes no callable
              compute writes NOTHING (fail-closed arming).
  3. ARM GATE — ``produce_and_arm`` runs the case compiler only behind
              a validated client: cases a dead instrument cannot run are
              never armed.

The scaffold is a real instrument, not a stub: it runs mechanical
artifact checks (presence, sha256, optional substring) over the
workspace-relative artifact its params name. It is honest about the
boundary of what init can know — richer checks are the analysis's own
extensions (hand-editing client.py is the sanctioned path; the producer
never clobbers existing bytes, so the cadence's client fingerprint
distinguishes every distinct candidate implementation).

Events (fail-open): ``oracle_client_produced`` on a validated write,
``oracle_client_refused`` on a validation failure — the unified-log rows
the liveness fingerprint and the cockpit read.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

CLIENT_REL = ("oracle", "client.py")

#: The scaffold source. One f-string hole (the emitted-at stamp lives in
#: the meta dict at run time, not in the bytes) — identical bytes for
#: every workspace so the cadence fingerprint compares CANDIDATES, not
#: provenance noise.
CLIENT_SOURCE = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Workspace oracle client — the implementation-under-test probe.

Produced at workspace init; implements the load_client contract:
``compute(params) -> dict``. Declares the strict liveness era: every
result carries ``liveness_marker: "alive"`` (a probe that cannot prove
it was alive has produced no evidence — routing is infra, never
business).

Mechanical checks over the params-named workspace artifact:

    artifact      workspace-relative path (required for the checks)
    sha256        expected hex digest -> ``artifact_sha256_matches``
    contains      literal substring    -> ``artifact_contains``

Unknown params degrade to a present/absent answer plus the digest —
never a fabricated verdict. Extend this file as the analysis matures
(the cadence fingerprints client bytes; distinct candidates are the
separation observation's input).
"""
import hashlib
from pathlib import Path

LIVENESS_CONTRACT = 2


def _ws_root():
    # the runner loads this module through a digest snapshot under /tmp,
    # so __file__ cannot locate the workspace; the loop's operating
    # convention is cwd == workspace (the tick probes cwd first), so the
    # locator ascends from cwd looking for the workspace markers.
    here = Path.cwd()
    for cand in (here, *here.parents[:4]):
        if (cand / "claim-register.yaml").is_file() or (
                (cand / "runs").is_dir() and (cand / "oracle").is_dir()):
            return cand
    return Path(__file__).resolve().parent.parent


def compute(params):
    params = params if isinstance(params, dict) else {}
    root = _ws_root()
    name = str(params.get("artifact") or "")
    out = {"liveness_marker": "alive", "probe": "init-scaffold"}
    if not name:
        return out
    path = (root / name) if not Path(name).is_absolute() else Path(name)
    out["artifact"] = name
    out["artifact_present"] = path.is_file()
    digest = None
    if path.is_file():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    out["artifact_sha256"] = digest
    expected = params.get("sha256")
    if expected:
        out["artifact_sha256_matches"] = (
            digest == str(expected).strip().lower())
    needle = params.get("contains")
    if needle:
        found = False
        if path.is_file():
            found = str(needle) in path.read_text(
                encoding="utf-8", errors="replace")
        out["artifact_contains"] = found
    return out
'''


def client_path(ws) -> Path:
    return Path(ws).joinpath(*CLIENT_REL)


def _emit(ws, action: str, detail: str) -> None:
    try:
        from kunglao_log import emit
        emit(Path(ws), actor="worker:oracle_client_producer", action=action,
             detail=detail)
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # observability never gates
        print(f"[kunglao-agent] oracle_client_producer WARN (fail-open): "
              f"emit failed ({type(exc).__name__}: {exc})", file=sys.stderr)


def _validate_source(source: str, ws: Path) -> tuple[bool, str]:
    """Load the staged source through the runner's own faces. A source
    that does not import, exposes no callable compute, or fails the
    strict-era quality gate is a dead instrument — refused here, before
    any byte lands in the workspace."""
    import oracle_runner as orun
    stage_dir = Path(tempfile.mkdtemp(prefix="kunglao-client-stage-"))
    stage = stage_dir / "client.py"
    try:
        stage.write_text(source, encoding="utf-8")
        try:
            compute = orun.load_client(stage)
        except Exception as exc:  # noqa: BLE001 — ANY unloadable client
            return False, f"client_unloadable: {exc!r}"
        if compute is None:
            return False, "client_unloadable: loader returned None"
        violations = orun.probe_quality_gate(stage)
        if violations:
            return False, "marker_gate_failed: " + "; ".join(violations)
        return True, ""
    finally:
        try:
            stage.unlink(missing_ok=True)
            stage_dir.rmdir()
        except OSError as exc:
            print(f"[kunglao-agent] oracle_client_producer WARN (fail-open): "
                  f"staging cleanup left {stage_dir} "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)


def produce(ws, *, source: str | None = None) -> dict:
    """Emit + validate the scaffold client. Idempotent: an existing
    client.py is never clobbered (returned as written=False; the
    existing bytes ARE the analysis's instrumentation). Validation
    failure writes nothing and names the refusal (fail-closed arming)."""
    ws = Path(ws)
    target = client_path(ws)
    src = CLIENT_SOURCE if source is None else str(source)
    if target.is_file():
        ok, reason = _validate_source(
            target.read_text(encoding="utf-8"), ws)
        return {"written": False, "validated": ok,
                "path": str(target),
                **({"refusal": reason} if not ok else {})}
    ok, reason = _validate_source(src, ws)
    if not ok:
        _emit(ws, "oracle_client_refused",
              str(reason or "client validation failed"))
        return {"written": False, "validated": False, "path": str(target),
                "refusal": reason}
    target.parent.mkdir(parents=True, exist_ok=True)
    from _common import atomic_write_text
    atomic_write_text(target, src)
    _emit(ws, "oracle_client_produced", str(target))
    return {"written": True, "validated": True, "path": str(target)}


def produce_and_arm(ws, *, source: str | None = None) -> dict:
    """The init face: produce the client, then arm the case set ONLY
    behind a validated instrument. A refused client leaves the case
    directory untouched (cases a dead instrument cannot run are never
    armed) and the refusal rides the summary."""
    ws = Path(ws)
    client = produce(ws, source=source)
    if not client.get("validated"):
        return {"client": client,
                "arm": {"written": 0, "skipped": 0,
                        "refused": client.get("refusal")
                        or "client not validated"}}
    from arm_oracle_cases import arm as _arm_cases
    rc, msg = _arm_cases(ws)
    return {"client": client,
            "arm": {"written": msg.count("armed") and rc == 0,
                    "rc": rc, "message": msg}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="produce + validate the workspace oracle client")
    ap.add_argument("--ws", required=True)
    ap.add_argument("--arm", action="store_true",
                    help="arm the compiled case set behind the validated "
                         "client")
    args = ap.parse_args(argv)
    out = produce_and_arm(Path(args.ws)) if args.arm \
        else {"client": produce(Path(args.ws))}
    import json
    print(json.dumps(out, ensure_ascii=False, sort_keys=True))
    return 0 if out["client"].get("validated") else 1


if __name__ == "__main__":
    sys.exit(main())
