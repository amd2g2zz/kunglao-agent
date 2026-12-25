# -*- coding: utf-8 -*-
"""rlvr/settlement_scorer.py — the BLIND settlement entry (issue-687).

Credit is the reward: whoever shapes the settlement input shapes the
credit, so settlement over the producer's own output is a
reward-hacking surface. This module is the settlement subagent's only
door in — three mechanical properties:

SHIPPING STATUS (issue-802): WIRED. The production writer + consumer live in
``rlvr.settlement_wire`` — the stop face parks ``settler_input`` docs
(``runs/settlement-input-<claim>.json``) filtered through the same
exclusion wall, and ``settlement_wire.settle_parked`` settles the
ruling through THIS module (the blind gate -> the validator stack ->
the ledger), mints the claim through ``claims_store.apply`` (the
issues-800/809 contract: a PROVEN mint resolves to a PASSED verification
record), and stamps the ``settlement-wire/1`` liveness rows. The
unblinded ``settle_step`` judgment has no production reader — the
production stop face is blind-only; the mechanical hash-only
bookkeeping stays at the boundary in every mode.

1. THE BLIND INPUT CONTRACT. ``settler_input`` builds from a WHITELIST
   (raw step artifacts as path + sha256, the claim/question, the rules
   table as path + sha256). Producer narrative (notes/, worker-status,
   verification/verify-note records, fact conclusions, the verdict
   conclusion) and the policy learning faces
   (the method-family and q-cell learning faces, and since #721
   the consolidated runs/experience.jsonl carrying the q-cell arm
   values) are excluded BY CONSTRUCTION: a refused path raises BEFORE
   any read; a legal build opens exactly the listed artifacts (never
   scans the workspace). Case-folded comparisons — the dev filesystem
   is case-insensitive.

2. IDENTITY. Every input doc carries a non-empty settler identity (the
   dual_gate verifier-identity discipline: no named grader, no settle).
   ``check_blind_input`` re-enforces schema/identity/claim and the
   normalized excluded-face scan (artifacts AND rules) at the
   SETTLEMENT — a hand-built doc cannot smuggle what the builder refuses.

3. THE VALIDATOR STACK IS REUSED, NOT REIMPLEMENTED. ``settle_blind``
   routes through scalar.validate_verdict_doc (citation wall -> rail
   clamp -> oracle lock + anti-surrender floor) and
   scalar.apply_trajectory_settlement (fail-closed write; the ledger's
   core-minus-ts dedupe keeps an identical re-application
   byte-identical). Zero-judgment module: no sampling slot, no model
   call, no narrative field in the input doc.

The grader pays: ``record_settler_cost`` closes the settler act's own
transition (action_type ``settle``) so r_incr = ALPHA*dPhi -
LAMBDA*cost_t books its tokens/seconds like any producer act's; the
launch stash is the billing guard (no stash -> no row; first close
consumes it — a re-run cannot double-bill).
"""
from __future__ import annotations

import json
import posixpath
from pathlib import Path

from _common import sha256_file
# (the rlvr.incremental_reward import is CUT with the settler-cost
# booking — #1105: the trajectory ledger is frozen)
from rlvr import scalar

#: the input-doc schema stamp — settle_blind refuses any other shape
SETTLEMENT_INPUT_SCHEMA = "blind-settlement-input/1"

#: the settle act's action_type: its launch stash namespace (and the
#: cost row's identity) stays scoped away from dispatch/verify stashes
SETTLE_ACTION_TYPE = "settle"

#: the registered emit word for the ruling face — one row per
#: settle_blind ruling, settled or refused (observability only)
RULING_ACTION = "settlement_ruled"

#: the refusal-rail vocabulary: WHICH deterministic rail stopped the
#: ruling (blind gate before the validator; cost binding before the
#: ledger; citation wall / verdict-doc shape inside the validator; the
#: ledger write itself on a duplicate or missing rollout)
RAIL_BLIND_GATE = "blind_gate"
RAIL_COST_BINDING = "cost_binding"
RAIL_CITATION_WALL = "citation_wall"
RAIL_VERDICT_DOC = "verdict_doc"
RAIL_LEDGER_WRITE = "ledger_write"

#: excluded faces — mirrored from hooks/rt_read_barrier.py's deny list
#: (ACT-side there, doc-side here; cross-pin: test_blind_settlement_687)
EXCLUDED_DIRS = ("facts/", "notes/")
EXCLUDED_PREFIXES = (
    "runs/worker-status-", "runs/verification-", "runs/verify-redteam-",
    # F2/K3 widened scan (evidence/ + runs/ + scripts/): engine/runtime
    # bookkeeping that shares the widened roots is never a raw artifact
    # the settler may rule over — runtime logs, the settlement machinery's
    # own inputs/rulings/sidecars (a doc citing itself would be circular),
    # the launch stash, the maker's plan/planning narrative (producer
    # narrative, not raw evidence), and the remaining engine ledgers/stores.
    "runs/logs/", "runs/settlement", "runs/dispatch-launch-",
    "runs/plan-", "runs/rollouts/", "runs/user-signals/",
    "runs/chain-plan/", "runs/round-strategy", "runs/round-verdict/",
    "runs/orphan-archive/", "runs/posterior/",
)
EXCLUDED_SUFFIXES = ("-verify-note.md", ".lock", ".log")
#: producer raw-artifact faces under runs/ — the ONLY runs/ paths the
#: widened scan may surface. Everything else under runs/ is engine/runtime
#: state or maker narrative (dispatch/rollout timers, distill trigger,
#: strategy log, value weights, policy/event-loop state, launch stashes,
#: dispatch decisions, ...): default-deny (see _runs_face) so new mutable
#: engine files never leak into a blind settlement input.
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
    # issue-1004 R3: the q-cell arm values ride the consolidated
    # learning feed — the whole file joins the wall (its transition
    # rows are reward-bearing policy feedback too)
    "runs/experience.jsonl": "the consolidated learning feed (#721)",
    "evidence/verdict.json": "the verdict conclusion",
}
#: the pre-consolidation learning faces — denied by BASENAME (the
#: rt_read_barrier hook's posture): the files may still exist on disk in
#: old workspaces (the retire CLI is retired, rc7 s0c — an un-migrated
#: rel is workspace data to clean by hand), and a citation of either
#: path is still a learning-face leak. Basename-keyed so ANY location
#: with the basename refuses, matching the hook's deny list exactly.
EXCLUDED_LEGACY_BASES = {
    "q-cell-log.jsonl": "the q-cell learning face (arm values)",
    "method-family-log.jsonl": "the method-family learning face",
}
#: basename view — the rules table may live outside the ws (the derived
#: view plus the pre-consolidation learning faces, so BOTH faces refuse
#: the same basename set)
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
                                      "runs/verification-",
                                      "runs/verify-redteam-")) \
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
            f"blind settlement input: {target} is outside the workspace"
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


def settler_input(ws, *, claim, artifact_paths, identity,
                  question="", rules_path=None) -> dict:
    """Build the BLIND settler input (path + sha256 artifacts only).

    Raises ValueError at the boundary — empty identity, empty claim, an
    empty artifact list (nothing to rule over), an excluded face
    (case-folded, resolved), an artifact outside the ws or missing on
    disk, an unreadable rules table. The rules pin is the RESOLVED
    ABSOLUTE path (a slash-stripped normalized string is unresolvable).
    The builder never scans the workspace: it opens exactly the listed
    artifact paths (after the exclusion check). Deterministic: same
    arguments -> same bytes."""
    ident = str(identity or "").strip()
    if not ident:
        raise ValueError("blind settlement input: settler identity "
                         "required (verifier-identity)")
    if not str(claim or "").strip():
        raise ValueError("blind settlement input: claim required")
    ws = Path(ws)
    artifacts = []
    for raw in artifact_paths or ():
        rel = _ws_rel(raw, ws)
        face = excluded_face(rel)
        if face:
            raise ValueError(
                f"blind settlement input: {rel} is excluded ({face})")
        p = ws / rel
        if not p.is_file():
            raise ValueError(
                f"blind settlement input: artifact missing: {rel}")
        artifacts.append({"path": rel, "sha256": sha256_file(p)})
    if not artifacts:
        raise ValueError(
            "blind settlement input: at least one raw artifact is "
            "required — an empty window leaves the settler nothing to "
            "rule over")
    rules = None
    if rules_path:
        # repo-side policy path: face-scan the normalized path (never
        # the workspace bounding — a notes/-shaped rules path refuses)
        norm = _norm_rel(posixpath.normpath(
            str(rules_path).replace("\\", "/")))
        face = _excluded_in_path(norm)
        if face:
            raise ValueError(
                f"blind settlement input: rules table excluded ({face})")
        rp = Path(rules_path)
        if not rp.is_file():
            raise ValueError(
                f"blind settlement input: rules table missing: "
                f"{rules_path}")
        # the pin is the RESOLVED ABSOLUTE path: the normalized form
        # dropped the leading slash, leaving a string that was neither
        # absolute nor workspace-relative — the settler could not open
        # the table it is required to rule under.
        rules = {"path": str(rp.resolve()), "sha256": sha256_file(rp)}
    return {
        "schema": SETTLEMENT_INPUT_SCHEMA,
        "identity": ident,
        "claim": str(claim),
        "question": str(question or ""),
        "artifacts": artifacts,
        "rules": rules,
    }


def check_blind_input(input_doc) -> dict:
    """The settlement-side blind re-check: schema, identity, claim, at
    least one pinned artifact, and no excluded face among the artifacts —
    PATH checks, not string
    checks: artifact paths are lexically normalized (dot segments
    collapse; absolute/upward-escaping paths refuse) and case-folded
    before the scan, exactly like the builder's resolution; the rules
    path rides the same face scan. Returns ``{"ok", "reason"}`` — the
    gate never raises; ok=False means nothing settles."""
    if not isinstance(input_doc, dict):
        return {"ok": False, "reason": "input: not a mapping"}
    if input_doc.get("schema") != SETTLEMENT_INPUT_SCHEMA:
        return {"ok": False,
                "reason": f"input: schema must be "
                          f"{SETTLEMENT_INPUT_SCHEMA}"}
    if not str(input_doc.get("identity") or "").strip():
        return {"ok": False, "reason": "input: settler identity required"}
    if not str(input_doc.get("claim") or "").strip():
        return {"ok": False, "reason": "input: claim required"}
    arts = input_doc.get("artifacts")
    if not isinstance(arts, list):
        return {"ok": False, "reason": "input: artifacts must be a list"}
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
        # bytes, so a ruling over it cites nothing — and an empty
        # citation list settles full credit (the review probe). The
        # writer refuses an empty window; the gate must too, or a
        # hand-crafted doc routes around the writer.
        return {"ok": False,
                "reason": "input: at least one artifact is required — a "
                          "zero-evidence ruling cannot settle"}
    rules = input_doc.get("rules")
    if isinstance(rules, dict) and rules.get("path"):
        norm = _norm_rel(posixpath.normpath(
            str(rules.get("path")).replace("\\", "/")))
        face = _excluded_in_path(norm)
        if face:
            return {"ok": False,
                    "reason": f"input: rules table excluded ({face})"}
    return {"ok": True, "reason": None}


def record_settler_cost(ws, claim, *, tokens=0.0, seconds=0.0,
                        outcome="SUCCESS", attempt_id="") -> dict | None:
    """Book the settler act's own run cost into the transition ledger —
    cost_t (tokens/COST_TOKENS_DIV + seconds/COST_SECONDS_DIV) lands in
    this row's r_incr, so the grader is priced like any producer act.
    Scoped action_type keeps the settle stash apart from dispatch/verify
    stashes; no stash -> no row (fail-loud), first close consumes the
    stash — a re-run cannot double-bill. None when nothing was booked.

    CUT (#1105, owner ruling 2026-11-28): the transition-ledger booking
    is part of the trajectory-credit layer and is FROZEN — the
    ir.append_transition call is removed, nothing is booked. The face
    stays a no-op so settle_blind's receipt shape is unchanged
    (``settler_cost: None``)."""
    return None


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
    logging failure never changes a score (the envelope mirrors the
    rlvr fail-open posture; a missing workspace emits nothing)."""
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
        "identity": str(doc.get("identity") or ""),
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


def assigned_artifacts(input_doc: dict) -> dict:
    """The parked artifact map ``{path: sha256}`` the assignment vouches
    for. Non-mapping entries are dropped — a contract-violating doc is
    the blind gate's loud refusal, never a raise from this face."""
    return {str(a.get("path") or ""): a.get("sha256")
            for a in (input_doc.get("artifacts") or ())
            if isinstance(a, dict)}


def settle_blind(ws, rollout_id, verdict_doc, *, input_doc,
                 oracle_verdict, has_reproducible_evidence,
                 claim="", cost_tokens=0.0, cost_seconds=0.0,
                 attempt_id="", now=None) -> dict:
    """Settle one trajectory through the blind entry.

    Order: the blind gate first (a bad input doc settles NOTHING — an
    ``input: ...`` reason), then the reused validator stack (fail-closed:
    an invalid verdict writes nothing). Cost books after the gate
    whenever claim+cost are supplied — the run happened even when the
    verdict failed validation (cost is telemetry truth, credit is not);
    the row's outcome names the result (SUCCESS iff the ledger row
    landed, SETTLE-DENIED otherwise) and ``attempt_id`` keeps the
    stale-attempt guard usable. Cost without a claim, and a missing
    workspace, refuse loudly. Never raises on contract violations. Every
    ruling lands one ``settlement_ruled`` row (the refusal names its
    rail)."""
    if ws is None:
        # no workspace, no ledger to log into — the refusal stands alone
        return {"settled": False, "reason": "input: workspace required"}
    gate = check_blind_input(input_doc)
    if not gate["ok"]:
        _emit_ruling(ws, input_doc, settled=False, reason=gate["reason"],
                     refusal_rail=RAIL_BLIND_GATE)
        return {"settled": False, "reason": gate["reason"]}
    if (cost_tokens or cost_seconds) and not str(claim or "").strip():
        reason = ("input: settler cost requires the claim it "
                  "settles (a silent drop would hide spend)")
        _emit_ruling(ws, input_doc, settled=False, reason=reason,
                     refusal_rail=RAIL_COST_BINDING)
        return {"settled": False, "reason": reason}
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
    if str(claim or "").strip() and (cost_tokens or cost_seconds):
        res["settler_cost"] = record_settler_cost(
            ws, claim, tokens=cost_tokens, seconds=cost_seconds,
            outcome="SUCCESS" if res.get("settled") else "SETTLE-DENIED",
            attempt_id=attempt_id)
    return res


#: the rubric-revision request doc the settler authors (the blind
#: grader's only calibration surface)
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
        description="blind settlement rails + the settler rubric path")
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
