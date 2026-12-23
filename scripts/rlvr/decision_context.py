# -*- coding: utf-8 -*-
"""rlvr/decision_context.py — O(c), the decision-context slice.

The bounded environment state a chain decision reads — the field groups
a decision's outcome depends on and NOTHING else (D1):

  1. ``hypothesis``        the claim's open hypotheses (the bets that
                           name what a worker is being sent into);
  2. ``evidence``          verified evidence strength — the facts
                           citing the claim, of which the verified are
                           the certified terminal ones (the same
                           certification face the anchor's ``fv=`` dim
                           reads);
  3. ``dependencies``      dependency closure readiness — every parent
                           in claim_deps.yaml terminal in the register
                           (fail-closed readiness: an absent or
                           non-terminal parent blocks, never assumed);
  4. ``negative_knowledge`` prior attempts and outcomes for this
                           claim's situation — settled chains per
                           (claim, family) from the chains family
                           index (the settlement pass's back-fill),
                           most recent N with chain id / dispatch id /
                           the outcome word / ts plus the aggregate
                           count; refusals (dispatch-reject rows) count
                           as the claim's reject history;
  5. ``posterior``        the method-family posterior at the task-open
                           anchor — the fold's discounted masses
                           (family grain) over the cells AT the frozen
                           anchor signature;
  6. ``budget``/``in_flight`` spend against the hard cap, the deadline
                           line, the open chains and the active
                           workers.

D2 — read-through, no second store: every field is derived from an
existing face at read time (hypothesis_store / lint_facts.certification_scan
/ claim_deps.yaml + the register / rollout_chain.chains +
dispatch_reject.reject_rows / q_cells.fold over the consolidated
observation rows / tuition_curve.cost_state + analysis_state.txt +
the worker-status files). Nothing is materialised; ``build_slice`` is
a pure read (two reads of one unchanged workspace are equal).

D5 — verified-delta only: evidence strength moves only when facts land
certified-terminal; negative knowledge moves only on settled outcomes
(the chains' terminal back-fill) or refusals. Worker self-assessment
is never an input — no face here reads a worker's own claim of
progress.

Bounded by construction: every list field carries an explicit cap
constant; counts stay honest (the full aggregate, never the truncated
list's length).

THE ANCHOR DIMENSION TABLE (D4) — the state dimensions hashed by the
task-open signature (``q_cells.task_open_signature``; the freeze face
mints from the same string). Changing a dimension re-keys every cell
and is a design change. Pinned by
``tests/test_decision_context_slice.py::test_anchor_dimension_table_matches_the_signature_face``.

    schema  the signature protocol constant (``state-sig/2``)
    fc      fact count bucket          (``rlvr.state.fact_face`` count)
    fv      verified fact count        (certified terminal facts)
    cp      claim status pattern        (per-status counts, status-sorted)
    bg      budget fraction bucket      (``tuition_curve.cost_state``)
    ch      chain progress k/n         (``rlvr.state.chain_progress``)
    ph      phase                       (``rlvr.state.phase``)
    ob      obstacle kinds              (``rlvr.state.obstacle_face``)
    pf      probe tokens                (sorted, comma-joined)
    bf      belief declared-unknown      (``rlvr.belief``)
    sd      sides                       (reserved side-trajectory dim, constant ``-``)

Input boundary: an invalid claim name refuses loudly (ValueError) —
an invalid name never yields a silent empty slice. Read faces are
fail-open (ONE canonical warn per face, the empty face degrades to
zero — a slice is telemetry, never a gate).
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from kunglao_log import warn  # canonical warn: ONE implementation

#: the slice's schema stamp (the decision records it; readers verify it)
SLICE_SCHEMA = "decision-context-slice/1"

#: a valid claim name (the register's C-NNN grammar, single source of
#: the shape everywhere claims are addressed by name)
CLAIM_NAME_RE = re.compile(r"^C-\d{3,}$")

# --- boundedness caps (documented constants, never fitted) ---------------
#: open hypotheses listed for the claim (id-sorted prefix; open_count
#: carries the honest total)
HYPOTHESES_CAP = 8
#: verified fact ids listed (verified_count carries the honest total)
EVIDENCE_CAP = 20
#: unmet dependency ids listed (open_parents carries the honest total)
DEPS_CAP = 16
#: the most recent settled attempts listed PER (claim, family)
#: (``count`` carries the honest per-family total)
NEG_ATTEMPTS_CAP = 5
#: families listed in the negative-knowledge attempts view (sorted by
#: attempt count desc, family name asc — deterministic)
NEG_FAMILIES_CAP = 12
#: families listed in the anchor posterior view (mass order)
POSTERIOR_CAP = 12
#: open chains listed (open_chain_count carries the honest total)
OPEN_CHAINS_CAP = 12
#: most recent reject reasons listed (``count`` carries the honest total)
REJECTS_RECENT_CAP = 5

#: D4 — the anchor dimension table: what the task-open signature hashes.
#: Pinned against the signature string's part list by the test; changing
#: an entry (or the face's parts) is a design change — it re-keys every
#: learning cell.
ANCHOR_DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("schema", "the signature protocol constant (state-sig/2)"),
    ("fc", "fact count bucket"),
    ("fv", "verified fact count (certified terminal facts)"),
    ("cp", "claim status pattern"),
    ("bg", "budget fraction bucket"),
    ("ch", "chain progress k/n"),
    ("ph", "phase"),
    ("ob", "obstacle kinds"),
    ("pf", "probe tokens"),
    ("bf", "belief declared-unknown"),
    ("sd", "sides (reserved side-trajectory dim, constant '-')"),
)


# ------------------------------------------------------------- input boundary

def _validate_claim(claim) -> str:
    """A valid claim name, or ValueError naming the offense. The slice is
    a state contract, not a default — an invalid name never yields a
    silent empty slice."""
    name = claim if isinstance(claim, str) else ""
    if not CLAIM_NAME_RE.match(name):
        raise ValueError(
            f"decision_context.build_slice: claim must be a C-NNN-shaped "
            f"non-empty string (got {claim!r})")
    return name


# ------------------------------------------------------------ the slice faces

def _hypothesis_face(ws: Path, claim: str) -> dict:
    """The claim's open hypotheses — read-through of the hypothesis
    layer's own store (hypothesis_store.list_open, fail-open file skip
    for malformed carriers). Listed entries carry the falsifiable
    shape (id / competitor_group / candidates / predicted_observation),
    capped; ``open_count`` carries the honest total."""
    try:
        import hypothesis_store  # noqa: PLC0415 — lazy (scripts-top face)
        store = hypothesis_store.HypothesisStore(Path(ws) / "hypotheses")
        rows = [h for h in store.list_open()
                if str(h.claim_id or "") == claim]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.hypothesis",
             f"{type(exc).__name__}: {exc}")
        return {"open": [], "open_count": 0}
    return {"open": [{"id": str(h.id),
                      "competitor_group": str(h.competitor_group or ""),
                      "candidates": [str(c) for c in (h.candidates or [])],
                      "predicted_observation":
                          str(h.predicted_observation or "")}
                     for h in rows[:HYPOTHESES_CAP]],
            "open_count": len(rows)}


def _evidence_face(ws: Path, claim: str) -> dict:
    """Verified evidence strength — the facts citing the claim
    (frontmatter refs), of which ``verified`` are the certified terminal
    ones (lint_facts.certification_scan: the same certification face the
    anchor's fv= dim reads; a terminal status is register-backed or it
    does not count). Fail-open: an absent facts/ dir is the zero face."""
    cited: list[str] = []
    verified: list[str] = []
    try:
        import lint_facts  # noqa: PLC0415 — lazy (scripts-top face)
        from rlvr import state as _ssig  # noqa: PLC0415 — TERMINAL_FACT_STATUSES
        scan = lint_facts.certification_scan(Path(ws))
        for stem in sorted(scan):
            info = scan[stem] or {}
            if claim not in [str(r) for r in (info.get("refs") or [])]:
                continue
            cited.append(stem)
            if info.get("certified") and str(
                    info.get("status") or "") in _ssig.TERMINAL_FACT_STATUSES:
                verified.append(stem)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.evidence",
             f"{type(exc).__name__}: {exc}")
    return {"facts_cited": len(cited),
            "verified": verified[:EVIDENCE_CAP],
            "verified_count": len(verified)}


def _register_statuses(ws: Path) -> dict[str, str]:
    """The register's claim statuses ({id: status}) — fail-open empty."""
    try:
        reg = yaml.safe_load(
            (Path(ws) / "claim-register.yaml")
            .read_text(encoding="utf-8")) or {}
        rows = reg.get("claims") or [] if isinstance(reg, dict) else []
        return {str(c.get("id") or ""):
                str(c.get("status") or "").strip().upper()
                for c in rows if isinstance(c, dict) and c.get("id")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("rlvr.decision_context.register",
             f"{type(exc).__name__}: {exc}")
        return {}


def _terminal_vocab() -> frozenset[str]:
    """The terminal-status vocabulary (status_defs.TERMINAL + the
    RETRACTED status — the same set every readiness reader uses). Lazy
    with a graceful fallback to the base TERMINAL."""
    try:
        from retract_claim import TERMINAL_WITH_RETRACTED  # noqa: PLC0415
        return TERMINAL_WITH_RETRACTED
    except ImportError as exc:  # partial deploy keeps the base set
        warn("rlvr.decision_context.terminal_vocab",
             f"{type(exc).__name__}: {exc}")
        try:
            from status_defs import TERMINAL  # noqa: PLC0415
            return TERMINAL
        except ImportError as exc:  # no vocabulary faces at all
            warn("rlvr.decision_context.terminal_vocab",
                 f"{type(exc).__name__}: {exc}")
            return frozenset()


def _dependencies_face(ws: Path, claim: str) -> dict:
    """Dependency closure readiness — every parent edge in claim_deps.yaml
    (the authoritative DAG store) must be terminal in the register.
    Fail-closed readiness: a parent absent from the register cannot be
    shown terminal, so it blocks (never assumed ready). ``blocked_by``
    and ``open_parents`` carry the unmet parents."""
    try:
        deps = yaml.safe_load(
            (Path(ws) / "claim_deps.yaml")
            .read_text(encoding="utf-8")) or {}
        edges = deps.get("depends_on") if isinstance(deps, dict) else {}
        raw = edges.get(claim) if isinstance(edges, dict) else None
        parents = [str(p).strip() for p in raw
                   if isinstance(p, str) and p.strip()] \
            if isinstance(raw, (list, tuple)) else []
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("rlvr.decision_context.deps", f"{type(exc).__name__}: {exc}")
        parents = []
    if not parents:
        return {"ready": True, "blocked_by": [], "open_parents": 0}
    terminal = _terminal_vocab()
    statuses = _register_statuses(ws)
    blocked = [p for p in parents if statuses.get(p) not in terminal]
    return {"ready": not blocked,
            "blocked_by": blocked[:DEPS_CAP],
            "open_parents": len(blocked)}


def _negative_face(ws: Path, claim: str) -> dict:
    """Negative knowledge — prior attempts and outcomes for this claim's
    situation. Settled attempts: the claim's TERMINAL chains (the
    settlement pass's back-fill) grouped per family, most recent
    ``NEG_ATTEMPTS_CAP`` with chain id / dispatch id / the outcome word
    / ts plus the honest per-family count. Refusals: the claim's
    dispatch-reject rows (the reject face's own bounded history window),
    count + most recent reasons. Fail-open: absent faces read zero."""
    attempts: dict[str, dict] = {}
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy (cycle-clean)
        for view in rollout_chain.chains(Path(ws)):
            if str(view.get("claim") or "") != claim:
                continue
            if str(view.get("status") or "") == "open":
                continue  # in-flight, not an attempt (D5: settled only)
            family = str(view.get("family") or "")
            if not family:
                continue
            entry = attempts.setdefault(family, {"recent": [], "count": 0})
            entry["count"] += 1
            terminal = view.get("terminal") or {}
            entry["recent"].append({
                "chain_id": str(view.get("chain_id") or ""),
                "dispatch_id": str(view.get("dispatch_id") or ""),
                "outcome": str(view.get("status") or ""),
                "ts": str(terminal.get("ts") or view.get("ts") or ""),
            })
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.attempts",
             f"{type(exc).__name__}: {exc}")
        attempts = {}
    listed: dict[str, dict] = {}
    for family in sorted(attempts, key=lambda f: (-attempts[f]["count"], f))[
            :NEG_FAMILIES_CAP]:
        entry = attempts[family]
        recent = sorted(entry["recent"],
                        key=lambda r: r["ts"], reverse=True)
        listed[family] = {"recent": recent[:NEG_ATTEMPTS_CAP],
                          "count": entry["count"]}
    rejects = _rejects_face(ws, claim)
    return {"attempts": listed, "rejects": rejects}


def _rejects_face(ws: Path, claim: str) -> dict:
    """The claim's refusal history — read-through of the dispatch-reject
    face (its own window bound, REJECT_HISTORY_MAX at the source). Most
    recent reasons capped; count honest."""
    rows: list[dict] = []
    try:
        from rlvr.dispatch_reject import reject_rows  # noqa: PLC0415 — lazy
        rows = [r for r in reject_rows(Path(ws))
                if str(r.get("claim_ref") or "") == claim]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.rejects",
             f"{type(exc).__name__}: {exc}")
    recent = sorted(
        ({"reason": str(((r.get("o") or {}).get("class")) or ""),
          "ts": str(r.get("ts") or "")}
         for r in rows),
        key=lambda r: r["ts"], reverse=True)
    return {"count": len(rows), "recent": recent[:REJECTS_RECENT_CAP]}


def _posterior_face(ws: Path, anchor: str) -> dict:
    """The method-family posterior at the task-open anchor — the fold's
    cells AT the frozen anchor signature, grouped to family grain
    (family_of_action over the arm key), discounted masses and pending
    counts. Listed families capped in mass order; ``families_observed``
    carries the honest total. Fail-open: no store reads the empty view."""
    families: dict[str, dict] = {}
    try:
        from rlvr import q_cells  # noqa: PLC0415 — lazy (import-clean face)
        fold = q_cells.selection_fold(q_cells.default_store(Path(ws)))
        for (_sig, action), cell in fold.cells.items():
            if str(_sig) != str(anchor):
                continue
            family = q_cells.family_of_action(str(action))
            entry = families.setdefault(
                family, {"success": 0.0, "failure": 0.0, "n_pending": 0})
            entry["success"] += float(cell.success)
            entry["failure"] += float(cell.failure)
            entry["n_pending"] += int(cell.n_pending)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.posterior",
             f"{type(exc).__name__}: {exc}")
        families = {}
    ordered = dict(sorted(families.items(),
                          key=lambda kv: (
                              -(kv[1]["success"] + kv[1]["failure"]), kv[0])
                          )[:POSTERIOR_CAP])
    return {"anchor_cell": ordered,
            "families_observed": len(families)}


def _budget_face(ws: Path) -> dict:
    """Spend against the hard cap — the cost face's own read
    (tuition_curve.cost_state over the settlement family's cost-event
    rows; the fraction through the same canonical face the anchor's bg=
    dim reads). Fail-open: no cost face reads zero spend."""
    spent = 0.0
    cap = 50.0
    fraction = 0.0
    try:
        from rlvr import state as _ssig  # noqa: PLC0415 — lazy
        import tuition_curve  # noqa: PLC0415 — lazy (scripts-top face)
        cap = float(tuition_curve.HARD_CAP_DEFAULT)
        state = tuition_curve.cost_state(Path(ws))
        spent = float(state.get("spent") or 0.0)
        fraction = _ssig.budget_fraction(Path(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.budget",
             f"{type(exc).__name__}: {exc}")
    return {"fraction": round(fraction, 6), "spent": round(spent, 4),
            "hard_cap": cap}


def _deadline_ts(ws: Path) -> int | None:
    """The deadline line (analysis_state.txt, the gate's own carrier) —
    an int unix ts, or None (no line / unparseable: no fabricated
    deadline)."""
    try:
        text = (Path(ws) / "analysis_state.txt").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("deadline_ts:"):
            continue
        try:
            return int(stripped.split(":", 1)[1].strip())
        except ValueError:
            return None
    return None


def _active_workers(ws: Path) -> int:
    """The active-worker count — the capacity face's own rule (the last
    status token neither terminal nor waiting; unknown statuses count
    active) over the same worker-status scan (workspace plus worker
    worktrees). Fail-open: no lib faces read 0."""
    try:
        import _hooks_path  # noqa: PLC0415 — lazy (the hooks bridge)
        lib = _hooks_path.load_hooks_lib()
        count = 0
        for s in lib.iter_worker_states(Path(ws)):
            status = s.get("status")
            if status in lib.TERMINAL_WORKER_STATUSES:
                continue
            if status == lib.WAITING_WORKER_STATUS:
                continue
            count += 1
        return count
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry, never a raise
        warn("rlvr.decision_context.workers",
             f"{type(exc).__name__}: {exc}")
        return 0


def _in_flight_face(ws: Path) -> dict:
    """Budget/in-flight state: the workspace's open chains (the loop's
    capacity occupancy — every open chain, not only the candidate's),
    the deadline line, and the active workers. Fail-open throughout."""
    views: list[dict] = []
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy (cycle-clean)
        views = [dict(v) for v in
                 rollout_chain.chains(Path(ws), status="open")]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # empty face, never a raise
        warn("rlvr.decision_context.in_flight",
             f"{type(exc).__name__}: {exc}")
        views = []
    open_chains = [{"chain_id": str(v.get("chain_id") or ""),
                    "claim": str(v.get("claim") or ""),
                    "family": str(v.get("family") or "")}
                   for v in views[:OPEN_CHAINS_CAP]]
    return {"open_chains": open_chains,
            "open_chain_count": len(views),
            "deadline_ts": _deadline_ts(ws),
            "active_workers": _active_workers(ws)}


# ------------------------------------------------------------- the slice

def build_slice(ws, claim) -> dict:
    """Construct the decision-context slice for one candidate claim —
    the bounded environment state the chain decision reads (and, via
    the pending decision record, what the worker is dispatched with).

    Pure read-through of the existing stores (D2): nothing is written
    by this call — the task-open anchor the posterior field addresses
    resolves through the freeze face's mint-on-read, the same anchor
    every learning face keys. Invalid claim names refuse loudly
    (ValueError); read faces fail open (ONE canonical warn, the empty
    field — a slice is telemetry, never a gate)."""
    ws_p = Path(ws)
    name = _validate_claim(claim)
    from rlvr import q_cells  # noqa: PLC0415 — lazy (import-clean face)
    anchor = str(q_cells.task_open_signature(ws_p) or "")
    return {
        "schema": SLICE_SCHEMA,
        "claim": name,
        "anchor": anchor,
        "hypothesis": _hypothesis_face(ws_p, name),
        "evidence": _evidence_face(ws_p, name),
        "dependencies": _dependencies_face(ws_p, name),
        "negative_knowledge": _negative_face(ws_p, name),
        "posterior": _posterior_face(ws_p, anchor),
        "budget": _budget_face(ws_p),
        "in_flight": _in_flight_face(ws_p),
    }


def render_slice_line(slice_doc: dict | None) -> str:
    """The executor-output field tokens for one slice (D3: the decision
    prompt/executor output NAMES the slice fields — the slice itself
    rides the pending decision record; this rendering is the field
    tokens, never a replacement)."""
    if not isinstance(slice_doc, dict):
        return ""
    ev = slice_doc.get("evidence") or {}
    deps = slice_doc.get("dependencies") or {}
    neg = slice_doc.get("negative_knowledge") or {}
    attempts = neg.get("attempts") or {}
    rejects = (neg.get("rejects") or {}).get("count", 0)
    post = slice_doc.get("posterior") or {}
    budget = slice_doc.get("budget") or {}
    inflight = slice_doc.get("in_flight") or {}
    negative = ",".join(
        f"{f}:{a.get('count', 0)}"
        for f, a in sorted(attempts.items())) or "none"
    deps_part = "ready" if deps.get("ready") else (
        f"blocked:{deps.get('open_parents', 0)}")
    return (f"decision-context: "
            f"evidence={ev.get('verified_count', 0)}/"
            f"{ev.get('facts_cited', 0)} "
            f"deps={deps_part} "
            f"negative={negative} rejects={rejects} "
            f"posterior@{slice_doc.get('anchor') or '?'}="
            f"{len(post.get('anchor_cell') or {})}fam "
            f"budget={budget.get('fraction', 0.0)} "
            f"inflight={inflight.get('open_chain_count', 0)}chain(s)/"
            f"{inflight.get('active_workers', 0)}worker(s) "
            f"deadline={inflight.get('deadline_ts') or 'none'}")


def attach_to_plan(ws, claim, plan: dict, *, anchor) -> dict:
    """Build the decision's slice and return ``plan`` carrying it as the
    ``decision_context`` detail (D3: the bounded JSON the decision was
    made from — the pending record hands the same object to the worker).
    The slice resolves the task-open anchor the decision drew at; a
    split-state mismatch refuses loudly (never a decision on two
    anchors)."""
    slice_doc = build_slice(ws, claim)
    if slice_doc.get("anchor") != str(anchor):
        raise RuntimeError(
            f"chain decision slice anchor {slice_doc.get('anchor')!r} "
            f"disagrees with the draw anchor {anchor!r}")
    return {**plan, "decision_context": slice_doc}


def current_state_fp(ws) -> str:
    """The LIVE workspace state signature (rlvr.state signature_hash).
    "" when the snapshot cannot be computed: the reuse gate requires
    proven state identity, so "" never matches an existing decision."""
    try:
        from rlvr import state as _state  # noqa: PLC0415 — lazy leaf
        return _state.signature_hash(_state.snapshot(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open to no reuse
        warn("rlvr.decision_context.state_fp",
             f"{type(exc).__name__}: {exc}")
        return ""


def _reused_plan(pending: dict, receipt: dict, schema: str) -> dict:
    """The plan view of an existing live pending decision record."""
    ctx = pending.get("decision_context")
    ctx = ctx if isinstance(ctx, dict) else {}
    plan = {
        "schema": schema,
        "decision_id": str(pending.get("decision_id") or ""),
        "claim": str(pending.get("claim") or ""),
        "family": str(pending.get("family") or ""),
        "signature": str(pending.get("signature") or ""),
        "state_fp": pending.get("state_fp"),
        "receipt": receipt,
        "selection": ctx.get("selection"),
        "decision_context": ctx,
    }
    for key in ("prompt_binding", "route_arms", "skill_arm"):
        val = pending.get(key)
        if isinstance(val, dict) and val:
            plan[key] = val
    return plan


def pending_reuse(ws, claim: str, family: str, anchor: str,
                  current_fp: str, selection: dict, receipt: dict,
                  *, schema: str) -> dict | None:
    """Reuse the live pending decision for ``claim`` when the decision
    state is unchanged (task-open anchor, live state signature, family
    and the full decision-context slice including the selection receipt).
    None = no live pending or the state moved: mint a new decision."""
    if not current_fp:
        return None
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling
        live = rollout_chain.pending_decision(ws, claim)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # no reuse on a read fault
        warn("rlvr.decision_context.pending",
             f"{type(exc).__name__}: {exc}")
        return None
    if live is None:
        return None
    if str(live.get("claim") or "") != claim \
            or str(live.get("family") or "") != family \
            or str(live.get("signature") or "") != str(anchor) \
            or str(live.get("state_fp") or "") != current_fp:
        return None
    try:
        fresh = build_slice(ws, claim)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # no reuse on a slice fault
        warn("rlvr.decision_context.match",
             f"{type(exc).__name__}: {exc}")
        return None
    if fresh.get("anchor") != str(anchor):
        return None
    fresh["selection"] = selection
    if live.get("decision_context") != fresh:
        return None
    return _reused_plan(live, receipt, schema)


def render_plan_line(ws, plan: dict) -> str:
    """The chain instruction body for one planned new-chain decision: the
    claim / family / decision id / pending record path, plus the slice
    field tokens (D3: the slice itself rides the pending record the line
    points at — the line only names it). When the decision authored its
    chain-plan/1 file, the line names it too — the execution face's
    plan-to-execute source."""
    claim = str(plan.get("claim") or "")
    pending = (Path(ws) / "runs" / ".chain-decisions"
               / f"pending-{claim}.json")
    line = (f"run_chain: claim {claim} family {plan.get('family')} "
            f"decision {plan.get('decision_id')} — pending {pending}")
    plan_file = str(plan.get("chain_plan_file") or "")
    if plan_file:
        line += f" — plan {plan_file}"
    rendered = render_slice_line(plan.get("decision_context"))
    return f"{line} ({rendered})" if rendered else line