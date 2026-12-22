#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mechanism_scheduler.py — #878 mechanism registry + single-host scheduler.

THE answer to "机制越来越庞大，什么在什么时候跑": every kunglao mechanism is
declared in ``mechanisms.yaml`` (schema ``kunglao.mechanisms/1``) with its
trigger, cost class and cockpit signal; the scheduler walks that registry on
every event-loop turn (the wake host). 不入册不许跑 — a mechanism that is not declared
here physically cannot run (the scheduler only ever iterates the registry),
and the three go-live prerequisites (trigger.gate / cost_class /
cockpit_signal) are rejected mechanically when missing.

Design (issue #878):
  1. registry + schema gate   — load_registry / validate_registry; a BROKEN
     registry fails CLOSED (nothing runs, mech_reject lands) — the mirror of
     "not registered => must not run" is "registry invalid => nothing runs".
  2. single-host scheduling   — the event loop is the ONLY in-session time
     host (the retired periodic tick passed this scheduler's ``run`` seam in
     before it; the seam is kept so per-script wiring stays pinned).
  3. ledger event bus         — the scheduler (not each mechanism) consumes
     the ledger tail with a persisted byte-offset incremental read (mirrors
     the #883 statusline reader's bounded-window convention); settlement /
     stall / plan_review events become trigger inputs for gates.
  4. single-tick budget       — cheap gates evaluate first (zero subprocess),
     candidates queue by cost_class (cheap -> medium -> expensive), and the
     whole scheduling pass is bounded by a wall-clock time cap; mechanisms
     that do not fit are DROPPED (reason=budget, drops counter++) and stay
     eligible next tick. A failed run is NOT a drop: rc passes through into
     last_rc for the cockpit health probe.
  5. cockpit health section   — per mechanism {last_run, next_eligible,
     drops} rides the #883 statusline snapshot.
  6. zero-LLM host face       — run_due(zero_llm=True) is the cheap-only
     pass (the retired wake-gate wrapper's shape, kept as a host face):
     cheap-only dispatch + parked-gate exemption; medium/expensive stay
     WAKE-turn (ceiling skips, not drops).

CONSTITUTIONAL ISOLATION (non-negotiable): the scheduler is a pacemaker, not
a power center. It dispatches PROPOSAL-class mechanisms declared
``channel: tick`` ONLY; hooks/os/cli/host channels are declarative entries
(the hooks channel is host lifecycle — issue #878 explicitly excludes its
migration), and no decision authority (replan application / PROVEN
promotion / budget waiver) moves here.

State: runs/.mechanisms-state.json
    {"schema": 1,
     "mechanisms": {<name>: {last_run, last_rc, drops, last_drop_reason,
                             next_eligible, runs}},
     "events": {"file": <latest ledger file name>, "offset": <int>}}

Usage:
  python mechanism_scheduler.py <ws> --plan        # what runs when (one command)
  python mechanism_scheduler.py <ws> --status      # state view
  python mechanism_scheduler.py <ws> --run         # run due mechanisms now (advisory)
  python mechanism_scheduler.py --check [--registry PATH]   # schema gate
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

import kunglao_log
from kunglao_log import iter_jsonl  # noqa: E402  (#863 Family K single source)

# #863 Family C: workspace resolution is single-sourced in ws_layout
from ws_layout import resolve_strict as _resolve_ws

SCHEMA = "kunglao.mechanisms/1"
COST_CLASSES = ("cheap", "medium", "expensive")
TRIGGER_TYPES = ("tick", "event", "settlement", "stall", "manual")
EVENT_CLASSES = ("settlement", "stall", "plan_review")
CHANNELS = ("host", "tick", "hooks", "os", "cli")
DEPTHS = ("os", "session", "workspace", "mission")

REGISTRY_PATH = Path(__file__).resolve().parent / "mechanisms.yaml"
STATE_REL = Path("runs") / ".mechanisms-state.json"

# Single-tick scheduling budget (wall-clock seconds for the whole mechanism
# pass). Cheap mechanisms finish in well under a second; the expensive tail
# (policy retro carries two <=30s inner subprocesses) is what the cap exists
# to sacrifice first.
DEFAULT_BUDGET_S = 90.0
BUDGET_ENV = "KUNGLAO_MECH_BUDGET_S"

# Bounded ledger read window (mirror of the #883 statusline reader's tail
# convention): the FIRST read of a ledger starts at the 64KB tail, later
# reads are strictly incremental from the persisted offset.
LEDGER_WINDOW_BYTES = 65_536

# Ledger action -> event-bus wake class (issue: settlement/stall/plan_review
# 事件即触发器). Only actions with real producers are mapped (#459 discipline).
EVENT_CLASS_MAP = {
    "claim_settled": "settlement",   # #880 settlement rows (write_guard face)
    "mission_stall": "stall",        # #634 mission stall fingerprint
    "plan_stall": "stall",           # ask_for_direction_gate plan-stall face
    "plan_review": "plan_review",    # #822 review ritual verdict face
}


from harness_common import utc_now_z as utc_now  # #863 Family F: single source (was a local def)


# ---------------------------------------------------------------------------
# state (one dotfile, two sections: mechanisms + event-bus offset)
# ---------------------------------------------------------------------------

def _read_json(p: Path):
    """The module's JSON read face (the Family-K parse shape)."""
    return json.loads(p.read_text(encoding="utf-8"))


def _read_state(ws: Path) -> dict:
    try:
        data = _read_json(Path(ws) / STATE_REL)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(ws: Path, state: dict) -> None:
    """Atomic write (tmp + replace — backtrack_loop discipline)."""
    path = Path(ws) / STATE_REL
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(state, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        warn("_write_state", f"{type(exc).__name__}: {exc}")


def _update_state(ws: Path, *, mechanisms: dict | None = None,
                  events: dict | None = None) -> dict:
    """Read-modify-write ONE section without touching the other (the event
    offset and the per-mechanism rows share a file but never a write)."""
    state = _read_state(ws)
    state.setdefault("schema", 1)
    if mechanisms is not None:
        merged = state.get("mechanisms") or {}
        merged.update(mechanisms)
        state["mechanisms"] = merged
    if events is not None:
        state["events"] = events
    _write_state(ws, state)
    return state


# ---------------------------------------------------------------------------
# registry + schema gate
# ---------------------------------------------------------------------------

def load_registry(path: Path | None = None) -> tuple[list[dict], list[str]]:
    """Load + validate mechanisms.yaml. Returns (entries, errors); errors
    non-empty means the registry is BROKEN and nothing may run (fail-closed)."""
    p = Path(path) if path is not None else REGISTRY_PATH
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        return [], [f"registry unreadable: {exc}"]
    except yaml.YAMLError as exc:
        return [], [f"registry unparseable yaml: {exc}"]
    if not isinstance(data, dict):
        return [], ["registry root is not a mapping"]
    errors: list[str] = []
    if data.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}, got {data.get('schema')!r}")
    for vocab, required in (("cost_classes", COST_CLASSES),
                            ("trigger_types", TRIGGER_TYPES),
                            ("event_classes", EVENT_CLASSES),
                            ("channels", CHANNELS),
                            ("depths", DEPTHS)):
        got = data.get(vocab)
        if not isinstance(got, list) or not got:
            errors.append(f"{vocab} vocabulary missing/empty")
        elif not set(required) <= set(got):
            errors.append(
                f"{vocab} vocabulary is missing required members: "
                f"{sorted(set(required) - set(got))}")
    entries = data.get("mechanisms")
    if not isinstance(entries, list) or not entries:
        errors.append("mechanisms list missing/empty")
        return [], errors

    cost_vocab = set(data.get("cost_classes") or COST_CLASSES)
    type_vocab = set(data.get("trigger_types") or TRIGGER_TYPES)
    event_vocab = set(data.get("event_classes") or EVENT_CLASSES)
    chan_vocab = set(data.get("channels") or CHANNELS)
    depth_vocab = set(data.get("depths") or DEPTHS)

    seen: set[str] = set()
    for idx, e in enumerate(entries):
        name = str((e or {}).get("name") or "").strip()
        label = name or f"#{idx}"
        if not name:
            errors.append(f"mechanism {label}: missing name")
            continue
        if name in seen:
            errors.append(f"mechanism {label}: duplicate name")
            continue
        seen.add(name)
        where = f"mechanism {name!r}"
        if not str(e.get("entry") or "").strip():
            errors.append(f"{where}: missing entry")
        channel = e.get("channel")
        if channel not in chan_vocab:
            errors.append(f"{where}: unknown channel {channel!r}")
        trig = e.get("trigger")
        if not isinstance(trig, dict) or not trig:
            errors.append(f"{where}: missing trigger")
            trig = {}
        else:
            if trig.get("type") not in type_vocab:
                errors.append(
                    f"{where}: unknown trigger type {trig.get('type')!r}")
            gate = str(trig.get("gate") or "").strip()
            if not gate:
                errors.append(f"{where}: missing trigger.gate "
                              "(go-live prerequisite)")
            elif gate not in GATES:
                errors.append(
                    f"{where}: unknown trigger.gate {gate!r} "
                    f"(known: {sorted(GATES)})")
            if channel == "tick" and trig.get("type") == "manual":
                errors.append(
                    f"{where}: channel 'tick' rejects manual trigger "
                    "(manual belongs to the cli/hooks/os declaration faces)")
            events = trig.get("events") or []
            if not isinstance(events, list) or \
                    not set(events) <= event_vocab:
                errors.append(
                    f"{where}: trigger.events must be a subset of "
                    f"event_classes, got {events!r}")
        if channel == "host" and trig.get("host") is not True:
            errors.append(f"{where}: channel 'host' requires trigger.host=true")
        if trig.get("host") is True and channel != "host":
            errors.append(f"{where}: trigger.host=true requires channel 'host'")
        if not str(e.get("cost_class") or "").strip():
            errors.append(f"{where}: missing cost_class (go-live prerequisite)")
        elif e.get("cost_class") not in cost_vocab:
            errors.append(
                f"{where}: unknown cost_class {e.get('cost_class')!r} "
                f"(known: {sorted(cost_vocab)})")
        if e.get("depth") not in depth_vocab:
            errors.append(f"{where}: unknown depth {e.get('depth')!r}")
        if not str(e.get("cockpit_signal") or "").strip():
            errors.append(
                f"{where}: missing cockpit_signal (go-live prerequisite — "
                "a mechanism with no cockpit signal is not allowed to go live)")
        argv = e.get("argv") or []
        if not isinstance(argv, list) or \
                not all(isinstance(a, str) for a in argv):
            errors.append(f"{where}: argv must be a list of strings")
        # existence validation (demolition round): an entry whose script
        # is gone from the tree is registry rot — the gate catches it,
        # never a human eye
        entry_path = p.parent.parent / str(e.get("entry") or "")
        if str(e.get("entry")) and not entry_path.is_file():
            errors.append(f"{where}: entry script missing from the tree: "
                          f"{e.get('entry')}")
    return [e for e in entries if isinstance(e, dict)], errors


def validate_registry(path: Path | None = None) -> dict:
    """The mechanical schema gate face (--check). ok=False means the registry
    is broken: the scheduler refuses to run anything (fail-closed)."""
    _entries, errors = load_registry(path)
    return {"ok": not errors, "errors": errors,
            "mechanisms": 0 if errors else len(_entries)}


# ---------------------------------------------------------------------------
# ledger event bus (byte-offset incremental read)
# ---------------------------------------------------------------------------

def read_new_events(ws: Path, *, commit: bool = True) -> dict:
    """Consume the ledger tail incrementally: read only the bytes after the
    persisted offset of the latest day file, advance past COMPLETE lines
    (a partial trailing line stays for the next pass), and map actions to
    wake classes. Mirrors the #883 reader's bounded-window convention: the
    first read of a ledger starts at a 64KB tail, not the big bang.

    commit=False is a PEEK: the identical read (same classes / counts /
    new-row face) without the offset advance — the park evaluation's
    non-consuming read, so a parked check can never steal a wake from the
    real scheduling pass that follows it.

    Fail-open everywhere: a broken ledger returns an empty class set and
    never breaks the scheduling pass."""
    ws = Path(ws)
    logs = ws / "runs" / "logs"
    counts: dict[str, int] = {}
    try:
        latest = max((p for p in logs.glob("kunglao-*.jsonl") if p.is_file()),
                     key=lambda p: p.stat().st_mtime, default=None)
        if latest is None:
            return {"classes": [], "counts": counts, "new": 0}
        size = latest.stat().st_size
    except OSError:
        return {"classes": [], "counts": counts, "new": 0}

    state = _read_state(ws)
    ev = state.get("events") or {}
    try:
        offset = int(ev.get("offset") or 0)
    except (TypeError, ValueError):
        offset = 0
    if ev.get("file") != latest.name or offset < 0 or offset > size:
        offset = 0  # first read / day rotation / truncated file
    if offset == 0:
        offset = max(0, size - LEDGER_WINDOW_BYTES)
    try:
        with latest.open("rb") as f:
            f.seek(offset)
            chunk = f.read()
    except OSError:
        return {"classes": [], "counts": counts, "new": 0}

    # only COMPLETE lines are consumed (byte-exact: no decode before split)
    cut = chunk.rfind(b"\n")
    if cut < 0:
        complete, consumed = b"", 0
    else:
        complete, consumed = chunk[:cut + 1], cut + 1
    new = 0
    # non-blank line count stays parse-independent (blank lines were never
    # counted); null rows keep reaching row.get below, byte-equivalent with
    # the pre-consolidation loop (#863 Family K)
    decoded_lines = [raw.decode("utf-8", errors="replace")
                     for raw in complete.split(b"\n") if raw.strip()]
    new += len(decoded_lines)
    for row in iter_jsonl(decoded_lines):
        cls = EVENT_CLASS_MAP.get(str(row.get("action") or ""))
        if cls:
            counts[cls] = counts.get(cls, 0) + 1
    if commit:
        _update_state(ws, events={"file": latest.name,
                                  "offset": offset + consumed})
    return {"classes": sorted(counts), "counts": counts, "new": new}


# ---------------------------------------------------------------------------
# gates (cheap: zero subprocess — state files + event classes only)
# ---------------------------------------------------------------------------

def _gate_always(ws: Path, events: set) -> bool:
    return True


def _gate_events_seen(ws: Path, events: set) -> bool:
    """H1 (autoresearch thin-base): the event-bus gate — true iff this pass
    consumed at least one ledger row mapping to a wake class (settlement /
    stall / plan_review). The tick is still the ONLY host (the bus is read
    by the same pass), but the mechanism fires on EVENTS, not cadence."""
    return bool(events)


def _gate_terminal_pending(ws: Path, events: set) -> bool:
    """The sweep's OWN pending set (the terminal-trigger slice) — true
    iff terminal claims still lack their ledger rollup row
    (rollup.pending_terminal_claims). Replaces the event-bus gate on
    notes_rollup: a claim born terminal or settled out-of-band never
    produces a claim_settled row, so the event gate starved the sweep
    (24 workspaces, 1 ever swept). An EMPTY event batch runs too;
    nothing pending costs one register read, no subprocess — the H1
    wall tax stays dead (the sweep itself is idempotent by
    construction). Gate errors propagate: run_due fails open to
    candidacy."""
    import rollup  # noqa: PLC0415 — lazy sibling (heavy import tail)
    return bool(rollup.pending_terminal_claims(ws))


def _gate_loop_unregistered(ws: Path, events: set) -> bool:
    """True while the event loop is not armed (the retired #461 cron
    marker's face): armed = a LIVE listener + refs non-empty."""
    try:
        import event_loop
        return not event_loop.listening(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # fail-open to candidacy
        warn("gate_loop_unregistered", f"{type(exc).__name__}: {exc}")
        return True


def _gate_session_dead(ws: Path, events: set) -> bool:
    """Dead-session judgment, event-loop face: not armed = dead (no LIVE
    listener / refs empty)."""
    try:
        import event_loop
        return not event_loop.listening(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # a gate must never raise
        warn("gate_session_dead", f"{type(exc).__name__}: {exc}")
        return True


def _gate_policy_due(ws: Path, events: set) -> bool:
    """#882 policy-retro wake: the cheap file gates (settlement lag / stall
    fingerprint / plan_review ritual) OR a stall/plan_review ledger event
    class seen since the last pass (the event-bus term — wakes the retro
    even when the lag is below N)."""
    if events & {"stall", "plan_review"}:
        return True
    try:
        import backtrack_loop as bl
        return bool(bl.policy_due(ws).get("due"))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # gate sources must never raise
        warn("gate_policy_due", f"{type(exc).__name__}: {exc}")
        return False


# The persisted noop-hash state — the no-progress breaker's own file. The

# ------------------------------------------------------- noop breaker
# The no-progress breaker cluster (state fingerprint / premise digest /
# noop breaker state machine / the workers-waiting exemption) MOVED HERE
# from the retired cron tick face: the single-host scheduler is their
# owner now. Consumers: the park conjunction (is_parked below), the
# mission-stall face, the wait-signal face.


def _all_workers_waiting(ws: Path, *, now=None) -> bool:
    """True when zero workers are active and at least one is WAITING with
    a FRESH heartbeat (wait-flag mtime within HEARTBEAT_STALE_MINUTES).

    A stable state fingerprint with every worker parked in the wait loop is
    idle spin-down (delivered workers heartbeat-polling for the next
    dispatch), not a stuck loop — the breaker must not trip on it. But the
    wait flag itself is a heartbeat: a fleet whose flags have all gone
    stale is a DEAD fleet mid-wait, not an idle one — without the
    freshness guard such a fleet would latch the exemption forever and
    the breaker would never rc=2 on it. The worker-liveness protocol is
    loaded by explicit path: the lib_kunglao name has hooks/scripts twins
    and ambient sys.path order must not decide which one answers. Any
    failure -> False (the breaker keeps its teeth)."""
    import datetime
    from liveness_policy import HEARTBEAT_STALE_MINUTES
    try:
        from _hooks_path import load_hooks_lib
        mod = load_hooks_lib()
        states = mod.iter_worker_states(ws)
        active, _stuck = mod.scan_active_workers(ws, states=states)
        waiting = [s for s in states if s["status"] == mod.WAITING_WORKER_STATUS]
        if active != 0 or not waiting:
            return False
        now = now or datetime.datetime.now(datetime.timezone.utc)
        cutoff = datetime.timedelta(minutes=HEARTBEAT_STALE_MINUTES)
        fresh = [s for s in waiting if (now - s["mtime"]) <= cutoff]
        return len(fresh) > 0
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # breaker failure must not fail the tick
        warn("all_workers_waiting", f"{type(exc).__name__}: {exc}")
        return False


def noop_breaker(ws: Path, current_hash: str,
                 threshold: int | None = None,
                 premise_hash: str | None = None) -> dict:
    """No-progress circuit breaker state machine (the retired cron
    tick's H1c shape, owner unchanged). Same content hash as the
    previous pass -> consecutive_noop += 1; any change resets. At >=
    threshold (env KUNGLAO_NOOP_BREAKER_N, default 6) the breaker trips:
    rc=2 is a mandatory stop, not a warning. One healthy-freeze exemption:
    when the freeze is explained by workers WAITING (zero active, >=1
    waiting) the breaker stays quiet with reason "all-workers-waiting" —
    idle spin-down, not a stall. Pure state helper — the caller owns
    persistence+rc.

    H1c (autoresearch thin-base): ``premise_hash`` (premise_digest) rides
    the persisted state as EVIDENCE of what the loop was metabolizing —
    it never participates in the equality (premise churn must not reset
    the no-op counter; see state_fingerprint)."""
    import json as _json
    import runtime_switches
    ws = Path(ws)
    n = threshold if threshold is not None else \
        runtime_switches.get_int("KUNGLAO_NOOP_BREAKER_N")
    state_path = ws / "runs" / ".heartbeat-noop.json"
    prev = {}
    try:
        prev = _json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:  # absent/corrupt -> fresh counter
        warn("noop_breaker_read", f"{type(exc).__name__}: {exc}")
        prev = {}
    if prev.get("hash") == current_hash:
        count = int(prev.get("count", 0)) + 1
    else:
        count = 1
    # the persisted premise_hash gets a READER — compare the incoming
    # digest against the previously persisted one and persist the
    # comparison verdict alongside the evidence. The RETURN shape is
    # untouched (the silent-except trace contract pins it); the verdict
    # lives in runs/.heartbeat-noop.json for postmortems. Evidence only:
    # premise churn must never gate (or reset) the trip.
    prev_premise = prev.get("premise_hash")
    premise_changed = bool(prev_premise and premise_hash
                           and prev_premise != premise_hash)
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"hash": current_hash, "count": count}
        if premise_hash is not None:
            payload["premise_hash"] = premise_hash
            payload["premise_changed"] = premise_changed
        state_path.write_text(_json.dumps(payload), encoding="utf-8")
    except (OSError, ValueError, TypeError) as exc:  # telemetry must not break the tick
        warn("noop_breaker_state_write", f"{type(exc).__name__}: {exc}")
    if count >= n and _all_workers_waiting(ws):
        return {"tripped": False, "reason": "all-workers-waiting",
                "consecutive_noop": count, "threshold": n}
    return {"tripped": count >= n, "consecutive_noop": count, "threshold": n}


def state_fingerprint(ws: Path) -> str:
    """H1c hash input — the breaker sees OUTPUT, not churn.

    Equality input = claim-register.yaml + facts/_INDEX.md (real output
    surfaces). runs/mission_ledger.yaml is EXCLUDED (the machinery's own
    appends would reset the counter), and premise-state is deliberately
    OUT of the equality input: it is hashed (premise_digest) but only as
    OBSERVABILITY — metabolizing a blocker is churn, it must not reset
    the no-op counter; a real state advance (claim-register change)
    still does."""
    import hashlib
    ws = Path(ws)
    h = hashlib.sha256()
    for rel in ("claim-register.yaml", "facts/_INDEX.md"):
        p = ws / rel
        if p.exists():
            h.update(rel.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


def premise_digest(ws: Path) -> str:
    """The premise-state hash — blockers/*.md contents ONLY
    (runs/env-state.json was excluded: it churns every cadence pass and
    carried no signal). Evidence-side only: it rides the persisted
    breaker state (runs/.heartbeat-noop.json) so a postmortem can see
    premise churn, and it NEVER participates in the no-op equality."""
    import hashlib
    ws = Path(ws)
    h = hashlib.sha256()
    bdir = ws / "blockers"
    if bdir.is_dir():
        for p in sorted(bdir.glob("*.md")):
            try:
                h.update(f"blockers/{p.name}".encode("utf-8"))
                h.update(p.read_bytes())
            except OSError as exc:
                warn("premise_digest_blocker_read",
                     f"{type(exc).__name__}: {p.name}: {exc}")
                continue
    return h.hexdigest()




# park reuses the breaker's fingerprint persistence as its UNCHANGED
# signal; the breaker stays the sole owner of the write side.
NOOP_STATE_REL = Path("runs") / ".heartbeat-noop.json"


def is_parked(ws: Path, *, events: set | None = None) -> bool:
    """The zero-work park conjunction (ALL must hold — a single miss lifts
    the park, and any evaluation trouble fails open to candidacy, i.e.
    returns False and the machinery runs):

      - zero dispatchable actions: the think seat's zero-LLM proxy count
        (its None/undecidable verdict never parks);
      - zero fresh active workers: the cadence advisor's canonical parser
        with its freshness cut (a zombie status tail is not load);
      - no fresh wake-class bus rows this pass (`events`; when not given,
        the bus is peeked WITHOUT committing the read offset, so the park
        evaluation can never steal a wake from the real pass);
      - state fingerprint unchanged since the persisted noop hash (the
        breaker's own equality input, reused read-only); a missing/corrupt
        persisted hash is a cold start and never parks — the first pass
        always runs.

    Zero subprocess by construction; the park is a cheap read-only gate."""
    try:
        ws = Path(ws)
        if events is None:
            events = set(read_new_events(ws, commit=False)["classes"])
        if events:
            return False
        import think_seat
        if think_seat.dispatchable_count(ws) != 0:
            return False
        import cadence_advisor
        if cadence_advisor.active_workers(ws):
            return False
        try:
            prev = _read_json(ws / NOOP_STATE_REL)
        except (OSError, ValueError):
            return False  # cold start: the first pass never parks
        if not isinstance(prev, dict):
            return False
        return prev.get("hash") == state_fingerprint(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # a failed park never parks
        warn("is_parked", f"{type(exc).__name__}: {exc}")
        return False


def _gate_parked(ws: Path, events: set) -> bool:
    """The zero-work park gate: DUE UNLESS the workspace is parked — a
    mechanism carrying this gate physically cannot run while the park
    conjunction holds (is_parked), on any host that walks the registry.
    Fail-open to candidacy: a crashed evaluation runs the mechanism."""
    return not is_parked(ws, events=events)


def _gate_long_round(ws: Path, events: set) -> bool:
    """The verification ladder's T1 trigger (issue 429 §1): the round is
    LONG when the coalesced verified-write count crosses the round-turn
    threshold and the debounce interval floor has elapsed. Reads the
    debounce state (fail-open: any read problem is just "not due" — the
    mechanism fires on the next pass)."""
    try:
        import verification_ladder as vlad
        return bool(vlad.t1_due(Path(ws)).get("due"))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # a gate must never raise
        warn("gate_long_round", f"{type(exc).__name__}: {exc}")
        return False


GATES = {
    "always": _gate_always,
    "events_seen": _gate_events_seen,
    "terminal_pending": _gate_terminal_pending,
    "long_round": _gate_long_round,
    "loop_unregistered": _gate_loop_unregistered,
    "session_dead": _gate_session_dead,
    "policy_due": _gate_policy_due,
    "parked": _gate_parked,
}


# ---------------------------------------------------------------------------
# scheduling
# ---------------------------------------------------------------------------

def _budget_s() -> float:
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    declared = runtime_switches.SWITCHES[BUDGET_ENV]
    value = runtime_switches.get_float(declared.name)
    return value if value >= 0 else declared.default


def next_eligible_for(entry: dict) -> str:
    """The human answer to "when does this run next" (one-command face)."""
    channel = entry.get("channel")
    if channel == "host":
        return "every tick (host)"
    if channel == "hooks":
        return "on next tool call (hooks channel)"
    if channel == "os":
        return "OS scheduler cadence (schtasks/cron)"
    if channel == "cli":
        return "on demand (CLI)"
    ttype = (entry.get("trigger") or {}).get("type")
    if ttype == "settlement":
        return "on next " + "/".join(
            (entry.get("trigger") or {}).get("events") or EVENT_CLASSES) + " event"
    if ttype == "stall":
        return "on next stall signal"
    if ttype == "event":
        return "on next ledger event"
    return "next tick"


def _mech_row(entry: dict, st: dict) -> dict:
    return {"name": entry["name"],
            "last_run": st.get("last_run"),
            "next_eligible": st.get("next_eligible")
            or next_eligible_for(entry),
            "drops": int(st.get("drops") or 0)}


def mechanisms_view(ws: Path) -> list[dict]:
    """Per-mechanism {last_run, next_eligible, drops} rows for the #883
    statusline snapshot's mechanisms health section (fail-open to [])."""
    entries, errors = load_registry()
    if errors:
        return []
    state = _read_state(Path(ws)).get("mechanisms") or {}
    return [_mech_row(e, state.get(e["name"]) or {}) for e in entries]


def mechanisms_health(ws: Path) -> list[str]:
    """Failing mechanism names as 'name(rc)' — the mechanism_health probe's
    data face. Empty list = all scheduler mechanisms clean."""
    state = _read_state(Path(ws)).get("mechanisms") or {}
    bad = []
    for name, st in sorted(state.items()):
        rc = (st or {}).get("last_rc")
        if rc is not None and rc != 0:
            bad.append(f"{name}(rc={rc})")
    return bad


def run_due(ws: Path, *, budget_s: float | None = None, runner=None,
            now: datetime | None = None, zero_llm: bool = False) -> dict:
    """One scheduling pass: registry traversal, cheap gates, cost-queued
    runs inside the time cap. Purely advisory — never raises, never gates a
    decision (constitutional isolation).

    zero_llm=True is the #1086 S20 zero-LLM host face (the wake-gate
    wrapper's own invocation, no model turn in the loop): dispatch is
    capped at cost_class 'cheap', and the 'parked' gate is exempt — the
    pass IS the parked mechanisms' time host, so the cheap clocks (env
    freshness, premise expiry, rotation induction) keep running through a
    quiet day. Medium/expensive entries are ceiling SKIPS (WAKE-turn
    only), never budget drops; the time cap and the cheap-first queue are
    unchanged."""
    ws = Path(ws)
    now = now or datetime.now(timezone.utc)
    budget = DEFAULT_BUDGET_S if budget_s is None else float(budget_s)
    start = time.monotonic()
    entries, errors = load_registry()
    if errors:
        # fail-closed: a broken registry must not run anything (the mirror
        # of 不入册不许跑). Loud face + ledger row, then bail out.
        try:
            kunglao_log.emit(ws, "orchestrator", "mech_reject",
                             detail=json.dumps({"errors": errors[:8]},
                                               ensure_ascii=False))
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:  # logging never breaks the tick
            warn("run_due", f"{type(exc).__name__}: {exc}")
        print("mechanism_scheduler: REGISTRY REJECTED — "
              f"{len(errors)} schema violation(s); nothing ran", file=sys.stderr)
        return {"ts": utc_now(), "error": errors, "ran": [], "skipped": [],
                "dropped": [], "events_seen": [], "results": {},
                "mechanisms": {}, "budget_s": budget, "elapsed_ms": 0}

    if runner is None:  # default execution seam = the tick's own runner
        def runner(script, ws_arg, *extra):  # noqa: F811 — local default
            script_path = Path(__file__).resolve().parent / script
            try:
                r = subprocess.run([sys.executable, str(script_path),
                                    str(ws), *extra],
                                   capture_output=True, text=True, timeout=60,
                                   encoding="utf-8", errors="replace")
                return {"rc": r.returncode, "stdout": r.stdout.strip()[-300:],
                        "stderr": r.stderr.strip()[-300:]}
            except (OSError, subprocess.SubprocessError, ValueError,
                    TypeError) as exc:
                return {"rc": -1, "stdout": f"EXC {exc}", "stderr": ""}

    bus = read_new_events(ws)
    event_classes = set(bus["classes"])

    results: dict[str, dict] = {}
    ran: list[str] = []
    skipped: list[str] = []
    state_updates: dict[str, dict] = {}
    candidates: list[tuple[int, int, dict]] = []
    prev_state = _read_state(ws).get("mechanisms") or {}

    for order, e in enumerate(entries):
        name = e["name"]
        row = {"next_eligible": next_eligible_for(e)}
        if e.get("channel") != "tick":
            # declaration-only channel (host/hooks/os/cli): the scheduler
            # never dispatches it — hooks stay host lifecycle (issue #878).
            skipped.append(name)
            results[name] = {"rc": 0,
                             "stdout": f"skipped: channel {e.get('channel')!r} "
                                       "is declarative (not scheduler-dispatched)",
                             "stderr": "", "skipped": True}
            state_updates[name] = row
            continue
        if zero_llm and e.get("cost_class") != "cheap":
            # #1086 S20: the zero-LLM pass dispatches cheap mechanisms only;
            # medium/expensive keep their WAKE-turn host. A skip, not a
            # budget drop — and the persisted row is preserved (the pass
            # fires all quiet day; erasing last_run/last_rc would hide a
            # failed mechanism from the cockpit health face).
            skipped.append(name)
            results[name] = {"rc": 0,
                             "stdout": "skipped: cost_class "
                                       f"{e.get('cost_class')!r} above the "
                                       "zero-LLM ceiling (cheap) — "
                                       "WAKE-turn only (#1086 S20)",
                             "stderr": "", "skipped": True}
            state_updates[name] = {**(prev_state.get(name) or {}), **row}
            continue
        gate_id = (e.get("trigger") or {}).get("gate") or "always"
        if zero_llm and gate_id == "parked":
            # #1086 S20: the zero-LLM pass is the parked mechanisms' time
            # host — the parked posture suppresses the expensive tail (the
            # ceiling above already cut it), not the cheap clocks.
            due = True
        else:
            try:
                due = GATES[gate_id](ws, event_classes)
            except (ImportError, OSError, ValueError, KeyError, TypeError,
                    AttributeError, RuntimeError,
                    yaml.YAMLError) as exc:  # a broken gate fails open to candidacy
                warn("run_due_gate", f"{type(exc).__name__}: {exc}")
                due = True
        if not due:
            skipped.append(name)
            results[name] = {"rc": 0,
                             "stdout": f"skipped: gate {gate_id!r} not due",
                             "stderr": "", "skipped": True}
            state_updates[name] = row
            continue
        candidates.append((COST_CLASSES.index(e.get("cost_class", "expensive"))
                           if e.get("cost_class") in COST_CLASSES
                           else len(COST_CLASSES),
                           order, e))

    # cheap gates first, expensive mechanisms queue at the tail (issue:
    # 廉价门先行，贵机制门控排队)
    candidates.sort(key=lambda t: (t[0], t[1]))

    dropped: list[dict] = []
    for _rank, _order, e in candidates:
        name = e["name"]
        row = {"next_eligible": next_eligible_for(e)}
        prev = prev_state.get(name) or {}
        if time.monotonic() - start >= budget:
            dropped.append({"name": name, "reason": "budget"})
            row["drops"] = int(prev.get("drops") or 0) + 1
            row["last_drop_reason"] = "budget"
            state_updates[name] = {**(state_updates.get(name) or {}), **row}
            continue
        argv = e.get("argv") or []
        script = str(e.get("entry") or "").rsplit("/", 1)[-1]
        t0 = time.monotonic()
        try:
            res = dict(runner(script, ws, *argv) or {})
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError,
                subprocess.SubprocessError) as exc:  # a crashed runner is advisory
            res = {"rc": -1, "stdout": "", "stderr": repr(exc)}
        res["duration_ms"] = int((time.monotonic() - t0) * 1000)
        results[name] = res
        ran.append(name)
        row["last_run"] = utc_now()
        row["last_rc"] = res.get("rc")
        row["runs"] = int(prev.get("runs") or 0) + 1
        row["drops"] = int(prev.get("drops") or 0)  # a failed run is NOT a drop
        state_updates[name] = {**(state_updates.get(name) or {}), **row}

    if state_updates:
        _update_state(ws, mechanisms=state_updates)

    elapsed_ms = int((time.monotonic() - start) * 1000)
    try:
        kunglao_log.emit(ws, "orchestrator", "mech_run",
                         detail=json.dumps(
                             {"ran": ran, "skipped": skipped,
                              "dropped": dropped, "events": bus["classes"],
                              "elapsed_ms": elapsed_ms},
                             ensure_ascii=False))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # logging never breaks the tick
        warn("run_due_2", f"{type(exc).__name__}: {exc}")

    mech_view = {}
    for e in entries:
        st = state_updates.get(e["name"]) or prev_state.get(e["name"]) or {}
        mech_view[e["name"]] = _mech_row(e, st)
    return {"ts": utc_now(), "error": None, "ran": ran, "skipped": skipped,
            "dropped": dropped, "events_seen": bus["classes"],
            "results": results, "mechanisms": mech_view,
            "budget_s": budget, "elapsed_ms": elapsed_ms}


def plan_view(ws: Path) -> dict:
    """THE one-command answer to "什么机制在什么时候跑": every registry entry
    with its trigger/gate/cost/depth/cockpit signal + live state + a live
    gate evaluation for the declaration-only channels."""
    ws = Path(ws)
    entries, errors = load_registry()
    state = _read_state(ws).get("mechanisms") or {}
    rows = []
    for e in entries:
        trig = e.get("trigger") or {}
        st = state.get(e["name"]) or {}
        try:
            gate_state = bool(
                GATES[str(trig.get("gate"))](ws, set())) \
                if str(trig.get("gate")) in GATES else None
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError,
                yaml.YAMLError) as exc:  # display face, never raises
            warn("plan_view_gate", f"{type(exc).__name__}: {exc}")
            gate_state = None
        rows.append({
            "name": e["name"], "entry": e.get("entry"),
            "channel": e.get("channel"),
            "trigger_type": trig.get("type"), "gate": trig.get("gate"),
            "events": trig.get("events") or [],
            "host": bool(trig.get("host")),
            "cost_class": e.get("cost_class"), "depth": e.get("depth"),
            "cockpit_signal": e.get("cockpit_signal"), "owner": e.get("owner"),
            "argv": e.get("argv") or [],
            "description": (e.get("description") or "").strip(),
            "gate_state": gate_state,
            "last_run": st.get("last_run"),
            "next_eligible": st.get("next_eligible")
            or next_eligible_for(e),
            "drops": int(st.get("drops") or 0),
            "last_rc": st.get("last_rc"),
            "runs": int(st.get("runs") or 0),
        })
    return {"schema": SCHEMA, "workspace": str(ws), "errors": errors,
            "mechanisms": rows}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    from _boot import reconfigure_stdout  # scoped: never mutates the importer

    reconfigure_stdout()  # captured stream without reconfigure (pytest capsys) tolerated
    args = sys.argv[1:] if argv is None else argv
    if "--check" in args:
        reg = None
        if "--registry" in args:
            i = args.index("--registry")
            if i + 1 < len(args):
                reg = Path(args[i + 1])
        out = validate_registry(reg)
        if out["ok"]:
            print(f"mechanism registry OK: {out['mechanisms']} mechanism(s) "
                  f"({SCHEMA})")
            return 0
        print(f"mechanism registry REJECTED ({len(out['errors'])} violation(s)):")
        for err in out["errors"]:
            print(f"  - {err}")
        return 1
    rest = [a for a in args if not a.startswith("--")]
    if not rest:
        print("Usage: mechanism_scheduler.py <ws> "
              "[--plan|--status|--run] | --check [--registry PATH]",
              file=sys.stderr)
        return 2
    ws = _resolve_ws(rest[0])
    if "--run" in args:
        out = run_due(ws)
        print(json.dumps({"ran": out["ran"], "skipped": out["skipped"],
                          "dropped": out["dropped"],
                          "events_seen": out["events_seen"],
                          "error": out["error"]}, ensure_ascii=False))
        return 0
    if "--status" in args:
        state = _read_state(ws)
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0
    # default / --plan: the one-command answer (what runs when)
    plan = plan_view(ws)
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
