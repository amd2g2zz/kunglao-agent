# -*- coding: utf-8 -*-
"""rl_digest.py — the per-decision RL digest line (the round-closure visibility face).

The RL decides every round (strategy compose, settlements, credit) but the
scrolling transcript carried none of it: an operator watching a live
session had to open ``runs/*.jsonl`` by hand to see "the RL just settled
X / is leading with family Y". This module owns the rendering of ONE
digest line over surfaces that already exist — no new stores:

    RL: lead=<method_lead|none>(<age>) last-settle=<anchor:band|none> round=<n>
       [ growth=[mint.claim:n mint.oracle:n negative.recorded:n] ]

Sources (both read-only):
  - the strategy object IN FORCE — the latest versioned tick file the
    compose single-point wrote (``rlvr.compose.read_strategy``; schema
    ``round-strategy/1``). ``lead`` and ``round`` are copied verbatim;
    the age derives from the object's own ``ts`` (never the wall clock
    standing in for a missing timestamp: an unreadable ts renders "?");
  - the settled-ledger tail (``rlvr.ledger.settled``): the newest folded
    settled row's ``anchor:band`` (the claim:outcome pair), or the
    explicit ``none`` when the ledger holds no settlement yet;
  - the loop's event registry (``runs/.event-loop.json``): the
    growth-loop event counts (``mint.claim`` / ``mint.oracle`` /
    ``negative.recorded`` — the growth-loop card's "growth events visible
    in the RL digest line" acceptance). The segment renders ONLY when at
    least one growth event exists (no growth -> the line is
    byte-identical to the pre-growth-loop template); kinds sort
    alphabetically, counts are the registry-window totals (the 200-row
    cap is the window).

Determinism wall: the line is a pure template over those fields — no
model call, no invented sentence. Same (strategy object, ledger tail) ->
byte-identical line.

Rate limit (one line per DECISION, never per event): the closure event
fires on every SubagentStop, so an unconditional line would repeat an
unchanged decision forever. ``emit`` records the emitted decision in
``runs/.rl-digest.json`` and stays SILENT while the (round, lead,
last-settle) triple is unchanged — re-arming on any real movement, plus
one idle heartbeat per ``RATE_LIMIT_MINUTES`` so the displayed age cannot
rot silently.

Fail-open by contract (the consumer-seam posture, strategy_sections.py):
no strategy object / unknown schema / unreadable ledger -> the clean
absent face (``None``, nothing printed), never an exception into the
closure face.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from _common import atomic_write_text, read_yaml
from kunglao_log import warn  # canonical warn: ONE implementation

SCHEMA = "rl-digest/1"
#: The strategy-object schema this consumer understands (the seam token
#: shared with scripts/strategy_sections.py and rlvr.compose).
STRATEGY_SCHEMA = "round-strategy/1"
#: Sibling of the strategy dir the versioned tick objects live in.
STRATEGY_DIR_REL = Path("runs") / "round-strategy"
#: The rate-limit marker: the last emitted decision (T0 state under runs/).
MARKER_REL = Path("runs") / ".rl-digest.json"
#: The chain-narrative marker: per-chain emitted state (open / steps /
#: settle content hashes + the round the step block last printed at).
#: Same T0 posture as the decision marker: what was printed, so the
#: content-hash dedup and the round throttle have a memory.
CHAIN_MARKER_REL = Path("runs") / ".rl-digest-chain.json"
CHAIN_MARKER_SCHEMA = "rl-digest-chain/1"
#: The settle snapshot's HARD line cap (the charter's style contract;
#: pinned by test — a render exceeding it is a failure, never a spill).
SNAPSHOT_MAX_LINES = 16
#: The stage block's cap inside the snapshot (the charter's action-table
#: density face; the history tables themselves live in B3's dashboard).
SNAPSHOT_STAGE_CAP = 6
#: The chain terminal -> polarity glyph (fixed symbol set: ✓ ✗).
TERMINAL_GLYPHS = {"solved": "✓", "failed": "✗", "censored": "✗",
                   "abandoned": "✗"}
#: Idle heartbeat: an unchanged decision re-emits at most this often. The
#: line carries an age, and a stale age must not sit on screen forever;
#: the window is also the spam ceiling (2 lines/hour when nothing moves).
RATE_LIMIT_MINUTES = 30
#: The user-visible line prefix every consumer/test pins on.
LINE_PREFIX = "RL:"
#: The growth-loop event kinds the digest line counts (the growth-loop
#: card: mint/negative activity appears on the operator line, not only in
#: ``runs/.event-loop.json``). Alphabetical order == the segment's
#: render order.
GROWTH_KINDS = ("mint.claim", "mint.oracle", "negative.recorded")


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _epoch(value) -> float | None:
    """ISO8601 Z -> epoch seconds; None on anything unparseable (the
    absent face, never a fabricated clock read)."""
    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, OSError):
        return None


def _fmt_age(seconds: float | None) -> str:
    """Compact deterministic age: ``42s`` / ``7m`` / ``5h`` / ``3d``.
    None (unreadable ts) -> ``?`` — the honest unknown, never 0."""
    if seconds is None:
        return "?"
    value = max(0.0, float(seconds))
    if value < 60:
        return f"{int(value)}s"
    if value < 3600:
        return f"{int(value // 60)}m"
    if value < 86400:
        return f"{int(value // 3600)}h"
    return f"{int(value // 86400)}d"


def _latest_strategy(ws: Path) -> dict | None:
    """The strategy object in force: the latest parseable versioned tick
    object, or None when none exists / the schema is unknown (the clean
    absent face — consumers stay silent, no placeholder noise)."""
    directory = Path(ws) / STRATEGY_DIR_REL
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("tick-*.yaml"), reverse=True):
        doc, err = read_yaml(path)
        if doc is None:
            if err is not None:
                warn("rl_digest.strategy", f"{path.name}: {err}")
            continue
        if doc.get("schema") != STRATEGY_SCHEMA:
            warn("rl_digest.schema",
                 f"{path.name}: schema {doc.get('schema')!r} != "
                 f"{STRATEGY_SCHEMA!r} — consumer predates producer; "
                 f"rendering nothing")
            return None
        return doc
    return None


def _growth_counts(ws: Path) -> dict[str, int]:
    """Growth-event counts off the loop's event registry (a read-only
    JOIN over a store that already exists — the module charter: no new
    stores). Fail-open, loud: an absent registry is the normal no-growth
    face (zero counts, no warn); a corrupt registry is ONE warn then
    the zero face — never an exception into the digest, never a silent
    swallow (the house silent-handler rule)."""
    try:
        from event_loop import REG_REL  # noqa: PLC0415 — lazy sibling
        path = Path(ws) / REG_REL
    except ImportError as exc:  # pragma: no cover — packaging fault
        warn("rl_digest.growth", f"import: {type(exc).__name__}: {exc}")
        return {}
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn("rl_digest.growth", f"{type(exc).__name__}: {exc}")
        return {}
    counts: dict[str, int] = {}
    for row in doc.get("events") or []:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "")
        if kind in GROWTH_KINDS:
            counts[kind] = counts.get(kind, 0) + 1
    return counts


def _last_settlement(ws: Path) -> str | None:
    """``anchor:band`` of the newest settled rollout, or None when the
    ledger carries no settlement yet. Fail-open: an unreadable ledger
    degrades to the absent face (the digest still renders)."""
    try:
        from rlvr import ledger as rl  # noqa: PLC0415 — lazy leaf import
        rows = rl.settled(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open, loud per house rule
        warn("rl_digest.ledger", f"{type(exc).__name__}: {exc}")
        return None
    if not rows:
        return None
    row = rows[-1]
    settlement = row.get("settlement") or {}
    anchor = str(row.get("anchor") or row.get("rollout_id") or "").strip()
    band = str(settlement.get("band") or "").strip()
    if not anchor:
        return None
    return f"{anchor}:{band or '?'}"


def digest(ws, *, now: datetime | None = None) -> dict | None:
    """The digest document from the strategy object in force:

        {"line", "lead", "round", "last_settle", "age_s", "growth"}

    None when no (readable, v1) strategy object is in force — the
    clean silent face every consumer contracts on. ``growth`` is the
    growth-loop event counts ({} when none — the segment is then absent
    from the line, byte-identical to the pre-growth-loop template)."""
    ws = Path(ws)
    obj = _latest_strategy(ws)
    if obj is None:
        return None
    dispatch = obj.get("dispatch") or {}
    lead = str(dispatch.get("method_lead") or "").strip() or None
    try:
        round_number = int(obj.get("tick"))
    except (TypeError, ValueError):
        warn("rl_digest.round", f"{obj.get('tick')!r}: not an int — rendering nothing")
        return None
    ts_epoch = _epoch(obj.get("ts"))
    age_s = (None if ts_epoch is None
             else round(max(0.0, _now(now).timestamp() - ts_epoch), 1))
    last_settle = _last_settlement(ws)
    growth = _growth_counts(ws)
    line = (f"{LINE_PREFIX} lead={lead or 'none'}({_fmt_age(age_s)}) "
            f"last-settle={last_settle or 'none'} round={round_number}")
    if growth:
        line += (" growth=[" + " ".join(
            f"{kind}:{count}" for kind, count in sorted(growth.items()))
            + "]")
    return {"line": line, "lead": lead, "round": round_number,
            "last_settle": last_settle, "age_s": age_s, "growth": growth}


def render(ws, *, now: datetime | None = None) -> str | None:
    """The one digest line, or None on the silent faces."""
    doc = digest(ws, now=now)
    return None if doc is None else doc["line"]


# ------------------------------------------------- the chain narrative
#
# Card B2's TUI face: chain-granular event lines over the chains() read
# view + the durable credit rows. The display is NEVER the primary
# record (N0 doctrine) — every field is a JOIN of durable rows; the
# throttles are exactly the charter's: open/settle never throttled,
# intermediate steps at most once per round (the tick axis), and the
# content-hash dedup keeps unchanged content silent.

#: the register row's plain-language slots (the chain-open line joins
#: the first non-empty one; absent -> the claim id — the honest face)
_STATEMENT_FIELDS = ("statement", "question", "summary")


def _register_row(ws: Path, claim: str | None) -> dict | None:
    """The claim's register row (None on absent/broken — fail-open)."""
    if not claim:
        return None
    try:
        reg = (yaml.safe_load(
            (Path(ws) / "claim-register.yaml")
            .read_text(encoding="utf-8")) or {}).get("claims") or []
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        return None
    for row in reg:
        if isinstance(row, dict) and str(row.get("id") or "") == claim:
            return row
    return None


def _register_statement(ws: Path, claim: str | None) -> str:
    """The plain-language problem statement (truncated; the claim id is
    the honest fallback when no register row carries one)."""
    row = _register_row(ws, claim)
    if row is not None:
        for field in _STATEMENT_FIELDS:
            text = str(row.get(field) or "").strip()
            if text:
                return text[:24]
    return str(claim or "-")


def _hash(payload) -> str:
    """The content-hash identity for one line class (the decision
    marker's posture: sha256 over the rendered content)."""
    import hashlib  # noqa: PLC0415 — local helper
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True,
                   default=str).encode()).hexdigest()


def _fmt(value) -> str:
    """A compact deterministic number face (0.5 -> '0.5', 2.01 ->
    '2.01')."""
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return "?"


def _fmt_signed(value: float) -> str:
    return f"+{value:g}" if value >= 0 else f"{value:g}"


def _round(ws: Path) -> int:
    """The tick axis (priority_ratio.round_index — the machine-
    independent round, never a wall clock)."""
    try:
        import priority_ratio  # noqa: PLC0415 — lazy sibling
        return int(priority_ratio.round_index(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open display
        warn("rl_digest.round", f"{type(exc).__name__}: {exc}")
        return 0


def _chains_view(ws: Path) -> list[dict]:
    """The chains() read view (fail-open [])."""
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling
        return rollout_chain.chains(Path(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open display
        warn("rl_digest.chains", f"{type(exc).__name__}: {exc}")
        return []


def _facts_count(ws: Path, claim: str | None) -> int | None:
    """The claim's fact-artifact count (None = the honest gap)."""
    if not claim:
        return None
    try:
        from rlvr import scalar  # noqa: PLC0415 — lazy sibling
        return sum(1 for a in scalar.fact_artifacts(Path(ws))
                   if str(a.get("claim_id") or "") == claim)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # fail-open display
        warn("rl_digest.facts", f"{type(exc).__name__}: {exc}")
        return None


def _tick_summary_line(ws: Path) -> str:
    """The tick-summary join row: the latest tick_summary row's decision
    + counts, or the explicit pending face (the tick-summary face is not
    in this base — the stub activates when the merge lands). Single
    source: the
    projection's shared join face."""
    import policy_state  # noqa: PLC0415 — the shared join face
    doc = policy_state.tick_summary_join(ws)
    if doc.get("status") != "live":
        return (f"  tick 摘要 pending"
                f"（{doc.get('reason') or 'no-tick-summary-row'}）")
    counts = doc.get("counts") or {}
    return ("  tick 摘要 "
            + " ".join(f"{k}={v}" for k, v in sorted(counts.items()))
            + f"（{doc.get('decision') or 'none'}）")


def _step_credit_rows(ws: Path, claim: str | None) -> list[dict]:
    """The claim's banked step-credit rows, oldest first (the fold-mass
    face; an unreadable log degrades to [] — never a fabricated row)."""
    if not claim:
        return []
    try:
        from rlvr import learning_seal as seal  # noqa: PLC0415
        from rlvr import q_cells  # noqa: PLC0415 — lazy sibling
        rows = seal.trusted_rows(
            q_cells.JSONLQStore(Path(ws)).observations(),
            op="rl_digest.step_credits")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open display
        warn("rl_digest.step_credits", f"{type(exc).__name__}: {exc}")
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict) \
                or str(row.get("credit_kind") or "") != "step":
            continue
        if claim not in (str(row.get("claim") or ""),
                         str(row.get("dispatch_id") or "")):
            continue
        credit = row.get("credit")
        if not isinstance(credit, (int, float)) or isinstance(credit, bool):
            continue
        out.append(row)
    return out


def _last_banked_row(ws: Path, claim: str | None) -> tuple | None:
    """The claim's LAST banked credit row as (signature_hash,
    method_family) — the cell address — plus its credit. None = the
    honest gap (no banked row / unreadable log)."""
    if not claim:
        return None
    try:
        from rlvr import learning_seal as seal  # noqa: PLC0415
        from rlvr import q_cells  # noqa: PLC0415 — lazy sibling
        rows = seal.trusted_rows(
            q_cells.JSONLQStore(Path(ws)).observations(),
            op="rl_digest.cell_move")
        last = None
        for row in rows:
            if not isinstance(row, dict):
                continue
            if claim not in (str(row.get("claim") or ""),
                             str(row.get("dispatch_id") or "")):
                continue
            if str(row.get("source") or "") == "dispatch":
                continue  # the dispatch row: an identity, not a move
            credit = row.get("credit")
            if not isinstance(credit, (int, float)) \
                    or isinstance(credit, bool):
                continue
            # the fold's cell address is (signature_hash, arm_key or
            # family) — the row's own arm_key column is the join face
            # (the keyed-consumption seam)
            last = (str(row.get("signature_hash") or ""),
                    str(row.get("arm_key") or "")
                    or str(row.get("method_family") or ""),
                    float(credit))
        return last
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open display
        warn("rl_digest.cell_move", f"{type(exc).__name__}: {exc}")
        return None


def _cell_counts(ws: Path, claim: str | None) -> tuple | None:
    """The claim cell's legacy audit-fold counts (α, β) — display-only
    telemetry; decision faces read the A1 selection fold. None = gap."""
    last = _last_banked_row(ws, claim)
    if last is None:
        return None
    try:
        from rlvr import q_cells  # noqa: PLC0415 — lazy sibling
        store = q_cells.default_store(ws)
        fold_view = q_cells.fold(store)
        cell = fold_view.cells.get((last[0], last[1]))
        if cell is None:
            return None
        return (float(getattr(cell, "success", 0.0)),
                float(getattr(cell, "failure", 0.0)))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open display
        warn("rl_digest.cell_counts", f"{type(exc).__name__}: {exc}")
        return None


def _cell_move_text(ws: Path, claim: str | None) -> str:
    """The posterior move face: the last banked credit moved the claim's
    cell by (c, 1−c), so before = after − that move. The honest gap
    face is 'cell α —' (no banked row / no fold face), never a
    fabricated move."""
    last = _last_banked_row(ws, claim)
    cell = _cell_counts(ws, claim)
    if last is None or cell is None:
        return "cell α —"
    credit = last[2]
    return (f"cell α {_fmt(cell[0] - credit)}→{_fmt(cell[0])}")


def _stage_lines(view: dict) -> list[str]:
    """The stage block: plan stages render the glyph ladder (done ✓ /
    running ▶ / open ○); no plan -> one done line per joined step id.
    The per-stage credit is NOT joinable by step_id in the durable rows
    (the step_ref rides the bank receipt only), so the credit axis
    renders at chain grain — the honest JOIN limit, never guessed."""
    steps_done = int(view.get("steps_done") or 0)
    plan = list(view.get("plan") or [])
    if plan:
        lines = []
        for i, stage in enumerate(plan):
            stage = str(stage)[:24]
            if i < steps_done:
                lines.append(f"  ✓ s{i + 1} {stage}")
            elif i == steps_done:
                lines.append(f"  ▶ s{i + 1} {stage}")
            else:
                lines.append(f"  ○ s{i + 1} {stage}")
        return lines
    return [f"  ✓ s{i + 1} {sid}"
            for i, sid in enumerate(view.get("steps") or [])]


def _plan_line(view: dict) -> str | None:
    plan = list(view.get("plan") or [])
    if not plan:
        return None
    return "  plan  " + " → ".join(str(s)[:24] for s in plan)


def _open_line(ws: Path, view: dict, round_now: int) -> str:
    """The chain-open line (the charter's fixed shape: problem
    statement + family + round)."""
    claim = str(view.get("claim") or "-")
    cid = str(view.get("chain_id") or "-")
    fam = str(view.get("family") or "-")
    stmt = _register_statement(ws, claim)
    return f"▶ {cid} 解决「{stmt}」({claim} · {fam} · R{round_now})"


def _settle_line(ws: Path, view: dict) -> str | None:
    """The settle line: polarity glyph + status + credit + the learned
    pointer + the posterior move. None while the chain is open."""
    terminal = view.get("terminal")
    if not isinstance(terminal, dict):
        return None
    status = str(view.get("status") or "")
    glyph = TERMINAL_GLYPHS.get(status, "○")
    claim = str(view.get("claim") or "-")
    credit = terminal.get("credit_units")
    credit_text = (f"+{_fmt(credit)}"
                   if isinstance(credit, (int, float)) else "+0")
    learned = str(terminal.get("learned_ref") or "-")
    return (f"{glyph} settle {claim} {status.upper()} {credit_text}"
            f" · 学到 {learned} · {_cell_move_text(ws, claim)}")


def _judge_bonus_line(ws: Path, claim: str | None) -> str:
    """The judge-bonus row (WP-R7, the judge capped-bonus contract): the
    bonus rows banked for the
    claim join here when the face has landed; until then the row is the
    explicit pending face (the stub activates when the merge lands)."""
    kind = "judge_bonus"
    try:
        from rlvr import judge_bonus  # noqa: PLC0415 — the stub seam
        kind = judge_bonus.CREDIT_KIND_JUDGE_BONUS
    except (ImportError, AttributeError) as exc:
        warn("rl_digest.judge_bonus_kind",
             f"the judge capped-bonus face is absent ({exc}) — the row "
             f"renders the explicit pending face")
    total = 0.0
    landed = False
    try:
        from rlvr import learning_seal as seal  # noqa: PLC0415
        from rlvr import q_cells  # noqa: PLC0415 — lazy sibling
        for row in seal.trusted_rows(
                q_cells.JSONLQStore(Path(ws)).observations(),
                op="rl_digest.judge_bonus"):
            if not isinstance(row, dict) \
                    or str(row.get("credit_kind") or "") != kind:
                continue
            if claim not in (str(row.get("claim") or ""),
                             str(row.get("dispatch_id") or "")):
                continue
            credit = row.get("credit")
            if isinstance(credit, (int, float)) \
                    and not isinstance(credit, bool):
                total += float(credit)
                landed = True
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open display
        warn("rl_digest.judge_bonus", f"{type(exc).__name__}: {exc}")
    if not landed:
        return ("  judge-bonus pending"
                "（the judge-capped-bonus face has not landed）")
    return f"  judge-bonus +{_fmt(total)}"


def chain_block(ws, *, chain_id: str,
                now: datetime | None = None) -> list[str]:
    """The narrative block for ONE chain (a pure render, no marker
    write): the open line + the plan line + the stage lines + the
    settle line."""
    ws = Path(ws)
    view = next((c for c in _chains_view(ws)
                 if str(c.get("chain_id") or "") == str(chain_id)), None)
    if view is None:
        return []
    round_now = _round(ws)
    out = [_open_line(ws, view, round_now)]
    plan = _plan_line(view)
    if plan is not None:
        out.append(plan)
    out.extend(_stage_lines(view))
    settle = _settle_line(ws, view)
    if settle is not None:
        out.append(settle)
    return out


def settle_snapshot(ws, chain_id: str | None = None, *,
                    now: datetime | None = None) -> list[str]:
    """The settle snapshot (the charter's <=16-line default view):
    chain-open line, the facts/tier line, the plan line, the stage
    block, the learned/posterior line, the credit decomposition
    (ladder = step + residual -> cell), the judge-bonus row and the
    tick-summary join. A pure render (the emit face decides WHEN a new
    settle prints it); the cap is HARD — the stage block is budgeted
    first and the whole block is truncated to the cap."""
    ws = Path(ws)
    view = next((c for c in _chains_view(ws)
                 if str(c.get("chain_id") or "") == str(chain_id)), None)
    if view is None:
        return []
    claim = str(view.get("claim") or "-")
    round_now = _round(ws)
    out: list[str] = [_open_line(ws, view, round_now)]
    row = _register_row(ws, claim)
    tier = str((row or {}).get("tier") or "-")
    facts = _facts_count(ws, claim)
    facts_text = "-" if facts is None else str(facts)
    out.append(f"  已知  facts {facts_text} · tier {tier}")
    plan = _plan_line(view)
    if plan is not None:
        out.append(plan)
    terminal = view.get("terminal") if isinstance(view.get("terminal"),
                                                  dict) else None
    learned = str((terminal or {}).get("learned_ref") or "-")
    move = _cell_move_text(ws, claim)
    ladder = (terminal or {}).get("credit_units")
    stages = _stage_lines(view)
    # the <=16 budget: fixed rows = open + 已知 + plan? + 学到 + credit
    # header + ladder + judge + tick = 8; stages get the remainder.
    fixed = 8 if plan is not None else 7
    stage_budget = max(0, min(SNAPSHOT_STAGE_CAP,
                              SNAPSHOT_MAX_LINES - fixed))
    out.extend(stages[:stage_budget])
    out.append(f"  学到  {learned} · {move}")
    out.append(f"  ── 信用分解（结算 {claim}）" + "─" * 12)
    if isinstance(ladder, (int, float)):
        rows = _step_credit_rows(ws, claim)
        terms = " + ".join(f"step {_fmt(r.get('credit'))}"
                           for r in rows) or "step 0"
        step_sum = round(sum(float(r.get("credit") or 0.0)
                             for r in rows), 6)
        residual = round(float(ladder) - step_sum, 6)
        cell = _cell_counts(ws, claim)
        cell_text = (f"{_fmt(cell[0])}/{_fmt(cell[1])}"
                     if cell is not None else "—")
        out.append(f"  ladder {_fmt(ladder)} = {terms}"
                   f" + residual {_fmt_signed(residual)}"
                   f" → cell {cell_text}")
    else:
        out.append("  ladder — (not settled yet)")
    out.append(_judge_bonus_line(ws, claim))
    out.append(_tick_summary_line(ws))
    return out[:SNAPSHOT_MAX_LINES]


# ------------------------------------------------- the chain emit face

def _read_chain_marker(ws: Path) -> dict:
    """The chain-narrative marker (per-chain emitted state). Corrupt/
    absent -> {} (treated as "never emitted" — emit once, then dedup)."""
    path = Path(ws) / CHAIN_MARKER_REL
    try:
        if not path.is_file():
            return {}
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn("rl_digest.chain_marker", f"{type(exc).__name__}: {exc}")
        return {}
    return doc.get("chains") if isinstance(doc, dict) \
        and isinstance(doc.get("chains"), dict) else {}


def _write_chain_marker(ws: Path, chains: dict, moment: datetime) -> None:
    """The marker write (best-effort: a failed write only re-arms the
    dedup — visibility first, the decision marker's posture)."""
    payload = {"schema": CHAIN_MARKER_SCHEMA,
               "ts": moment.astimezone(timezone.utc).isoformat(
                   timespec="seconds").replace("+00:00", "Z"),
               "chains": chains}
    try:
        atomic_write_text(ws / CHAIN_MARKER_REL,
                          json.dumps(payload, ensure_ascii=False,
                                     sort_keys=True) + "\n")
    except OSError as exc:
        warn("rl_digest.chain_marker_write",
             f"{type(exc).__name__}: {exc}")


def chain_lines(ws, *, now: datetime | None = None) -> list[str]:
    """The chain narrative's emit face: the PENDING chain lines per the
    charter's throttle contract —

      - the OPEN line prints once per open-row identity (never
        round-throttled; a chain minted mid-round prints immediately);
      - the STAGE block prints when the joined steps moved AND a new
        round arrived (intermediate steps tick-throttled) AND the
        content changed (content-hash dedup — a new round with
        unchanged content stays silent);
      - the SETTLE line prints once per terminal identity (never
        round-throttled; unchanged settle content dedups).

    The marker records what printed (runs/.rl-digest-chain.json), so a
    failed print re-arms, never locks. Fail-open: [] on any read
    problem; the marker write never gates the lines."""
    ws = Path(ws)
    moment = _now(now)
    out: list[str] = []
    state = _read_chain_marker(ws)
    printed = False
    for view in _chains_view(ws):
        cid = str(view.get("chain_id") or "")
        if not cid:
            continue
        prev = state.get(cid) or {}
        open_hash = _hash([cid, view.get("claim"), view.get("family"),
                           view.get("action"), view.get("ts")])
        steps_hash = _hash(view.get("steps") or [])
        round_now = _round(ws)
        fresh: dict = {}
        if prev.get("open") != open_hash:
            out.append(_open_line(ws, view, round_now))
            fresh["open"] = open_hash
            plan = _plan_line(view)
            if plan is not None:
                out.append(plan)
            out.extend(_stage_lines(view))
        elif prev.get("steps") != steps_hash \
                and int(prev.get("round") or 0) < round_now:
            out.extend(_stage_lines(view))
            fresh["round"] = round_now
        settle = _settle_line(ws, view)
        settle_hash = _hash(settle) if settle is not None else None
        if settle is not None and prev.get("settle") != settle_hash:
            out.append(settle)
            fresh["settle"] = settle_hash
        fresh.setdefault("open", prev.get("open"))
        fresh.setdefault("steps", steps_hash)
        fresh.setdefault("round", prev.get("round") or round_now)
        fresh.setdefault("settle", prev.get("settle"))
        fresh.setdefault("plan", prev.get("plan"))
        state[cid] = fresh
        if fresh != prev:
            printed = True
    if printed:
        _write_chain_marker(ws, state, moment)
    return out


def emit_transcript(ws, *, now: datetime | None = None) -> str | None:
    """The round-closure print face: the digest line + the pending
    chain narrative + (when a settle line is PENDING) the settle
    snapshot, joined into ONE block for the ``systemMessage`` envelope.
    The decision line keeps its OWN rate limit (the decision marker);
    the chain lines keep the charter's open/settle/step throttles. None
    on the fully-silent faces (no new decision AND no pending chain
    lines)."""
    ws = Path(ws)
    parts: list[str] = []
    # the DECISION line rides its own rate limit (the emit face writes
    # the decision marker)
    line = emit(ws, now=now)
    if line is not None:
        parts.append(line)
    # which settles are pending BEFORE the emit consumes them — the
    # snapshot rides exactly those (settle events only, never throttled)
    state = _read_chain_marker(ws)
    pending_snap: list[str] = []
    for view in _chains_view(ws):
        settle = _settle_line(ws, view)
        if settle is None:
            continue
        cid = str(view.get("chain_id") or "")
        if (state.get(cid) or {}).get("settle") != _hash(settle):
            pending_snap.append(cid)
    chain = chain_lines(ws, now=now)
    if chain:
        parts.extend(chain)
    for cid in pending_snap[:1]:
        parts.extend(settle_snapshot(ws, cid, now=now))
    return "\n".join(parts) if parts else None


def _read_marker(ws: Path) -> dict | None:
    """The last emitted decision (T0 marker). None when absent/unreadable —
    treated as "never emitted" (emit once, then re-limit)."""
    path = Path(ws) / MARKER_REL
    try:
        if not path.is_file():
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn("rl_digest.marker", f"{type(exc).__name__}: {exc}")
        return None
    return doc if isinstance(doc, dict) else None


def _unchanged_recent(marker: dict | None, doc: dict,
                      now: datetime) -> bool:
    """True when the marker holds the SAME decision and the last emit is
    inside the rate window (the suppression face)."""
    if not isinstance(marker, dict):
        return False
    same = (marker.get("round") == doc["round"]
            and marker.get("lead") == doc["lead"]
            and marker.get("last_settle") == doc["last_settle"]
            and marker.get("growth") == doc["growth"])
    if not same:
        return False
    emitted = _epoch(marker.get("ts"))
    if emitted is None:
        return False  # unreadable emit clock -> re-arm (never a silent lock)
    return (now.timestamp() - emitted) < RATE_LIMIT_MINUTES * 60


def emit(ws, *, now: datetime | None = None) -> str | None:
    """The rate-limited emit face: the digest line when this decision is
    NEW (round/lead/settlement/growth moved) or the idle window elapsed,
    else None. Records the emitted decision in the marker (best-effort:
    the write never gates the line — visibility first, a failed marker
    only re-arms the rate limit)."""
    ws = Path(ws)
    moment = _now(now)
    doc = digest(ws, now=moment)
    if doc is None:
        return None
    marker = _read_marker(ws)
    if _unchanged_recent(marker, doc, moment):
        return None
    payload = {"schema": SCHEMA,
               "ts": moment.astimezone(timezone.utc).isoformat(
                   timespec="seconds").replace("+00:00", "Z"),
               "round": doc["round"], "lead": doc["lead"],
               "last_settle": doc["last_settle"],
               "growth": doc["growth"], "line": doc["line"]}
    try:
        atomic_write_text(ws / MARKER_REL,
                          json.dumps(payload, ensure_ascii=False,
                                     sort_keys=True) + "\n")
    except OSError as exc:
        warn("rl_digest.marker_write", f"{type(exc).__name__}: {exc}")
    return doc["line"]


def main(argv: list[str] | None = None) -> int:
    """CLI face: print the (rate-limited) digest line for one workspace,
    exit 64 on a missing argument (the house usage code)."""
    import argparse  # noqa: PLC0415 — CLI-only import
    parser = argparse.ArgumentParser(
        description="Render the per-decision RL digest line.")
    parser.add_argument("workspace", nargs="?")
    parser.add_argument("--render-only", action="store_true",
                        help="bypass the rate limit (render the face)")
    args = parser.parse_args(argv)
    if not args.workspace:
        parser.print_usage()
        return 64
    line = (render(args.workspace) if args.render_only
            else emit(args.workspace))
    print(line if line else "(no digest: no strategy object in force)")
    return 0


if __name__ == "__main__":  # pragma: no cover — CLI face
    import sys

    sys.exit(main())
