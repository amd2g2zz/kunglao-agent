# -*- coding: utf-8 -*-
"""rlvr/settlement_scorer.py — the settlement scorer's deterministic
stack (the informed-scorer contract, issue 1281).

The settler is an INFORMED scorer now: its input doc carries the actual
worker steps (raw artifacts as path + sha256), the redteam verification
result (the sole canonical record), the q-cell history at the workspace
(how similar steps scored — the pricing reference, no arm keys), and
the rules table. What it still NEVER carries: the producer's
self-report narrative (notes/, worker-status, verify-note, fact
conclusions, the verdict conclusion) and the arm-identity attribution
face (which method family produced the step — kept blind; the arm-bias
motive stands).

Mechanical properties this module keeps:

1. THE INFORMED INPUT CONTRACT. ``informed_input`` builds the doc from
   the caller-supplied step window: a refused narrative path raises
   BEFORE any read; a legal build opens exactly the listed artifacts
   (never scans the workspace itself — the caller owns the scan).
   Case-folded comparisons — the dev filesystem is case-insensitive.

2. THE WRITE-SIDE GATE IS SEPARATE (issue 1279). Validation here is
   deterministic (schema/citations/step binding); the ``settler:<id>``
   identity verification and every ledger write ride
   ``rlvr.settlement_gate`` — the ONE settlement entrance. This module
   never writes a ledger row on its own.

3. THE VALIDATOR STACK IS REUSED, NOT REIMPLEMENTED. ``apply_ruling``
   routes through scalar.validate_verdict_doc (citation wall -> rail
   clamp -> oracle lock + anti-surrender floor) and
   scalar.apply_trajectory_settlement (fail-closed write; the ledger's
   core-minus-ts dedupe keeps an identical re-application
   byte-identical). Zero-judgment module: no sampling slot, no model
   call, no narrative field in the input doc.
"""
from __future__ import annotations

import json
import posixpath
from pathlib import Path

from _common import sha256_file
from rlvr import scalar

#: the input-doc schema stamp — the informed contract (rewritten from
#: the superseded artifact-blind shape)
SETTLEMENT_INPUT_SCHEMA = "informed-settlement-input/1"

#: the verdict doc's schema stamp (the ruling face the scorer validates)
VERDICT_SCHEMA = "settlement-verdict/1"

#: the registered emit word for the ruling face — one row per ruling,
#: settled or refused (observability only)
RULING_ACTION = "settlement_ruled"

#: the refusal-rail vocabulary: WHICH deterministic rail stopped the
#: ruling (doc gate before the validator; citation wall / verdict-doc
#: shape inside the validator; the ledger write itself on a duplicate or
#: missing rollout)
RAIL_DOC_GATE = "doc_gate"
RAIL_CITATION_WALL = "citation_wall"
RAIL_VERDICT_DOC = "verdict_doc"
RAIL_LEDGER_WRITE = "ledger_write"

#: excluded faces — the NARRATIVE wall (issue 1281: shrunk — the redteam
#: verification record is now a legitimate scorer input; the old FAIL
#: notes and worker/verify narratives stay denied). ACT-side the
#: rt_read_barrier hook owns the same posture; doc-side here.
EXCLUDED_DIRS = ("facts/", "notes/")
EXCLUDED_PREFIXES = (
    "runs/worker-status-", "runs/verification-",
    # engine/runtime bookkeeping that shares the widened roots is never
    # a raw artifact the settler may rule over — runtime logs, the
    # settlement machinery's own inputs/rulings/sidecars (a doc citing
    # itself would be circular), the launch stash, the maker's
    # plan/planning narrative (producer narrative, not raw evidence),
    # and the remaining engine ledgers/stores.
    "runs/logs/", "runs/settlement", "runs/dispatch-launch-",
    "runs/plan-", "runs/rollouts/", "runs/user-signals/",
    "runs/chain-plan/", "runs/round-strategy", "runs/round-verdict/",
    "runs/orphan-archive/", "runs/posterior/",
)
EXCLUDED_SUFFIXES = ("-verify-note.md", ".lock", ".log")
#: producer raw-artifact faces under runs/ — the ONLY runs/ paths the
#: widened scan may surface. Everything else under runs/ is engine/runtime
#: state or maker narrative: default-deny (see _runs_face) so new mutable
#: engine files never leak into a settlement input.
RAW_RUNS_PREFIXES = (
    "runs/verify-", "runs/action-step-", "runs/probes/",
    "runs/distill-candidates/", "runs/dump-", "runs/dumps/",
)
#: engine-owned runs/ files (by basename; case-folded) the widened scan
#: can surface beside raw producer artifacts — ledgers, projections and
#: state stores, never evidence.
EXCLUDED_RUNS_BASES = {
    "dispatch-ledger.jsonl": "the dispatch ledger",
    "claims-provenance.jsonl": "the claims provenance ledger",
    "face-spans.jsonl": "the face-span ledger",
    "gate-telemetry.jsonl": "gate telemetry",
    "telemetry.jsonl": "the telemetry ledger",
    "progress-narrative.jsonl": "the progress narrative",
    "rollout-chains.jsonl": "the rollout-chain ledger",
    "signals.jsonl": "the signal ledger",
    "t2-queue.json": "the T2 priority queue",
    "policy-state.json": "the policy-state projection",
    "posteriors.yaml": "the posterior store",
    "oracle-status.json": "the oracle status face",
    "mission_ledger.yaml": "the mission ledger",
    "env-state.json": "the environment state",
    "learning-key.json": "the learning channel state",
    "llm-prior.json": "the LLM prior store",
    "learnings-queue.json": "the learnings queue",
    "infeasible-state.json": "the infeasible-state projection",
    "tool-errors.json": "the tool-error hysteresis state",
    "write-blocks.json": "the write-block state",
    "planning-actions.jsonl": "the planning-action ledger",
    "timeline.jsonl": "the timeline ledger",
    "terminal-delivery.json": "the terminal delivery record",
    "gate-rejections.jsonl": "the gate-rejection sidecar",
    "notes-due.yaml": "the owed-notes queue",
    "zero-output-fingerprint.json": "the zero-output circuit state",
}
EXCLUDED_FILES = {
    # the arm-identity attribution face stays denied whole (issue 1281:
    # the arm-bias motive stands) — the row carries WHICH arm produced
    # a step; the doc's own cell_history carries signature aggregates
    # without it
    "runs/experience.jsonl": "the arm-identity learning face",
    "evidence/verdict.json": "the verdict conclusion",
}
#: the pre-consolidation learning faces — denied by BASENAME (the
#: rt_read_barrier hook's posture): the files may still exist on disk in
#: old workspaces (an un-migrated rel is workspace data to clean by
#: hand), and a citation of either path is still a learning-face leak.
EXCLUDED_LEGACY_BASES = {
    "q-cell-log.jsonl": "the q-cell learning face (arm values)",
    "method-family-log.jsonl": "the method-family learning face",
}
#: basename view — the rules table may live outside the ws
EXCLUDED_FILE_BASES = {k.rsplit("/", 1)[-1]: v
                       for k, v in EXCLUDED_FILES.items()}
EXCLUDED_FILE_BASES.update(EXCLUDED_LEGACY_BASES)


def _norm_rel(path) -> str:
    s = str(path or "").replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    return s.strip("/")


def _gate_rel(path) -> str | None:
    """Lexically normalized, relative form of a path for the exclusion
    scan (no filesystem access). None when empty, absolute, or escaping
    upward — the gate refuses those outright."""
    s = str(path or "").replace("\\", "/").strip()
    if not s or s.startswith("/"):
        return None
    norm = posixpath.normpath(s)
    if norm.startswith(".."):
        return None
    return norm.strip("/")


def _housekeeping_face(rel: str, low: str, base: str) -> str | None:
    """Widened-scan housekeeping guard: hidden engine state, python
    bytecode caches, and engine-owned runs/ ledgers/stores are never
    raw artifacts. Kept out of excluded_face so the single filter's
    branch budget stays within the lint limit."""
    if any(part.startswith(".") for part in low.split("/")):
        return f"{rel} (hidden engine bookkeeping)"
    if "__pycache__" in low.split("/"):
        return f"{rel} (python bytecode cache)"
    if low.startswith("runs/") and "/" not in low[len("runs/"):] \
            and base in EXCLUDED_RUNS_BASES:
        return f"{rel} ({EXCLUDED_RUNS_BASES[base]})"
    return None


def _runs_face(rel: str, low: str) -> str | None:
    """Default-deny for the widened runs/ root: after the explicit
    exclusions ran, only declared producer raw-artifact faces survive
    (verify outputs/scripts, action-step dumps, probes, distill
    candidates, dump-* files, top-level runs/*.py). Any other runs/ path
    — including new mutable engine state files — is excluded."""
    if not low.startswith("runs/"):
        return None
    if low.startswith(RAW_RUNS_PREFIXES):
        return None
    tail = low[len("runs/"):]
    if "/" not in tail and tail.endswith(".py"):
        return None
    return f"{rel} (engine/runtime state)"


def excluded_face(rel) -> str | None:
    """The exclusion reason for a workspace-relative path, else None.

    Case-FOLDED (the dev filesystem is case-insensitive — a case alias
    must land on the same refusal). The single source for BOTH refusal
    points (builder and settlement gate)."""
    rel = _norm_rel(rel)
    if not rel:
        return None
    low = rel.lower()
    if low == "facts" or low.startswith("facts/"):
        return f"{rel} (maker conclusions)"
    if low == "notes" or low.startswith("notes/"):
        return f"{rel} (producer narrative)"
    for prefix in EXCLUDED_PREFIXES:
        if low.startswith(prefix):
            return f"{rel} (worker/verifier narrative)" \
                if prefix.startswith(("runs/worker-status-",
                                      "runs/verification-")) \
                else f"{rel} (engine/planning housekeeping)"
    for suffix in EXCLUDED_SUFFIXES:
        if low.endswith(suffix):
            return f"{rel} (worker verify note)" \
                if suffix == "-verify-note.md" else f"{rel} (runtime log/lock)"
    if low in EXCLUDED_FILES:
        return f"{rel} ({EXCLUDED_FILES[low]})"
    base = low.rsplit("/", 1)[-1]
    if base in EXCLUDED_LEGACY_BASES:
        return f"{rel} ({EXCLUDED_LEGACY_BASES[base]})"
    face = _housekeeping_face(rel, low, base)
    return face if face is not None else _runs_face(rel, low)


def _ws_rel(target, ws: Path) -> str:
    """Workspace-relative posix path; refuses targets outside the ws."""
    t = Path(str(target))
    base = t if t.is_absolute() else (ws / t)
    try:
        return base.resolve().relative_to(ws.resolve()).as_posix()
    except (ValueError, OSError) as exc:
        raise ValueError(
            f"settlement input: {target} is outside the workspace"
        ) from exc


def _excluded_in_path(norm) -> str | None:
    """Exclusion scan for paths allowed OUTSIDE the workspace (the rules
    table may be repo-side): no excluded FACE segment anywhere, and the
    basename may not be a denied file (case-folded)."""
    low = str(norm or "").replace("\\", "/").lower()
    if not low:
        return None
    for part in low.split("/"):
        if part in ("notes", "facts"):
            return f"{norm} (contains a {part}/ face segment)"
    base = low.rsplit("/", 1)[-1]
    if base in EXCLUDED_FILE_BASES:
        return f"{norm} ({EXCLUDED_FILE_BASES[base]})"
    if base.startswith(("worker-status-", "verification-")):
        return f"{norm} (worker/verifier narrative)"
    if base.endswith("-verify-note.md"):
        return f"{norm} (worker verify note)"
    return None


def cell_history(ws, *, limit: int = 64) -> list[dict]:
    """The q-cell history aggregates the doc carries as the pricing
    reference: per scenario signature {n, mean_reward} over the sealed
    step-reward rows — NO arm keys (the arm-identity face stays denied),
    NO raw rows. Sorted by signature for byte-determinism; empty on an
    unreadable ledger (the pricing reference is context, never a gate)."""
    del limit
    try:
        from rlvr import learning_seal as _seal
        from rlvr import consolidated_ledger as _cl
        from rlvr import q_cells
        rows = _seal.trusted_rows(
            _cl.read(ws, "experience", schema_prefix="q-cell-obs"),
            op="rlvr.settlement_scorer.cell_history")
        agg: dict[str, list[float]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("credit_kind") or "") \
                    != q_cells.CREDIT_KIND_STEP_REWARD:
                continue
            try:
                r = float(row.get("credit"))
            except (TypeError, ValueError):
                continue
            sig = str(row.get("signature_hash") or "")
            if sig:
                agg.setdefault(sig, []).append(r)
        return [{"signature_hash": sig, "n": len(vals),
                 "mean_reward": round(sum(vals) / len(vals), 6)}
                for sig, vals in sorted(agg.items())]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        from kunglao_log import warn
        warn("rlvr.settlement_scorer.cell_history",
             f"{type(exc).__name__}: {exc}")
        return []


def _resolve_verification(ws, claim, verification):
    """The verification record to pin: an explicit path, else the
    claim's canonical redteam record when one exists (the informed
    default — the honest verify-less gap stays an explicit "")."""
    if verification is not None and verification != "" or verification:
        return verification
    try:
        import verifier_integrity as _vi
        for cand in _vi.canonical_records(str(claim)):
            if (ws / cand).is_file():
                return cand
    except ImportError as exc:
        from kunglao_log import warn
        warn("rlvr.settlement_scorer.verification",
             f"{claim}: {type(exc).__name__}: {exc}")
    return None


def _default_rules(rules_path):
    """The rules table to pin: an explicit path, else the repo-side
    settlement contract (the doc pins what the settler rules under)."""
    if rules_path is not None:
        return rules_path
    try:
        from rlvr import settlement_park as _park
        return _park.default_rules_path()
    except ImportError:
        return None


def _pin_artifact(ws, raw) -> dict:
    """One pinned artifact {path, sha256}; the builder raises at the
    boundary (excluded face, outside the ws, missing on disk)."""
    rel = _ws_rel(raw, ws)
    face = excluded_face(rel)
    if face:
        raise ValueError(f"settlement input: {rel} is excluded ({face})")
    p = ws / rel
    if not p.is_file():
        raise ValueError(f"settlement input: artifact missing: {rel}")
    return {"path": rel, "sha256": sha256_file(p)}


def _pin_rules(ws, rules_path) -> dict | None:
    """The pinned rules table {path, sha256} (absolute resolved path);
    the face scan + readability gates refuse what the settler cannot
    rule under."""
    norm = _norm_rel(posixpath.normpath(str(rules_path).replace("\\", "/")))
    face = _excluded_in_path(norm)
    if face:
        raise ValueError(
            f"settlement input: rules table excluded ({face})")
    rp = Path(rules_path)
    if not rp.is_file():
        raise ValueError(
            f"settlement input: rules table missing: {rules_path}")
    return {"path": str(rp.resolve()), "sha256": sha256_file(rp)}


def _doc(claim, step_id, question, arts, ver_block, ws, rules) -> dict:
    """The assembled informed doc (deterministic key order)."""
    return {
        "schema": SETTLEMENT_INPUT_SCHEMA,
        "claim": str(claim),
        "step_id": str(step_id),
        "question": str(question or ""),
        "artifacts": arts,
        "verification": ver_block,
        "cell_history": cell_history(ws),
        "rules": rules,
    }


def informed_input(ws, *, claim, step_id, artifact_paths,
                   verification=None, question="", rules_path=None) -> dict:
    """Build the INFORMED settler input doc.

    ``artifact_paths`` — the step's raw artifacts (workspace-relative or
    absolute-inside-ws paths; the exclusion scan filters). ``verification``
    — the redteam verification record (path + sha), pinned explicitly;
    None keeps the field empty (a verify-less ruling is the honest gap —
    the mint needs one, the ruling does not).

    Raises ValueError at the boundary — an empty claim, an empty step id,
    an empty artifact list (nothing to rule over), an excluded face
    (case-folded, resolved), an artifact outside the ws or missing on
    disk, an unreadable rules table. The builder never scans the
    workspace: it opens exactly the listed artifact paths (after the
    exclusion check). Deterministic: same arguments -> same bytes."""
    if not str(claim or "").strip():
        raise ValueError("settlement input: claim required")
    if not str(step_id or "").strip():
        raise ValueError("settlement input: step id required")
    ws = Path(ws)
    arts = [_pin_artifact(ws, raw) for raw in (artifact_paths or ())]
    if not arts:
        raise ValueError(
            "settlement input: at least one raw artifact is "
            "required — an empty window leaves the settler nothing to "
            "rule over")
    verification = _resolve_verification(ws, claim, verification)
    ver_block = None
    if verification:
        vrel = _ws_rel(verification, ws)
        vface = excluded_face(vrel)
        if vface:
            raise ValueError(
                f"settlement input: verification record excluded "
                f"({vface})")
        vp = ws / vrel
        if not vp.is_file():
            raise ValueError(
                f"settlement input: verification record missing: {vrel}")
        ver_block = {"path": vrel, "sha256": sha256_file(vp)}
    rules_path = _default_rules(rules_path)
    rules = _pin_rules(ws, rules_path) if rules_path else None
    return _doc(claim, step_id, question, arts, ver_block, ws, rules)


def _check_artifacts(arts: list) -> dict | None:
    """The artifact list's path wall + the evidence floor. None = ok,
    else the refusal dict."""
    for a in arts:
        raw = (str((a or {}).get("path") or "")
               if isinstance(a, dict) else str(a or ""))
        norm = _gate_rel(raw)
        if norm is None:
            return {"ok": False,
                    "reason": f"input: {raw} is absolute or escapes "
                              f"the workspace"}
        face = excluded_face(norm)
        if face:
            return {"ok": False,
                    "reason": f"input: {raw} is excluded ({face})"}
    if not arts:
        # the trust wall's evidence floor: a zero-artifact doc pins no
        # bytes, so a ruling over it cites nothing
        return {"ok": False,
                "reason": "input: at least one artifact is required — a "
                          "zero-evidence ruling cannot settle"}
    return None


def _check_verification(ver) -> str | None:
    """The verification block's shape wall. None = ok, else the reason."""
    if ver is None:
        return None
    if not isinstance(ver, dict) or not str(ver.get("path") or "").strip():
        return "input: verification block must carry a record path"
    norm = _gate_rel(str(ver.get("path") or ""))
    if norm is None:
        return ("input: verification record is absolute or escapes the "
                "workspace")
    face = excluded_face(norm)
    if face:
        return f"input: verification record excluded ({face})"
    return None


def check_input(input_doc) -> dict:
    """The settlement-side doc re-check: schema, claim, step id, at
    least one pinned artifact, the verification block's shape, and no
    excluded face among the artifacts — PATH checks, not string checks:
    artifact paths are lexically normalized (dot segments collapse;
    absolute/upward-escaping paths refuse) and case-folded before the
    scan, exactly like the builder's resolution; the rules path rides
    the same face scan. Returns ``{"ok", "reason"}`` — never raises;
    ok=False means nothing settles."""
    if not isinstance(input_doc, dict):
        return {"ok": False, "reason": "input: not a mapping"}
    if input_doc.get("schema") != SETTLEMENT_INPUT_SCHEMA:
        return {"ok": False,
                "reason": f"input: schema must be "
                          f"{SETTLEMENT_INPUT_SCHEMA}"}
    if not str(input_doc.get("claim") or "").strip():
        return {"ok": False, "reason": "input: claim required"}
    if not str(input_doc.get("step_id") or "").strip():
        return {"ok": False, "reason": "input: step id required"}
    arts = input_doc.get("artifacts")
    if not isinstance(arts, list):
        return {"ok": False, "reason": "input: artifacts must be a list"}
    floor = _check_artifacts(arts)
    if floor is not None:
        return floor
    ver_reason = _check_verification(input_doc.get("verification"))
    if ver_reason is not None:
        return {"ok": False, "reason": ver_reason}
    rules = input_doc.get("rules")
    if isinstance(rules, dict) and rules.get("path"):
        norm = _norm_rel(posixpath.normpath(
            str(rules.get("path")).replace("\\", "/")))
        face = _excluded_in_path(norm)
        if face:
            return {"ok": False,
                    "reason": f"input: rules table excluded ({face})"}
    return {"ok": True, "reason": None}


def assigned_artifacts(input_doc: dict) -> dict:
    """The pinned artifact map ``{path: sha256}`` the doc vouches for.
    Non-mapping entries are dropped — a contract-violating doc is the
    gate's loud refusal, never a raise from this face."""
    return {str(a.get("path") or ""): a.get("sha256")
            for a in (input_doc.get("artifacts") or ())
            if isinstance(a, dict)}


def _refusal_rail(reason, validation) -> str:
    """WHICH rail stopped the ruling, from the validator stack's own
    result: citation-wall errors first, any other validator error next,
    otherwise the ledger write face (duplicate / unknown rollout)."""
    errors = [str(e) for e in ((validation or {}).get("errors") or [])]
    if any("unresolved citations" in e for e in errors):
        return RAIL_CITATION_WALL
    if errors:
        return RAIL_VERDICT_DOC
    return RAIL_LEDGER_WRITE


def _emit_ruling(ws, input_doc, *, settled: bool, reason, refusal_rail,
                 validation=None) -> None:
    """One loud row per settlement ruling (observability only).

    The verdict tier (the rail class), the deterministic check states,
    the settler identity and the refusal reason ride the detail JSON;
    a refusal also names its rail in ``matched_rule``. Fail-open: a
    logging failure never changes a score."""
    if ws is None:
        return
    doc = input_doc if isinstance(input_doc, dict) else {}
    if validation is None:
        citation_wall = "not_reached"
    elif any("unresolved citations" in str(e)
             for e in (validation.get("errors") or [])):
        citation_wall = "fail"
    else:
        citation_wall = "pass"
    detail = {
        "settled": bool(settled),
        "tier": validation.get("tier") if validation else None,
        "reward": validation.get("reward") if validation else None,
        "step_id": str(doc.get("step_id") or ""),
        "citation_wall": citation_wall,
        "oracle_locked": bool(validation.get("locked")) if validation
        else False,
        "anti_surrender_floor": bool(validation.get("floor_applied"))
        if validation else False,
        "rail_clamped": bool(validation.get("capped")) if validation
        else False,
        "reason": str(reason) if reason else None,
        "refusal_rail": refusal_rail,
    }
    try:
        import kunglao_log  # noqa: PLC0415 — lazy: keeps the module import-light

        kunglao_log.emit(ws, "rlvr.settlement_scorer", RULING_ACTION,
                         claim=str(doc.get("claim") or "") or None,
                         matched_rule=refusal_rail,
                         detail=json.dumps(detail, sort_keys=True,
                                           ensure_ascii=False))
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # never breaks the ruling
        from kunglao_log import warn  # noqa: PLC0415

        warn("rlvr.settlement_scorer",
             f"{RULING_ACTION} emit failed: {exc}")


def apply_ruling(ws, rollout_id, verdict_doc, *, input_doc,
                 oracle_verdict, has_reproducible_evidence,
                 claim="", now=None) -> dict:
    """Settle one ruling through the deterministic stack. THE CALLER IS
    THE GATE (rlvr.settlement_gate) — the identity verification and the
    write-side convergence live there; this face is the mechanical
    validator + ledger write only.

    Order: the doc gate first (a bad input doc settles NOTHING — an
    ``input: ...`` reason), then the reused validator stack (fail-closed:
    an invalid verdict writes nothing). Never raises on contract
    violations. Every ruling lands one ``settlement_ruled`` row (the
    refusal names its rail)."""
    if ws is None:
        # no workspace, no ledger to log into — the refusal stands alone
        return {"settled": False, "reason": "input: workspace required"}
    gate = check_input(input_doc)
    if not gate["ok"]:
        _emit_ruling(ws, input_doc, settled=False, reason=gate["reason"],
                     refusal_rail=RAIL_DOC_GATE)
        return {"settled": False, "reason": gate["reason"]}
    res = scalar.apply_trajectory_settlement(
        Path(ws), rollout_id, verdict_doc, oracle_verdict=oracle_verdict,
        has_reproducible_evidence=has_reproducible_evidence,
        assigned_dispatch_ids=input_doc.get("dispatch_ids") or (),
        extra_resolvable=assigned_artifacts(input_doc),
        now=now)
    _emit_ruling(ws, input_doc, settled=bool(res.get("settled")),
                 reason=res.get("reason"),
                 refusal_rail=(None if res.get("settled")
                               else _refusal_rail(res.get("reason"),
                                                  res.get("validation"))),
                 validation=res.get("validation"))
    return res


#: the rubric-revision request doc the settler authors (the grader's
#: only calibration surface)
RUBRIC_REQUEST_SCHEMA = "rubric-revision-request/1"


def author_rubric_revision(ws, doc) -> dict:
    """The settler's rubric authoring path: validate the request doc
    (schema, non-empty grader identity, pattern/delta/evidence refs) and
    hand it to the mechanically gated rail (``rlvr.rubric``) — the
    three-consecutive settlements + redteam/evidence corroboration +
    cooldown gate refuses anything the records do not support, and a
    maker/worker identity is refused outright. Returns the rail's
    receipt (never raises)."""
    import json as _json  # noqa: PLC0415 — boundary serialization check

    if not isinstance(doc, dict):
        return {"ok": False, "reason": "rubric request must be a JSON "
                                       "mapping"}
    if str(doc.get("schema") or "") != RUBRIC_REQUEST_SCHEMA:
        return {"ok": False,
                "reason": f"rubric request schema must be "
                          f"{RUBRIC_REQUEST_SCHEMA!r}"}
    identity = str(doc.get("identity") or "").strip()
    if not identity:
        return {"ok": False,
                "reason": "identity: the settler's grader identity is "
                          "required (no anonymous calibration)"}
    from rlvr import rubric  # noqa: PLC0415 — the version rail
    try:
        _json.dumps(doc.get("delta"))
    except (TypeError, ValueError) as exc:
        return {"ok": False,
                "reason": f"delta must be JSON-serializable "
                          f"({type(exc).__name__})"}
    return rubric.author_revision(
        ws, identity=identity, pattern=str(doc.get("pattern") or ""),
        delta=doc.get("delta"), evidence_refs=doc.get("evidence_refs"),
        reason=str(doc.get("reason") or ""))


def main(argv=None) -> int:  # pragma: no cover — operator CLI
    import argparse  # noqa: PLC0415
    import json  # noqa: PLC0415

    ap = argparse.ArgumentParser(
        prog="rlvr.settlement_scorer",
        description="settlement scorer rails + the settler rubric path "
                    "(no settlement write face: rulings book only "
                    "through rlvr.settlement_gate)")
    ap.add_argument("workspace")
    ap.add_argument("--rubric-revision", metavar="JSON",
                    help="the rubric-revision-request/1 doc to author")
    args = ap.parse_args(argv)
    if not args.rubric_revision:
        print(__doc__)
        return 0
    from pathlib import Path as _Path  # noqa: PLC0415
    try:
        doc = json.loads(
            _Path(args.rubric_revision).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"settlement_scorer: unreadable rubric request: {exc}")
        return 2
    res = author_rubric_revision(_Path(args.workspace), doc)
    print(json.dumps(res, ensure_ascii=False, sort_keys=True))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":  # pragma: no cover — library module
    raise SystemExit(main())
