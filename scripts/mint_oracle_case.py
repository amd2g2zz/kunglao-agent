#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mint_oracle_case.py — the growth loop's mint-oracle face.

The measured gap: nothing in the loop wrote new ``oracle/cases/*.yaml``.
The admission standard's own header says why it must stay that way on the
MACHINE side ("The MODEL decomposes; the MACHINE only validates the tree
SHAPE — no auto-decomposer"): an oracle case is the system's only trusted
currency, so a machine-authored case would be the machine grading its own
answer key (the anti-counterfeit stance).

This module wires the GROWTH side without moving that line:

  pending(ws)  — the mechanical trigger surface: claims whose promotion
                 gate PASSED (positive terminal + a non-empty gate) or
                 otherwise became judgeable sub-goals, whose
                 answers_question no case in the bank targets. A pure
                 read — recomputing it a thousand times authors nothing.
  mint(ws, doc) — the model-authored case doc (the quantified verification 4-tuple plus
                 the runner's structural law: channel, live hypothesis
                 link with a >=2-OPEN competitor group, non-vacuous
                 update_map, mutations) is validated through the
                 PRODUCTION faces (oracle_case_admission + the runner's
                 own per-case admission) and only then armed. Idempotent:
                 an existing case id is refused — armed cases are never
                 clobbered. A refusal names its class and writes nothing.

The arming fires the ``oracle_case_minted`` event (the liveness
fingerprint's row); the cadence picks the case up mechanically on its
next settlement pass.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

CASES_REL = ("oracle", "cases")

#: the positive-terminal set: a claim here has PASSED its gate (the
#: promotion wall only lets verified success reach these statuses).
POSITIVE_TERMINAL = ("PROVEN", "VERIFIED")


def cases_dir(ws) -> Path:
    return Path(ws).joinpath(*CASES_REL)


def _register_claims(ws: Path) -> list[dict]:
    from _scriptlib import claims_of, load_register_doc
    reg_path = Path(ws) / "claim-register.yaml"
    if not reg_path.is_file():
        return []
    try:
        return claims_of(load_register_doc(ws)[0])
    except (ImportError, OSError, yaml.YAMLError, RecursionError,
            ValueError, KeyError, TypeError, AttributeError) as exc:
        # noqa: BLE001 — a trigger surface never raises
        print(f"[kunglao-agent] mint_oracle_case WARN (fail-open): "
              f"claim register unread ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return []


def pending(ws) -> list[dict]:
    """Judgeable sub-goals with no instrument: positive-terminal claims
    carrying a promotion gate and an answers_question that no case doc
    in the bank targets (by target_pq). A pure read — the machine never
    authors from it."""
    ws = Path(ws)
    out: list[dict] = []
    targeted: set[str] = set()
    try:
        import oracle_case_admission as oca
        targeted = {
            str((doc or {}).get("target_pq") or "").strip()
            for doc in oca.load_case_docs(cases_dir(ws)).values()}
    except (ImportError, OSError, yaml.YAMLError, RecursionError,
            ValueError, KeyError, TypeError, AttributeError) as exc:
        # noqa: BLE001 — no bank / unreadable bank pends all
        print(f"[kunglao-agent] mint_oracle_case WARN (fail-open): "
              f"case bank unread, pends all "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        targeted = set()
    for c in _register_claims(ws):
        status = str((c or {}).get("status") or "").upper()
        gate = str((c or {}).get("promotion_gate") or "").strip()
        pq = str((c or {}).get("answers_question") or "").strip()
        if status not in POSITIVE_TERMINAL or not gate or not pq:
            continue
        if pq in targeted:
            continue
        out.append({"claim": str(c.get("id") or ""), "pq": pq})
    return out


def mint(ws, doc, *, actor: str = "orchestrator") -> dict:
    """Validate + arm ONE model-authored case doc. The machine face:
    every check is the production law (the admission standard's
    legality lint through the runner's own per-case admission, which chains the
    structural lints in their refusal-priority order); the machine adds
    only idempotence (never clobber an armed case) and the arming
    event. Returns {armed, path?, refusal?}."""
    ws = Path(ws)
    out_dir = cases_dir(ws)
    if not isinstance(doc, dict):
        return {"armed": False,
                "refusal": "case doc must be a YAML mapping — the model "
                           "authors the case, the machine validates"}
    cid = str(doc.get("id") or "").strip()
    if not cid:
        return {"armed": False,
                "refusal": "case id required — an armed case is "
                           "addressable and replayable by id"}
    target = out_dir / f"{cid}.yaml"
    if target.exists():
        return {"armed": False,
                "refusal": f"duplicate case id {cid!r} — armed cases are "
                           f"never clobbered (the bank is append-only; "
                           f"retire and re-author instead)"}
    import oracle_runner as orun
    staged = Path(tempfile_staging(ws, cid))
    try:
        staged.write_text(yaml.safe_dump(doc, allow_unicode=True,
                                         sort_keys=False),
                          encoding="utf-8")
        try:
            ctx = orun._CaseSet(out_dir)
            # the production admission chain: the pre-gate (root faces +
            # counterfeit classes), the structural lints (hypothesis
            # linkage / cross-candidate separation / mutations), THEN the
            # legality lint —
            # refusal priority identical to load_cases.
            orun._admit_case(ctx, staged, doc, cid)
        except orun.OracleCaseError as exc:
            return {"armed": False, "refusal": str(exc)}
        except (yaml.YAMLError, OSError) as exc:
            return {"armed": False,
                    "refusal": f"case doc unreadable: {exc}"}
        out_dir.mkdir(parents=True, exist_ok=True)
        from _common import atomic_write_text
        atomic_write_text(target, staged.read_text(encoding="utf-8"))
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError as exc:
            print(f"[kunglao-agent] mint_oracle_case WARN (fail-open): "
                  f"staging cleanup left {staged} "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
    try:
        from kunglao_log import emit
        emit(ws, actor="worker:mint_oracle_case",
             action="oracle_case_minted",
             claim=cid,
             detail=json.dumps({"actor": actor, "path": str(target)},
                               sort_keys=True, ensure_ascii=False))
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        # noqa: BLE001 — observability never gates arming
        print(f"[kunglao-agent] mint_oracle_case WARN (fail-open): "
              f"arming event emit failed ({type(exc).__name__}: {exc})",
              file=sys.stderr)
    try:  # the loop's growth-loop bookkeeping event (the case is armed)
        import event_loop
        event_loop._emit_quiet(ws, "mint.oracle", {"case": cid},
                               log_actor="event_loop", log_action="info")
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        # noqa: BLE001 — observability never gates
        print(f"[kunglao-agent] mint_oracle_case WARN (fail-open): "
              f"mint.oracle emit failed ({type(exc).__name__}: {exc})",
              file=sys.stderr)
    return {"armed": True, "path": str(target)}


def tempfile_staging(ws: Path, cid: str) -> str:
    """A staging path OUTSIDE the bank (a refused doc must never be
    visible to a concurrent load_cases). Unique per process and per
    call: two concurrent mints of one case id never share a staged
    name, so one mint's write/unlink window can neither clobber nor
    unlink another mint's doc mid-admission."""
    import tempfile
    from uuid import uuid4
    return str(Path(tempfile.gettempdir()) / (
        f"kunglao-case-stage-{cid}.{os.getpid()}.{uuid4().hex[:8]}.yaml"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="mint-oracle: validate + arm one model-authored "
                    "oracle case (the machine never authors)")
    ap.add_argument("--ws", required=True)
    ap.add_argument("--case-file", required=True,
                    help="the model-authored case YAML")
    ap.add_argument("--pending", action="store_true",
                    help="print the judgeable-sub-goal trigger surface")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.pending:
        rows = pending(Path(args.ws))
        print(json.dumps(rows, ensure_ascii=False, indent=2)
              if args.json else
              "\n".join(f"PENDING {r['claim']}: {r['pq']}" for r in rows)
              or "OK: every judgeable sub-goal has an instrument")
        return 0
    doc = yaml.safe_load(Path(args.case_file).read_text(encoding="utf-8"))
    out = mint(Path(args.ws), doc)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json
          else ("ARMED " + str(out.get("path"))
                if out.get("armed") else "REFUSED: " + str(out.get("refusal"))))
    return 0 if out.get("armed") else 1


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
