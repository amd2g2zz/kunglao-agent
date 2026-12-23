#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""planner_handler.py — the event loop's PLANNER response face.

The chain-boundary closure: rollouts reach terminal / the loop declares
a stall / a detector fires — and a plan is written and candidate arms
are minted, inside the declared HANDLER manifest (no new bus, no new
mechanism). Three layers stay separated:

  planner (this module)  reads ledger-derived history + the live state
      projection, writes the complete reasoning to ``plan.md`` (why
      stopped / current state / hypotheses+priorities+tasks), and mints
      candidate arms through the existing guarded faces
      (target_ladder.mint_sibling_claims, hypothesis_bridge.mint_family_arms).
      The reasoning layer NEVER touches sampler posteriors: the handler
      context exposes no sampler surface (the structural capability
      decay pinned by the loop's own tests).
  DTS (the loop's ThompsonPolicy) samples the (updated) arm space; new
      arms enter at default priors. A stall is THIS module's correction
      face (monitor.stale -> replan) — the reasoning layer never arms
      sampler surfaces.
  ledger (q_cells / settlement) banks outcomes; history enters this
      module only through the SELECTIVE-DISTILLATION bar.

Selective-distillation bar (the planner input face):
  IN   structural obstacles + causes; approach-level tried-and-failed
       (deduped, ladder-inventory backed); verified facts inside the
       trust gates (PROVEN / VERIFIED frontmatter); validated escape
       patterns (families whose suppression a later broadcast lifted).
  OUT  instance noise (raw dispatch rows), superseded / dead claims,
       unverified (OPEN / INFERRED) fact prose.

The A-grid detectors live here too (event-driven, ledger-derivable,
fail-loud — biased toward sensitivity):

  detect_repeat_signature  dispatch observations with the same
      (claim, family, tools) signature repeated past the window cap.
  detect_spend_yield       spend grew across every window of the
      horizon while the verified/settled yield stayed flat.
  detect_stale_plans       new evidence invalidated the standing plan
      (plan_drift_detector.find_stale_plan_on_new_evidence — the loop
      is the detector's reader now).
  Alarms are TAXONOMY events (loop.repeat-signature / loop.spend-yield /
  loop.stale-plan) whose declared handlers route back here; a finding
  alarms ONCE per signature until it clears (in-process dedupe only —
  never a persisted parallel state face).

Negative knowledge is RECOVERABLE (the context-conditional, decaying,
reversible bet): the planner's tried-and-failed exclusion inherits
marl's suppression_strength face, so a family suppressed only under a
mismatched context (or past its decay, or restored by later positive
evidence) stays eligible for re-proposal.

Zero LLM judgment lives here: the plan artifact is the deterministic
assembly the orchestrator session reasons over. Fail-loud at the
boundaries (an unbound workspace or a refused manifest row raises);
telemetry emissions stay fail-open with a loud warn (never the reverse).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

PLAN_REL = "plan.md"
#: the rolling dispatch-observation window and the repeat cap
REPEAT_WINDOW = 12
REPEAT_CAP = 3
#: the spend-vs-yield horizon: SPEND_WINDOWS adjacent windows of
#: SPEND_WINDOW_MIN minutes; spend must grow in every window (strictly,
#: toward the present) while the yield is flat across the horizon
SPEND_WINDOW_MIN = 60.0
SPEND_WINDOWS = 3
#: oracle-case REQUESTS staged per plan (the model authors; never auto)
ORACLE_REQUESTS_MAX = 3
#: planner candidates cap in the plan body (the register stays the truth)
PLAN_CANDIDATES_MAX = 12

_WS: list = []  # single-slot binding box (immutable by convention)


def bind_workspace(ws) -> None:
    """Bind THIS process's workspace for the handler bodies. The loop
    runner binds at start; tests bind explicitly. Handlers refuse to
    run unbound (fail-loud — a handler that cannot say where the
    ledgers are must not silently write nowhere)."""
    if ws is None:
        raise ValueError("planner_handler.bind_workspace: ws is None")
    _WS.clear()
    _WS.append(Path(ws))


def current_workspace() -> Path:
    """The bound workspace (fail-loud when unbound)."""
    if not _WS or _WS[0] is None:
        raise RuntimeError(
            "planner workspace unbound — call bind_workspace(ws) first "
            "(the loop runner binds at start; tests bind explicitly)")
    return _WS[0]


# ------------------------------------------------------------- handlers

def handle_chain_terminal(ctx) -> dict:
    """HANDLERS row for ``chain.terminal``: the chain closed — plan the
    next chain (why the previous one ended / state / hypotheses+tasks)
    and mint the candidate arms."""
    return _respond(ctx)


def handle_monitor_stale(ctx) -> dict:
    """HANDLERS row for ``monitor.stale``: the loop declared an
    alive-but-stuck stall — the mechanical correction route decides:
    an environment anomaly on the in-flight dispatch holds the replan
    (the open chain relays on its own once the environment recovers);
    any other cause routes to the planner's full replan (the resample
    leg)."""
    ws = current_workspace()
    route = correction_route(ws)
    if route["route"] == "retry":
        import kunglao_log
        kunglao_log.emit(ws, actor="hook:planner_handler",
                         action="correction_route",
                         claim=route["claim"] or None,
                         detail=f"hold: {route['cause']} — the open chain "
                                f"relays without a replan")
        return {"route": "retry", "cause": route["cause"],
                "claim": route["claim"]}
    return _respond(ctx)


def correction_route(ws: Path) -> dict:
    """The mechanical stuck/stale routing: the timeout-attribution
    snapshot's cause decides. ``env_anomaly`` = a known active worker's
    status file is absent — the environment never let it report, so the
    in-flight chain needs the environment back, not a new plan (retry:
    hold the replan, the relay continues the chain). Any other cause —
    ``budget_too_small``, ``unattributed``, or no open chain to
    attribute — is a genuine direction stall and routes to the full
    replan. Mechanical end to end: no LLM judgment, no new arm, no
    credit movement (env dynamics route on the state plane, never the
    reward channel)."""
    from rlvr import rollout_relay  # noqa: PLC0415 — lazy (cycle)
    from rlvr.rollout_timer_host import _attribution_snapshot
    relay = None
    try:
        relay = rollout_relay.relay_plan(ws)
    except (OSError, ValueError) as exc:
        _warn(f"relay read degraded: {type(exc).__name__}: {exc}")
    claim = str((relay or {}).get("claim") or "").strip()
    if not claim:
        return {"route": "replan", "claim": "",
                "cause": "no-inflight-claim"}
    from harness_common import utc_now_z
    snap = _attribution_snapshot(ws, claim, utc_now_z())
    cause = str(snap.get("cause") or "unattributed")
    return {"route": "retry" if cause == "env_anomaly" else "replan",
            "claim": claim, "cause": cause}


def handle_planner_alarm(ctx) -> dict:
    """HANDLERS row for the A-grid alarm kinds (loop.spine-dead /
    loop.repeat-signature / loop.spend-yield / loop.stale-plan): the
    alarm payload rides the plan's why-stopped section verbatim."""
    return _respond(ctx)


def _respond(ctx) -> dict:
    trigger = {"kind": ctx.kind, "detail": ctx.detail, "ts": ctx.ts}
    return planner_review(current_workspace(), trigger)


# ------------------------------------------------- selective distillation

def _facts(ws: Path) -> list[tuple[dict, str]]:
    """[(frontmatter, body)] for facts/F*.md (tolerant: a broken fact
    degrades to empty frontmatter, never a raise)."""
    from lint_facts import parse_frontmatter
    out: list[tuple[dict, str]] = []
    facts_dir = ws / "facts"
    if not facts_dir.is_dir():
        return out
    for p in sorted(facts_dir.glob("F*.md")):
        if p.name == "_INDEX.md":
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        fm, _body, _err = parse_frontmatter(text)
        out.append((fm or {}, text))
    return out


def _register_claims(ws: Path) -> list[dict]:
    """Claim-register rows (tolerant read; missing/corrupt = [])."""
    import yaml
    reg = ws / "claim-register.yaml"
    if not reg.is_file():
        return []
    try:
        data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    rows = data.get("claims") if isinstance(data, dict) else data
    return [r for r in (rows or []) if isinstance(r, dict)]


def _ladder_tried_failed(ws: Path, claims: list[dict]) -> list[dict]:
    """Approach-level tried-and-failed from the walked obstacle ladders:
    one deduped entry per (family, cause); instance prose never rides."""
    import target_ladder
    out: dict[tuple[str, str], dict] = {}
    for c in claims:
        if str(c.get("origin")) != "failure-obstacle":
            continue
        cid = str(c.get("id") or "")
        ladder = target_ladder.load_ladder(ws, cid)
        for entry in target_ladder.inventory_entries(ladder):
            fam = str(entry.get("family") or "").strip()
            tried = " ".join(str(entry.get("tried") or "").split())
            because = " ".join(str(entry.get("failed_because")
                                   or "").split())
            key = (fam, because or tried)
            out.setdefault(key, {"family": fam, "tried": tried,
                                 "failed_because": because,
                                 "obstacle_claim": cid})
    return sorted(out.values(), key=lambda r: (r["family"],
                                               r["failed_because"]))


def selective_distillation(ws: Path) -> dict:
    """The planner's HISTORY input under the bar. Returns
    {obstacles, tried_failed, verified_facts, negative_facts, escapes,
    excluded_families}: the negative-knowledge exclusion is already
    applied to tried_failed (only EFFECTIVE — context-matched,
    undecayed, unrestored — suppressions exclude; the rest stay
    eligible and ride as notes)."""
    import rlvr.marl as marl
    import rlvr.obstacles as obstacles

    obs_rows = []
    try:
        obs_rows = [
            {"id": str(r.get("id")), "kind": str(r.get("kind")),
             "cause": str(r.get("cause")),
             "family": str(r.get("method_family")),
             "claim": str(r.get("claim") or "")}
            for r in obstacles.read(ws)]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # one input face never the plan
        _warn(f"obstacles read degraded: {type(exc).__name__}: {exc}")

    verified = []
    negative = []
    for fm, _text in _facts(ws):
        st = str(fm.get("status") or "").upper()
        if st in ("PROVEN", "VERIFIED"):
            verified.append({"id": str(fm.get("id")), "status": st,
                             "title": str(fm.get("title") or "")})
        elif st == "NEGATIVE":
            negative.append({"id": str(fm.get("id")),
                             "title": str(fm.get("title") or "")})

    claims = _register_claims(ws)
    tried_failed = _ladder_tried_failed(ws, claims)
    excluded: dict[str, str] = {}
    for row in marl.read_negatives(ws):
        fam = str(row.get("method_family") or "")
        if fam and fam not in excluded \
                and marl.suppression_strength(ws, fam) >= 1.0:
            excluded[fam] = str(row.get("context_signature")
                                or row.get("signature_class") or "")
    eligible = [r for r in tried_failed
                if r["family"] not in excluded]

    escapes = []
    try:
        restores = [r for r in marl.read_negatives(ws)
                    if str(r.get("schema") or "").startswith(
                        "marl-negative-restore")]
        escapes = [{"family": str(r.get("method_family")),
                    "restored_ts": str(r.get("ts"))}
                   for r in restores[-8:]]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # read face degradation
        _warn(f"escape-pattern read degraded: {type(exc).__name__}: {exc}")

    return {"obstacles": obs_rows, "tried_failed": eligible,
            "verified_facts": verified,
            "negative_facts": negative, "escapes": escapes,
            "excluded_families": sorted(excluded)}


# ------------------------------------------------------------ the plan

def _plan_candidates(ws: Path, claims: list[dict]) -> list[dict]:
    """The candidate surface: OPEN claims ranked (obstacle siblings and
    high-standing epistemic questions ahead of plain OPEN); SUPERSEDED /
    DEAD / terminal rows never surface."""
    terminal = {"PROVEN", "VERIFIED", "NEGATIVE", "REFUTED", "DEFERRED",
                "STALE", "SUPERSEDED", "DEAD"}
    out = []
    for c in claims:
        st = str(c.get("status") or "").upper()
        if not st or st in terminal:
            continue
        rank = 0
        if str(c.get("origin")) == "failure-obstacle":
            rank = 2
        elif str(c.get("origin")) == "hypothesis-arm":
            rank = 1
        elif str(c.get("boundary_type")) == "epistemic":
            try:
                rank = 0.5 + float(c.get("h_standing_bits") or 0.0) / 10.0
            except (TypeError, ValueError):
                rank = 0.5
        out.append((rank, {
            "id": str(c.get("id")), "status": st,
            "statement": " ".join(str(c.get("statement") or "").split())
            [:200],
            "origin": str(c.get("origin") or ""),
            "ladder_family": str(c.get("ladder_family") or ""),
            "answers_question": str(c.get("answers_question") or "")}))
    out.sort(key=lambda t: -t[0])
    return [r for _rank, r in out[:PLAN_CANDIDATES_MAX]]


def _render_history(lines: list[str], history: dict) -> None:
    """The history section body (obstacles / tried-and-failed / verified
    facts / negative facts / validated escapes / exclusions)."""
    for oid in history["obstacles"]:
        lines.append(f"- obstacle {oid['id']} [{oid['kind']}] "
                     f"family={oid['family']}: {oid['cause']}")
    for row in history["tried_failed"]:
        line = f"- tried [{row['family']}]: {row['tried']}"
        if row["failed_because"]:
            line += f" — failed because {row['failed_because']}"
        lines.append(line)
    for f in history["verified_facts"]:
        lines.append(f"- verified {f['id']} ({f['status']}): "
                     f"{f['title']}")
    for f in history["negative_facts"]:
        lines.append(f"- negative {f['id']}: {f['title']}")
    for e in history["escapes"]:
        lines.append(f"- validated escape [{e['family']}] "
                     f"restored at {e['restored_ts']}")
    for fam in history["excluded_families"]:
        lines.append(f"- exclusion (effective suppression): {fam}")
    if not any((history["obstacles"], history["tried_failed"],
                history["verified_facts"], history["escapes"],
                history["negative_facts"])):
        lines.append("- (cold start: no relevant history — plan from "
                     "current-state first principles)")


def _render_plan(trigger, state, history, candidates, oracle_requests,
                 vetoed) -> str:
    """The plan artifact text (mechanical assembly)."""
    trigger_text = json.dumps(trigger, ensure_ascii=False, default=str)
    state_text = json.dumps(state, ensure_ascii=False, default=str)
    lines = [
        "# plan (mechanical planner assembly — the orchestrator session "
        "reasons over it)",
        "",
        "## why stopped",
        f"- trigger: {trigger_text[:600]}",
        "",
        "## current state",
        f"- projection: {state_text}",
        f"- candidates (OPEN, ranked): {len(candidates)}",
        "",
        "## history (selective distillation)",
    ]
    _render_history(lines, history)
    lines += ["", "## hypotheses + priorities"]
    for c in candidates:
        lines.append(f"- H[{c['id']}] ({c['status']}): {c['statement']}")
    if vetoed:
        lines += ["", "## held back (recoverable suppression)"]
        lines += [f"- {v}" for v in vetoed]
    lines += ["", "## tasks"]
    for c in candidates:
        lines.append(f"- T[{c['id']}]: dispatch or reason about "
                     f"{c['id']} (register order of the hypotheses "
                     f"above)")
    if oracle_requests:
        lines += ["", "## oracle-case REQUESTS (the MODEL authors the "
                      "4-tuple; the machine only validates and arms)"]
        for r in oracle_requests:
            lines.append(f"- {r['claim']} targets {r['pq']}: author "
                         f"oracle/cases/<id>.yaml with artifact / "
                         f"artifact_kind / criterion / threshold (+ "
                         f"feeds_decision), then mint_oracle_case.mint")
    lines.append("")
    return "\n".join(lines)


def planner_review(ws: Path, trigger: dict | None = None) -> dict:
    """The planner body: assemble inputs, write the complete reasoning
    to ``plan.md``, record the replan + mint_arm planning actions, mint
    the candidate arms, stage the oracle-case REQUESTS."""
    ws = Path(ws)
    trigger = trigger or {"kind": "manual"}
    import event_loop
    import planning_actions
    from _common import atomic_write_text

    state = event_loop.LoopState(ws).snapshot()
    state["refs"] = event_loop.refs(ws)
    history = selective_distillation(ws)
    claims = _register_claims(ws)
    candidates = _plan_candidates(ws, claims)

    excluded = set(history.get("excluded_families") or [])
    vetoed = []
    for c in candidates:
        fam = str(c.get("ladder_family")) or str(c.get("answers_question"))
        if fam and fam in excluded:
            vetoed.append(f"{c['id']}: full suppression on {fam} "
                          f"(context-matched dead end)")

    oracle_requests = []
    try:
        import mint_oracle_case
        oracle_requests = mint_oracle_case.pending(ws)[
            :ORACLE_REQUESTS_MAX]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # staging face degradation
        _warn(f"oracle staging degraded: {type(exc).__name__}: {exc}")

    text = _render_plan(trigger, state, history, candidates,
                        oracle_requests, vetoed)
    plan_path = ws / PLAN_REL
    atomic_write_text(plan_path, text)

    step_ref = f"planner:{trigger.get('kind')}:{trigger.get('ts') or ''}"
    replan = planning_actions.record(
        ws, "policy.replan", step_ref=step_ref,
        detail=f"plan written: {PLAN_REL}")
    minted = _mint_arms(ws, step_ref=step_ref)
    return {"plan": str(plan_path), "replan_row": replan,
            "minted": minted, "candidates": len(candidates),
            "oracle_requests": oracle_requests, "vetoed": vetoed}


def _mint_siblings(ws: Path, claims: list[dict], *, step_ref: str,
                   minted: list[dict]) -> None:
    """Obstacle claims fan out through target_ladder.mint_sibling_claims
    (walked-ladder guarded); each landed mint is a recorded
    ``policy.mint_arm`` planning action; a refusal is explicit."""
    import planning_actions
    import target_ladder
    for c in claims:
        if str(c.get("origin")) != "failure-obstacle":
            continue
        cid = str(c.get("id") or "")
        out = target_ladder.mint_sibling_claims(ws, cid)
        for row in out.get("minted") or []:
            minted.append({"via": "sibling", **row})
            planning_actions.record(ws, "policy.mint_arm",
                                    step_ref=step_ref,
                                    claim_ref=str(row.get("id")),
                                    detail="sibling arm minted")
        if out.get("refused"):
            minted.append({"via": "sibling", "claim": cid,
                           "refused": str(out["refused"])})


def _mint_family_arms(ws: Path, claims: list[dict], *, step_ref: str,
                      minted: list[dict]) -> None:
    """pq-bound families with fewer than two OPEN arms mint family arms
    through hypothesis_bridge.mint_family_arms (candidates from the PQ
    ledger — the family's own competitor set). One mint face never
    sinks the pass (loud warn)."""
    import planning_actions
    import hypothesis_bridge
    from hypothesis_store import HypothesisStore
    from posteriors_case import PosteriorLedger
    open_count: dict[str, int] = {}
    terminal = {"PROVEN", "VERIFIED", "NEGATIVE", "REFUTED", "DEFERRED",
                "STALE", "SUPERSEDED", "DEAD"}
    for c in claims:
        st = str(c.get("status") or "").upper()
        if st and st not in terminal:
            fam = str(c.get("ladder_family")
                      or c.get("answers_question") or "")
            open_count[fam] = open_count.get(fam, 0) + 1
    store = HypothesisStore(ws / "hypotheses")
    with PosteriorLedger.for_update(ws) as ledger:
        pqs = {qid: sorted(pq.probs) for qid, pq in ledger.pqs.items()}
    for qid, cands in sorted(pqs.items()):
        if len(cands) < 2 or open_count.get(qid, 0) >= 2:
            continue
        fam = hypothesis_bridge.find_pq_bound_hypothesis(store, qid)
        if fam is None:
            continue
        out = hypothesis_bridge.mint_family_arms(
            ws, fam.id, cands, answers_question=qid)
        for row in out.get("minted") or []:
            minted.append({"via": "family-arm", **row})
            planning_actions.record(ws, "policy.mint_arm",
                                    step_ref=step_ref,
                                    claim_ref=str(row.get("id")),
                                    detail="family arm minted")
        if out.get("refused"):
            minted.append({"via": "family-arm", "pq": qid,
                           "refused": str(out["refused"])})


def _mint_arms(ws: Path, *, step_ref: str) -> list[dict]:
    """The mint_arm face (the planner's arm minting): siblings for
    obstacle claims, family arms for under-armed pq families. Every
    landed mint rides the escrow/revoke attribution (planning_actions);
    refusals are explicit in the receipt, never silent."""
    import yaml as _yaml

    minted: list[dict] = []
    reg_path = ws / "claim-register.yaml"
    if not reg_path.is_file():
        return minted
    try:
        reg = _yaml.safe_load(reg_path.read_text(encoding="utf-8")) or {}
    except (OSError, _yaml.YAMLError) as exc:
        _warn(f"register read degraded: {type(exc).__name__}: {exc}")
        return minted
    claims = [r for r in (reg.get("claims") or []) if isinstance(r, dict)]
    _mint_siblings(ws, claims, step_ref=step_ref, minted=minted)
    try:
        _mint_family_arms(ws, claims, step_ref=step_ref, minted=minted)
    # one mint face never the plan (the register/hypothesis reads may
    # carry deeply-nested YAML: RecursionError rides with YAMLError)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError, yaml.YAMLError) as exc:
        _warn(f"family-arm mint degraded: {type(exc).__name__}: {exc}")
    return minted


# ------------------------------------------------------- the A-grid

def _log_rows(ws: Path, actions: tuple[str, ...] | None = None,
              limit: int = 2000) -> list[dict]:
    """Bounded kunglao_log tail across the day files, oldest first."""
    from kunglao_log import iter_jsonl
    log_dir = ws / "runs" / "logs"
    if not log_dir.is_dir():
        return []
    rows: list[dict] = []
    for p in sorted(log_dir.glob("kunglao-*.jsonl")):
        try:
            rows.extend(r for r in iter_jsonl(
                p.read_text(encoding="utf-8",
                            errors="replace").splitlines())
                if isinstance(r, dict))
        except OSError:
            continue
    if actions is not None:
        rows = [r for r in rows if str(r.get("action")) in actions]
    return rows[-limit:]


def detect_repeat_signature(ws: Path, *, window: int = REPEAT_WINDOW,
                            cap: int = REPEAT_CAP) -> list[dict]:
    """The walking-in-circles face: dispatch observations whose
    (claim, family, tools) signature repeats past the cap inside the
    rolling window."""
    import event_loop
    rows = [r for r in event_loop._experience_rows(ws)
            if str(r.get("source")) == "dispatch"]
    tail = rows[-window:]
    counts: dict[tuple, int] = {}
    for r in tail:
        tools = r.get("tools")
        sig_key = (str(r.get("claim")), str(r.get("method_family")),
                   tuple(sorted(str(t) for t in tools))
                   if isinstance(tools, (list, tuple)) else ())
        counts[sig_key] = counts.get(sig_key, 0) + 1
    return [{"signature": json.dumps(list(sig), ensure_ascii=False,
                                     default=list)[:160], "count": n}
            for sig, n in counts.items() if n > cap]


def _fact_count_until(ws: Path, until_ts: str) -> int:
    """Verified-fact count at a window end (trust-gate statuses, mtime
    anchored — the honest derivation of a historical count)."""
    import datetime as dt
    facts_dir = ws / "facts"
    if not facts_dir.is_dir():
        return 0
    try:
        until = dt.datetime.fromisoformat(until_ts.replace("Z", "+00:00"))
    except ValueError:
        return 0
    n = 0
    for fm, _text in _facts(ws):
        st = str(fm.get("status") or "").upper()
        if st not in ("PROVEN", "VERIFIED"):
            continue
        fid = str(fm.get("id") or "")
        p = facts_dir / f"{fid}.md"
        try:
            mtime = dt.datetime.fromtimestamp(p.stat().st_mtime,
                                              tz=dt.timezone.utc)
        except (OSError, ValueError):
            continue
        if mtime <= until:
            n += 1
    return n


def _settled_claims_until(ws: Path, until_ts: str) -> int:
    """Distinct settled claims at a window end, from the terminal-
    settlement log rows (ts anchored)."""
    import datetime as dt
    try:
        until = dt.datetime.fromisoformat(until_ts.replace("Z", "+00:00"))
    except ValueError:
        return 0
    seen: set[str] = set()
    for r in _log_rows(ws, actions=("claim_settled",
                                    "task_terminal_settlement")):
        ts = str(r.get("ts") or "")
        try:
            when = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            continue
        if when <= until:
            seen.add(str(r.get("claim") or ""))
    return len(seen)


def detect_spend_yield(ws: Path, *, now=None,
                       window_min: float = SPEND_WINDOW_MIN,
                       windows: int = SPEND_WINDOWS) -> list[dict]:
    """The generalized-stall face: spend grew (strictly, toward the
    present) in EVERY window of the horizon while the verified/settled
    yield stayed flat across all windows."""
    import datetime as dt
    import event_loop
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = event_loop._experience_rows(ws)
    spends = []
    yields = []
    for i in range(windows):
        hi = now - dt.timedelta(minutes=window_min * i)
        lo = now - dt.timedelta(minutes=window_min * (i + 1))
        spend = 0.0
        for r in rows:
            try:
                ts = dt.datetime.fromisoformat(
                    str(r.get("ts") or "").replace("Z", "+00:00"))
            except ValueError:
                continue
            if lo < ts <= hi:
                for key in ("cost_t", "cost"):
                    val = r.get(key)
                    if isinstance(val, (int, float)) \
                            and not isinstance(val, bool):
                        spend += float(val)
        spends.append(spend)
        hi_iso = hi.isoformat(timespec="seconds").replace("+00:00", "Z")
        yields.append(_fact_count_until(ws, hi_iso)
                      + _settled_claims_until(ws, hi_iso))
    grew = all(s > 0 for s in spends) and all(
        a > b for a, b in zip(spends, spends[1:]))
    flat = len(set(yields)) == 1
    if grew and flat:
        return [{"spend_delta": round(spends[0] - spends[-1], 4),
                 "yield_delta": 0,
                 "windows": windows,
                 "window_min": window_min}]
    return []


def detect_stale_plans(ws: Path) -> list[dict]:
    """The stale-plan-on-new-evidence face: the existing detector, wired
    — the loop is its reader now. A missing plan is no finding (the
    planner has not written one yet)."""
    from plan_drift_detector import find_stale_plan_on_new_evidence
    plan = ws / PLAN_REL
    if not plan.is_file():
        return []
    claims = _register_claims(ws)
    try:
        warns = find_stale_plan_on_new_evidence(ws, plan, claims)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the detector never sinks
        _warn(f"stale-plan detector faulted: {type(exc).__name__}: {exc}")
        return []
    return [{"plan": PLAN_REL,
             "evidence": f"{w.get('claim_id')}: {w.get('fix')}"}
            for w in warns or []]


def detector_pass(ws: Path, seen: dict) -> list[dict]:
    """Run the A-grid and emit one TAXONOMY alarm per NEW finding (the
    declared handlers route alarms back to the planner). ``seen`` is
    the caller's in-process dedupe box (kind -> set of finding keys) —
    never persisted, never a parallel state face. Returns the emitted
    findings."""
    import event_loop
    findings: list[dict] = []
    for detector in (detect_repeat_signature, detect_spend_yield,
                     detect_stale_plans):
        try:
            findings.extend(detector(ws))
        # one detector never sinks the pass (the register/fact reads may
        # carry deeply-nested YAML: RecursionError rides with YAMLError)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RecursionError, yaml.YAMLError) as exc:
            _warn(f"{detector.__name__} faulted: "
                  f"{type(exc).__name__}: {exc}")

    kind_of = {"signature": "loop.repeat-signature",
               "spend_delta": "loop.spend-yield",
               "plan": "loop.stale-plan"}
    emitted: list[dict] = []
    for f in findings:
        key = json.dumps(f, ensure_ascii=False, sort_keys=True,
                         default=list)
        kind = next((k for probe, k in kind_of.items() if probe in f),
                    None)
        if kind is None:
            continue
        known = seen.setdefault(kind, set())
        if key in known:
            continue
        known.add(key)
        event_loop._emit_quiet(ws, kind, dict(f),
                               log_actor="event_loop",
                               log_action="detector_fired")
        emitted.append({"kind": kind, **f})
    return emitted


# --------------------------------------------------- the growth passes

def growth_mint_pass(ws: Path) -> dict:
    """The mint-claim trigger face (event-driven, rides the loop's
    worker/settle beat): un-minted situational unknowns present ->
    plan_epistemics.mint (pq_id idempotent, entropy at mint). Each
    landed mint emits the declared ``mint.claim`` event. Zero unknowns
    -> zero minting (the idempotent-RED state)."""
    import plan_epistemics
    pending = plan_epistemics.pending_mint(ws)
    if not pending:
        return {"triggered": False, "pending": 0}
    summary = plan_epistemics.mint(ws)
    return {"triggered": True, "pending": len(pending),
            "minted": len(summary.get("minted") or []),
            "refused": summary.get("refused") or []}


def _warn(text: str) -> None:
    """The module's one loud-warn face (kunglao_log dedupes)."""
    try:
        from kunglao_log import warn
        warn("planner_handler", text)
    except Exception:  # noqa: BLE001 — the stderr line is the floor
        print(f"[planner_handler] WARN (fail-open): {text}",
              file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        description="planner_handler — the loop's planner response face "
                    "(run one review + detector pass standalone)")
    ap.add_argument("workspace")
    ap.add_argument("--trigger", default="manual")
    ap.add_argument("--detectors", action="store_true",
                    help="run the detector pass too (alarms emit)")
    a = ap.parse_args(argv)
    ws = Path(a.workspace).resolve()
    bind_workspace(ws)
    receipt = planner_review(ws, {"kind": a.trigger})
    if a.detectors:
        receipt["alarms"] = detector_pass(ws, {})
    print(json.dumps(receipt, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
