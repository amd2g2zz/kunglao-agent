#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/dashboard.py — the opt-in extended dashboard face.

The display split gives this face the deep-dive job: full history and
per-chain drill-down, everything else (HUD, TUI timeline) stays with
its own faces. The contract:

  - PURE READ-ONLY JOIN: ``collect`` reads the consolidated ledgers and
    never writes a row — the display is never the primary record. The
    only byte this face ever writes is the rendered HTML page, and only
    through the opt-in gate below.
  - FULL BACKFILL: the consolidated files are append-only with file
    order = chronology, so one ``collect`` replays the entire history
    from day one — never from enable-time.
  - OPT-IN: the page (``runs/dashboard.html``) is written only when the
    operator sets ``KUNGLAO_DASHBOARD=1`` (declared in the runtime
    switch registry, ops direction, default off) or passes an explicit
    ``--html OUT`` path. Flag off = no collect, no write, zero cost.
  - PER-TICK REWRITE: while enabled the tick host re-renders the page
    each tick; the wiring point is documented at ``--watch`` (refused
    here — the tick host owns the loop, this CLI renders once).

Panels (fixed five, the deep-dive counterparts of the HUD/TUI faces):

  ACT       open chains + in-flight steps (decided, not yet resulted)
  CHAINS    per rollout chain: rounds, steps, terminal state, credit,
            and the full step drill-down (steps, settlements, learning
            deltas as the R_t / A_t credit columns)
  CURVES    win-rate curve (the winrate face reused verbatim) + the
            steps-to-settle series over the settlement-grain rows
  EVENTS    settlement / refusal / promotion tail (bounded)
  ATTENTION ranked <= 3: reject streaks nearing BLOCKED, budget
            overrun, posterior-frozen keys, censored rollouts

Data sources (all reads, one snapshot per collect):

  experience family  q-cell-action/1 + q-cell-result/1 (the chain
                     grain: rollout_id), censored/1, dispatch-reject/1,
                     step-record/2 (the settlement grain)
  settlement family  settlement-wire/1 (terminal state + promotion),
                     cost-event/1 (budget)
  runs/roi-settlements.jsonl        the winrate curve input (reused
                     through the winrate face, not re-implemented)
  runs/learning-key.json            the frozen-key doc (read via the
                     key_freeze constants; task_signature/frozen_key
                     are mint-on-read and are never called here — the
                     frozen doc is read, not minted)
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    # direct-path execution (python scripts/rlvr/dashboard.py): the
    # package parent (scripts/) is NOT on sys.path — insert it BEFORE
    # the sibling imports (the retired l1 precedent).
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rlvr import consolidated_ledger, dispatch_reject, key_freeze  # noqa: E402
from rlvr import q_cells, step_ledger, winrate  # noqa: E402

SCHEMA = "dashboard-doc/1"

#: the opt-in switch (declared in scripts/runtime_switches.py, ops
#: direction, default off; exact 1 enables)
FLAG_ENV = "KUNGLAO_DASHBOARD"

#: the rendered page (workspace-relative)
DASHBOARD_REL = "runs/dashboard.html"

#: the EVENTS panel is a tail (bounded), not an unbounded dump
EVENTS_TAIL = 50

#: the ATTENTION panel is a ranked cap — at most these many items
ATTENTION_MAX = 3

#: budget-overrun threshold (mirrors the cost gate's default hard cap —
#: the attention item is informational, cost never gates anything)
BUDGET_OVERRUN_CAP = 50.0

#: the fixed panel titles (render order; the style contract's five)
PANELS = ("ACT", "CHAINS", "CURVES", "EVENTS", "ATTENTION")

#: state glyphs — state is carried by the glyph, never by color
#: (monochrome-safe). ○ open, ✓ settled/verified, ✗ refused/unverified,
#: ▶ in flight, ▓/░ the budget bar.
GLYPH_OPEN = "○"
GLYPH_SETTLED = "✓"
GLYPH_UNVERIFIED = "✗"
GLYPH_INFLIGHT = "▶"

#: attention ranking — severity first (blocked-boundary before watch),
#: then the fixed kind priority
_SEVERITY_RANK = {"blocked-boundary": 0, "watch": 1}
_KIND_RANK = {"reject-streak": 0, "budget-overrun": 1,
              "posterior-frozen": 2, "censored-runs": 3}

#: the --watch refusal note (the tick host owns the loop; this CLI
#: renders once)
_WATCH_NOTE = (
    "--watch is not wired: the per-tick re-render belongs to the tick "
    "host loop. Wiring point: the tick face calls collect(ws) + "
    "render_html(doc) + write to runs/dashboard.html once per tick "
    "while the opt-in flag is on. Follow-up card owns the wiring.")


# ------------------------------------------------------------- the doc

def _flag_on() -> bool:
    """The opt-in gate (registry face; the switch is declared)."""
    import runtime_switches  # noqa: PLC0415 — leaf face, import-light
    return bool(runtime_switches.get_bool(FLAG_ENV))


def _now() -> str:
    from _common import utc_now_z  # noqa: PLC0415 — leaf face
    return utc_now_z()


def _num(value) -> float | None:
    """Tolerant float coercion (garbage -> None, never a raise)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _sum_rewards(values: list) -> float | None:
    """Sum the present (non-None, numeric) reward values; None when no
    value was ever recorded — absent is not zero."""
    nums = [v for v in (_num(x) for x in values) if v is not None]
    return round(sum(nums), 6) if nums else None


def _chains(trajectory: list[dict], censored: list[dict],
            wire_by_claim: dict[str, dict]) -> list[dict]:
    """Trajectory rows -> per-chain records (rollout_id grain), oldest
    chain first (first-appearance order = chronology)."""
    order: list[str] = []
    chains: dict[str, dict] = {}
    for row in trajectory:
        rid = str(row.get("rollout_id") or "")
        if not rid:
            continue
        chain = chains.get(rid)
        if chain is None:
            chain = {"_actions": [], "_results": []}
            chains[rid] = chain
            order.append(rid)
        stamp = str(row.get("schema") or "")
        if stamp.startswith("q-cell-action"):
            chain["_actions"].append(row)
        elif stamp.startswith("q-cell-result"):
            chain["_results"].append(row)

    censored_by_rollout: dict[str, list[dict]] = {}
    for row in censored:
        rid = str(row.get("rollout_id") or "")
        if rid:
            censored_by_rollout.setdefault(rid, []).append(row)

    out: list[dict] = []
    for rid in order:
        chain = chains[rid]
        actions = chain["_actions"]
        results = chain["_results"]
        steps = _steps_detail(actions, results)
        all_ts = [str(r.get("ts") or "") for r in actions + results
                  if r.get("ts")]
        cens = censored_by_rollout.get(rid, [])
        claim = next((str(a.get("target") or "") for a in actions
                      if str(a.get("target") or "").strip()), "")
        if not claim and cens:
            claim = str(cens[0].get("claim") or "")
        wire = wire_by_claim.get(claim) or {}
        settled = bool(wire.get("settled"))
        transition = wire.get("claim_transition") \
            if isinstance(wire.get("claim_transition"), dict) else {}
        out.append({
            "id": rid,
            "claim": claim,
            "state": "settled" if settled else "open",
            "oracle_verdict": str(wire.get("oracle_verdict") or ""),
            "transition_to": str(transition.get("to") or ""),
            "rounds": len(results),
            "steps": len(steps),
            "actions_n": len(actions),
            "censored_n": len(cens),
            "first_ts": all_ts[0] if all_ts else "",
            "last_ts": all_ts[-1] if all_ts else "",
            "r_t_sum": _sum_rewards([r.get("r_t") for r in results]),
            "R_t_sum": _sum_rewards([r.get("R_t") for r in results]),
            "A_t_sum": _sum_rewards([r.get("A_t") for r in results]),
            "verified_n": sum(1 for r in results if r.get("verified")),
            "steps_detail": steps,
        })
    return out


def _steps_detail(actions: list[dict], results: list[dict]) -> list[dict]:
    """One chain's step drill-down: per step_id, the decided actions and
    the result (None while in flight). First-appearance order."""
    order: list[str] = []
    by_step: dict[str, dict] = {}
    for row in actions:
        sid = str(row.get("step_id") or "")
        entry = by_step.get(sid)
        if entry is None:
            entry = {"step_id": sid, "ts": str(row.get("ts") or ""),
                     "kind": str(row.get("kind") or ""),
                     "target": str(row.get("target") or ""),
                     "params": (dict(row["params"])
                                if isinstance(row.get("params"), dict)
                                else {}),
                     "actions_n": 0, "result": None}
            by_step[sid] = entry
            order.append(sid)
        entry["actions_n"] += 1
    results_by_step: dict[str, dict] = {}
    for row in results:
        sid = str(row.get("step_id") or "")
        results_by_step.setdefault(sid, row)
    for sid, row in results_by_step.items():
        entry = by_step.get(sid)
        if entry is None:
            entry = {"step_id": sid, "ts": str(row.get("ts") or ""),
                     "kind": "", "target": "", "params": {},
                     "actions_n": 0, "result": None}
            by_step[sid] = entry
            order.append(sid)
        entry["result"] = {
            "ts": str(row.get("ts") or ""),
            "r_t": _num(row.get("r_t")),
            "verified": bool(row.get("verified")),
            "verdict": str(row.get("verdict") or ""),
            "R_t": _num(row.get("R_t")),
            "A_t": _num(row.get("A_t")),
            "cost": _num(row.get("cost")),
        }
    return [by_step[sid] for sid in order]


def _wire_by_claim(wire_rows: list[dict]) -> dict[str, dict]:
    """Latest settlement-wire row per claim (append order wins)."""
    out: dict[str, dict] = {}
    for row in wire_rows:
        claim = str(row.get("claim") or "")
        if claim:
            out[claim] = row
    return out


def _steps_to_settle(grains: list[dict],
                     wire_rows: list[dict]) -> dict:
    """Settled events -> the steps-to-settle series (the settlement
    grain: step-record/2 rows joined by claim_ref). One entry per
    settled settlement event, append order."""
    counts: dict[str, int] = {}
    for row in grains:
        claim = str(row.get("claim_ref") or "")
        if claim:
            counts[claim] = counts.get(claim, 0) + 1
    series = []
    for row in wire_rows:
        if not row.get("settled"):
            continue
        claim = str(row.get("claim") or "")
        series.append({"claim": claim,
                       "steps": counts.get(claim, 0),
                       "settled_ts": str(row.get("ts") or ""),
                       "oracle_verdict": str(row.get("oracle_verdict")
                                             or "")})
    steps_n = [s["steps"] for s in series]
    summary = {"n": len(series),
               "min": min(steps_n) if steps_n else None,
               "max": max(steps_n) if steps_n else None,
               "mean": (round(sum(steps_n) / len(steps_n), 2)
                        if steps_n else None)}
    return {"series": series, "summary": summary}


def _events(reject_rows: list[dict],
            wire_rows: list[dict]) -> list[dict]:
    """Settlement / refusal / promotion rows -> the merged bounded tail
    (stable order: ts, then kind, then claim; oldest first)."""
    out: list[dict] = []
    for row in wire_rows:
        claim = str(row.get("claim") or "")
        out.append({"ts": str(row.get("ts") or ""), "kind": "settlement",
                    "claim": claim,
                    "settled": bool(row.get("settled")),
                    "oracle_verdict": str(row.get("oracle_verdict") or ""),
                    "reason": str(row.get("reason") or "")})
        transition = row.get("claim_transition")
        if isinstance(transition, dict) and transition.get("ok") \
                and str(transition.get("to") or ""):
            out.append({"ts": str(row.get("ts") or ""), "kind": "promotion",
                        "claim": claim,
                        "from": str(transition.get("from") or ""),
                        "to": str(transition.get("to") or "")})
    for row in reject_rows:
        outcome = row.get("o") if isinstance(row.get("o"), dict) else {}
        out.append({"ts": str(row.get("ts") or ""), "kind": "refusal",
                    "claim": str(row.get("claim_ref") or ""),
                    "reason": str(outcome.get("class") or "")})
    out.sort(key=lambda e: (e["ts"], e["kind"], e["claim"]))
    return out[-EVENTS_TAIL:]


def _frozen_doc(ws: Path) -> dict | None:
    """The frozen-key doc, read-only (tolerant; schema-checked against
    the key_freeze constants). Never mints: task_signature and
    frozen_key are mint-on-read faces and are NOT called here."""
    p = ws / key_freeze.FROZEN_REL
    if not p.is_file():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(doc, dict) \
            or str(doc.get("schema") or "") != key_freeze.FROZEN_SCHEMA:
        return None
    return doc


def _attention(ws: Path, costs: list[dict],
               censored: list[dict], frozen: dict | None) -> list[dict]:
    """The ranked attention items (<= ATTENTION_MAX). Ranking: severity
    (blocked-boundary before watch), then the fixed kind priority, then
    subject — stable and clock-free. The reject feedback face runs its
    own fail-open read (register-scoped)."""
    items: list[dict] = []
    feedback = dispatch_reject.feedback_face(ws)
    by_claim = feedback.get("by_claim") or {}
    for claim in feedback.get("exhausted") or []:
        slot = by_claim.get(claim) or {}
        items.append({"kind": "reject-streak",
                      "severity": "blocked-boundary",
                      "subject": claim,
                      "detail": (f"{slot.get('count', 0)}x "
                                 f"{slot.get('reason', '')} (retry max "
                                 f"{dispatch_reject.REJECT_RETRY_MAX})")})
    for claim in feedback.get("active") or []:
        slot = by_claim.get(claim) or {}
        items.append({"kind": "reject-streak", "severity": "watch",
                      "subject": claim,
                      "detail": (f"{slot.get('count', 0)}x "
                                 f"{slot.get('reason', '')} (retry max "
                                 f"{dispatch_reject.REJECT_RETRY_MAX})")})
    if costs:
        last = costs[-1]
        amounts = [a for a in (_num(r.get("amount")) for r in costs)
                   if a is not None]
        latest = amounts[-1] if amounts else 0.0
        if latest >= BUDGET_OVERRUN_CAP:
            items.append({"kind": "budget-overrun", "severity": "watch",
                          "subject": str(last.get("source") or "cost"),
                          "detail": (f"latest {latest:.2f} / total "
                                     f"{sum(amounts):.2f} over "
                                     f"{len(amounts)} events")})
    if frozen:
        keys = frozen.get("keys") \
            if isinstance(frozen.get("keys"), dict) else {}
        if keys:
            items.append({"kind": "posterior-frozen", "severity": "watch",
                          "subject": "learning-key",
                          "detail": (f"{len(keys)} family keys frozen at "
                                     f"the task anchor")})
    if censored:
        last = censored[-1]
        items.append({"kind": "censored-runs", "severity": "watch",
                      "subject": str(last.get("env") or ""),
                      "detail": (f"{len(censored)} censored rollouts; "
                                 f"latest: {last.get('reason') or ''}")})
    items.sort(key=lambda i: (_SEVERITY_RANK.get(i["severity"], 9),
                              _KIND_RANK.get(i["kind"], 9), i["subject"]))
    return items[:ATTENTION_MAX]


def collect(ws, *, now: str | None = None) -> dict:
    """One read-only JOIN snapshot -> the dashboard doc (schema
    dashboard-doc/1). Absent ledgers are empty panels, never an error;
    each family is read once per collect (the reject feedback face
    performs its own register-scoped read)."""
    wsp = Path(ws)
    trajectory = q_cells.trajectory_rows(wsp)
    wire_rows = consolidated_ledger.read(wsp, "settlement",
                                         schema_prefix="settlement-wire")
    grains = step_ledger.read_step_grains(wsp)
    reject_rows = dispatch_reject.reject_rows(wsp, history_max=None)
    censored = q_cells.censored_rows(wsp)
    costs = consolidated_ledger.read(wsp, "settlement",
                                     schema_prefix="cost-event")
    frozen = _frozen_doc(wsp)

    wire_by_claim = _wire_by_claim(wire_rows)
    chains = _chains(trajectory, censored, wire_by_claim)
    open_chains = [c for c in chains if c["state"] == "open"]
    in_flight = [{"chain": c["id"], "step_id": s["step_id"],
                  "ts": s["ts"], "kind": s["kind"]}
                 for c in chains for s in c["steps_detail"]
                 if s["result"] is None]
    events = _events(reject_rows, wire_rows)
    attention = _attention(wsp, costs, censored, frozen)

    return {
        "schema": SCHEMA,
        "ws": str(wsp.resolve()),
        "generated": now or _now(),
        "counts": {"chains": len(chains),
                   "open_chains": len(open_chains),
                   "steps": sum(c["steps"] for c in chains),
                   "events": len(events),
                   "attention": len(attention)},
        "act": {"open_chains": open_chains,
                "in_flight_steps": in_flight},
        "chains": chains,
        "curves": {"winrate": winrate.face(wsp),
                   "steps_to_settle": _steps_to_settle(grains, wire_rows)},
        "events": events,
        "attention": attention,
    }


# --------------------------------------------------------------- html

def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _table(headers: list[str], rows: list[list[str]]) -> str:
    """A plain HTML table (no classes needed beyond the page style)."""
    if not rows:
        return "<p>(empty)</p>"
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                   for row in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def _step_glyph(step: dict) -> str:
    result = step.get("result")
    if result is None:
        return GLYPH_INFLIGHT
    return GLYPH_SETTLED if result.get("verified") else GLYPH_UNVERIFIED


def _fmt_reward(value) -> str:
    if value is None:
        return ""
    return f"{value:+.2f}" if value < 0 else f"{value:.2f}"


def _chain_state_glyph(chain: dict) -> str:
    if chain.get("censored_n"):
        return GLYPH_UNVERIFIED
    return GLYPH_SETTLED if chain.get("state") == "settled" else GLYPH_OPEN


def render_html(doc: dict) -> str:
    """The doc -> one self-contained HTML page. Stdlib-only, no script
    element at all (monochrome-safe by construction: state rides the
    fixed glyph set, never color)."""
    doc = doc or {}
    counts = doc.get("counts") or {}
    act = doc.get("act") or {}
    curves = doc.get("curves") or {}
    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>kunglao-agent dashboard</title>",
        "<style>",
        "body{font-family:ui-monospace,Menlo,Consolas,monospace;"
        "margin:2rem;color:#111;background:#fff}",
        "h1{font-size:1.3rem}h2{font-size:1.1rem;margin-top:2rem}",
        "h3{font-size:1rem;margin-top:1rem}",
        ".meta{color:#555}",
        "table{border-collapse:collapse;margin:.5rem 0}",
        "th,td{border-bottom:1px solid #ccc;padding:.2rem .6rem;"
        "text-align:left;vertical-align:top}",
        "section{margin-bottom:1.5rem}",
        "</style>",
        "</head>",
        "<body>",
        "<h1>kunglao-agent dashboard</h1>",
        f'<p class="meta">schema {_esc(doc.get("schema"))} · '
        f'ws <code>{_esc(doc.get("ws"))}</code> · '
        f'generated {_esc(doc.get("generated"))}</p>',

        '<section id="act">',
        "<h2>ACT</h2>",
        f"<p>{GLYPH_INFLIGHT} in-flight steps: "
        f'{counts.get("open_chains", 0)} open chain(s), '
        f'{len(act.get("in_flight_steps") or [])} in-flight step(s)</p>',
        _table(
            ["chain", "st", "claim", "rounds", "steps", "last_ts"],
            [[f'<a href="#chain-{_esc(c.get("id"))}">{_esc(c.get("id"))}'
              f"</a>", _chain_state_glyph(c), _esc(c.get("claim")),
              str(c.get("rounds", 0)), str(c.get("steps", 0)),
              _esc(c.get("last_ts"))]
             for c in act.get("open_chains") or []]),
        _table(["chain", "step", "kind", "ts"],
               [[_esc(s.get("chain")), GLYPH_INFLIGHT,
                 _esc(s.get("step_id")), _esc(s.get("kind")),
                 _esc(s.get("ts"))]
                for s in act.get("in_flight_steps") or []]),
        "</section>",
    ]

    parts.append('<section id="chains">')
    parts.append("<h2>CHAINS</h2>")
    chains = doc.get("chains") or []
    parts.append(_table(
        ["chain", "st", "claim", "rounds", "steps", "r_t", "R_t", "A_t",
         "ver", "cens", "oracle", "last_ts"],
        [[f'<a href="#chain-{_esc(c.get("id"))}">{_esc(c.get("id"))}</a>',
          _chain_state_glyph(c), _esc(c.get("claim")),
          str(c.get("rounds", 0)), str(c.get("steps", 0)),
          _fmt_reward(c.get("r_t_sum")), _fmt_reward(c.get("R_t_sum")),
          _fmt_reward(c.get("A_t_sum")), str(c.get("verified_n", 0)),
          str(c.get("censored_n", 0)), _esc(c.get("oracle_verdict")),
          _esc(c.get("last_ts"))]
         for c in chains]))
    for chain in chains:
        parts.append(f'<h3 id="chain-{_esc(chain.get("id"))}">'
                     f'chain {_esc(chain.get("id"))} — '
                     f'{_chain_state_glyph(chain)} '
                     f'{_esc(chain.get("state"))} · '
                     f'claim {_esc(chain.get("claim") or "(none)")}'
                     "</h3>")
        parts.append(_table(
            ["st", "step", "kind", "ts", "r_t", "verdict", "R_t", "A_t",
             "cost"],
            [[_step_glyph(s), _esc(s.get("step_id")), _esc(s.get("kind")),
              _esc(s.get("ts")),
              _fmt_reward((s.get("result") or {}).get("r_t")),
              _esc((s.get("result") or {}).get("verdict")),
              _fmt_reward((s.get("result") or {}).get("R_t")),
              _fmt_reward((s.get("result") or {}).get("A_t")),
              _fmt_reward((s.get("result") or {}).get("cost"))]
             for s in chain.get("steps_detail") or []]))
    parts.append("</section>")

    win = curves.get("winrate") or {}
    settle = curves.get("steps_to_settle") or {}
    settle_series = settle.get("series") or []
    settle_summary = settle.get("summary") or {}
    parts.append('<section id="curves">')
    parts.append("<h2>CURVES</h2>")
    overall = win.get("overall") or {}
    parts.append(
        f"<p>win-rate n={_esc(win.get('n_settlements', 0))} "
        f"rate={_esc(overall.get('rate'))} "
        f"(P={_esc(overall.get('positive', 0))} "
        f"N={_esc(overall.get('negative', 0))})</p>")
    for fam, d in sorted((win.get("by_family") or {}).items()):
        parts.append(f"<p>family {_esc(fam)}: "
                     f"n={_esc(d.get('positive', 0) + d.get('negative', 0))}"
                     f" rate={_esc(d.get('rate'))}</p>")
    parts.append(
        f"<p>steps-to-settle n={_esc(settle_summary.get('n', 0))} "
        f"min={_esc(settle_summary.get('min'))} "
        f"max={_esc(settle_summary.get('max'))} "
        f"mean={_esc(settle_summary.get('mean'))}</p>")
    parts.append(_table(
        ["claim", "steps", "settled_ts", "oracle"],
        [[_esc(s.get("claim")), str(s.get("steps", 0)),
          _esc(s.get("settled_ts")), _esc(s.get("oracle_verdict"))]
         for s in settle_series]))
    parts.append("</section>")

    parts.append('<section id="events">')
    parts.append("<h2>EVENTS</h2>")
    parts.append(_table(
        ["ts", "kind", "claim", "detail"],
        [[_esc(e.get("ts")), _esc(e.get("kind")), _esc(e.get("claim")),
          _esc(_event_detail(e))]
         for e in doc.get("events") or []]))
    parts.append("</section>")

    parts.append('<section id="attention">')
    parts.append("<h2>ATTENTION</h2>")
    attention = doc.get("attention") or []
    if attention:
        parts.append(_table(
            ["#", "severity", "kind", "subject", "detail"],
            [[str(i), _esc(a.get("severity")), _esc(a.get("kind")),
              _esc(a.get("subject")), _esc(a.get("detail"))]
             for i, a in enumerate(attention, start=1)]))
    else:
        parts.append("<p>(nothing flagged)</p>")
    parts.append("</section>")

    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts)


def _event_detail(event: dict) -> str:
    kind = str(event.get("kind") or "")
    if kind == "settlement":
        tail = "settled" if event.get("settled") else "unsettled"
        verdict = str(event.get("oracle_verdict") or "")
        reason = str(event.get("reason") or "")
        return " ".join(x for x in (tail, verdict, reason) if x)
    if kind == "promotion":
        return f"{event.get('from')} -> {event.get('to')}"
    if kind == "refusal":
        return str(event.get("reason") or "")
    return ""


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    """CLI: python scripts/rlvr/dashboard.py <ws> [--html OUT] [--json]

    Renders once. The per-tick loop belongs to the tick host (the
    --watch note names the wiring point and is refused here)."""
    ap = argparse.ArgumentParser(
        prog="dashboard.py",
        description="opt-in extended dashboard — one read-only JOIN over "
                    "the consolidated ledgers, rendered to a single "
                    "self-contained HTML page")
    ap.add_argument("workspace", help="workspace root")
    ap.add_argument("--html", metavar="OUT", default=None,
                    help="force one render to OUT even when the opt-in "
                         "flag is off")
    ap.add_argument("--json", action="store_true",
                    help="machine-readable doc on stdout")
    ap.add_argument("--watch", action="store_true",
                    help="not wired: the per-tick re-render belongs to "
                         "the tick host (refused; prints the wiring "
                         "point)")
    args = ap.parse_args(argv)

    if args.watch:
        print(_WATCH_NOTE)
        return 2

    forced = args.html is not None
    if not forced and not _flag_on():
        print(f"dashboard: off ({FLAG_ENV} unset) — pass --html OUT to "
              f"force one render, or set {FLAG_ENV}=1")
        return 0

    doc = collect(args.workspace)
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True))

    out = Path(args.html) if forced \
        else Path(args.workspace) / DASHBOARD_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(doc), encoding="utf-8")
    counts = doc["counts"]
    print(f"dashboard: {counts['chains']} chain(s), "
          f"{counts['open_chains']} open, {counts['events']} event(s), "
          f"{counts['attention']} attention item(s) -> {out}")
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
