#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.9.38 — heartbeat_tick.py: ONE-command heartbeat tick (mechanical part).

The heartbeat LOOP has a platform limit: Claude Code's cron can only fire a
prompt at the LLM, it cannot run scripts directly. Every prior design made the
tick N LLM-executed steps (selfcheck/reconcile/renew/heartbeat-check), so a busy
or compacted orchestrator skipped steps or the whole tick — the recurring
'heartbeat lost / monitoring stopped' report.

This script collapses the MECHANICAL steps of the tick into ONE command. The LLM
fires it, reads the JSON report, and does only what needs cognition (ping stuck
workers, dispatch). Fewer steps = fewer failure modes.

Steps executed (idempotent, all safe to re-run):
  0. hooks_selfcheck  — (a) import-time verifies all 9 WIRE_UP_HOOK_FILES via
                        derive_hook_subset (loud fail on registry drift); (b) run-time
                        checks 4 liveness-chain hooks (heartbeat_touch/worker_budget/
                        dispatch_gate/worker_pulse) in project settings.json; auto-rebuilds
                        via --wire-up if missing; warns on global leftover hooks (#258)
                        auto-rebuilt via --wire-up if dropped (v1.9.37)
  1. reconcile        — rebuild [active_workers] from worker-status-*.md +
                        plan-redteam-*.md (verifier visibility, v1.9.37)
  6. renew            — refresh hooks TTL + heartbeat last_tick_ts
  7. heartbeat-check  — assert last_tick_ts < 35 min old
  8. oracle-check     — task-oracle.yaml registered (#473 gate power-on;
                        report field oracle_registered + actionable line
                        when missing; report-only, never fails the tick)
  9. mechanisms       — #878: registry-driven scheduling pass. The tick is
                        the ONLY time host; every mechanism declared in
                        scripts/mechanisms.yaml (trigger/cost_class/
                        cockpit_signal schema-gated, 不入册不许跑) is
                        scheduled here — cheap gates first, expensive
                        mechanisms queued, single-pass time cap. Legacy
                        report keys (env_state/monitor/feedback/
                        verify_watch/rollup_sweep/think/backtrack) are
                        back-filled from the scheduler results; the full
                        face rides report["mechanisms"]. Think-seat
                        contract unchanged: a waiting seat REPLACES the
                        empty action_taken (#711 E1). Whole pass is
                        advisory — never weighed into rc/alert.

Output: runs/.heartbeat-tick.json (report) + stdout summary. Exit 0 = all OK,
1 = heartbeat stale, project hooks missing, or selfcheck failed (LLM must act;
the report's per-step stderr tails carry the failure text), 2 = usage error
(#6: unknown flag rejected by argparse, or a workspace path that does not
exist — the tick runs on an INITIALIZED workspace and never creates one, so a
typo'd/flag arg can no longer be materialized as a garbage directory tree).

The report carries `action_taken` (issue #237): the orchestrator fills what
convergence action this tick produced (dispatched/verified/solved/reactivated);
an empty field means the tick idled — a fault signal (tokens burned).

Usage: python heartbeat_tick.py <workspace>
"""
import argparse
import json
import subprocess
import sys
import datetime
# #534: observability lifeline — module-level emit on load.
import kunglao_log  # noqa: E402

# issue 275 batch-2, both trace arms (issue 275 allows emit / sidecar /
# rate-limited WARN): fault-class degradations take the rate-limited stderr
# WARN (warn — the _zof_warn pattern of issue 276; one ws per process, so
# op is the key). The import-time module_emit degradation is the exception:
# other modules import THIS one for its helpers (the statusline health face
# imports _oracle_registered), and hook-embedded processes must keep stderr
# empty (token-zero) — so it lands in the sidecar dict (_note) and main()
# drains it into runs/.heartbeat-tick.json, the tick's own sidecar.
_WARN_LAST: dict[str, str] = {}
_DEGRADED: dict[str, str] = {}


# the boot-order warn twin: kunglao_log.warn is canonical, but this
# module runs before that import lands — the shape is deliberate,
# the rate-limit state is NOT shared with the canonical face.
def warn(op: str, reason: str) -> None:
    if _WARN_LAST.get(op) == reason:
        return
    _WARN_LAST[op] = reason
    print(f"[kunglao-agent] heartbeat_tick WARN (fail-open): {op}: {reason}",
          file=sys.stderr)


def _note(op: str, reason: str) -> None:
    if op not in _DEGRADED:
        _DEGRADED[op] = reason


# #534 observability lifeline — HISTORY: this used to be a module-level
# emit on load, but `ws` only exists inside main(), so the NameError was
# swallowed into degraded.module_emit and EVERY tick report shipped the
# bogus degradation (#413). The "module wired" emit now lives in main(),
# after ws resolution — an import of this module emits nothing.
from pathlib import Path

import hook_activation as ha

SKILL_DIR = Path(__file__).resolve().parent.parent  # kunglao-agent/ (scripts/ -> root)
SCRIPTS = SKILL_DIR / "scripts"

# Renewal-margin early warning (issue #365): a tick chain that is ALIVE but
# cadence-mismatched with the 30-min TTL renews just before expiry — the one
# silent-gate case no other anomaly surfaces. 10 min = a third of the TTL:
# enough lead time to act before the NEXT tick misses the renewal entirely.
# #597: the 10-min value is single-sourced in liveness_policy (rationale there).
from liveness_policy import (  # noqa: E402
    HEARTBEAT_STALE_MINUTES, RENEW_MARGIN_LOW_MINUTES)
RENEW_MARGIN_LOW_LINE = "[hooks] renewal margin low (<10 min) — check tick cadence vs 30-min TTL"

# #863 Family C: workspace resolution is single-sourced in ws_layout
# (the #228 strict family: arg wins, probe, exit 2 — never guess).
from ws_layout import resolve_strict as _resolve_ws  # noqa: E402


from harness_common import utc_now_z as utc_now  # #863 Family F: single source (was a local def)

# #801 Face 1: the pre-LLM wake gate. A quiet 5-min cron wake re-read the
# whole session context to conclude "no-op" — ~750k input tok/h at 60k
# context, ZERO analysis output. The wake verdict is now computed HOST-SIDE
# (wake_verdict below) and the OS scheduler runs the tick DIRECTLY: a prompt
# is injected ONLY on watchdog.fired / wake-class bus events / park-expiry.
# In --wake-gate mode a quiet verdict exits 0 with a `QUIET:` marker (the
# cron injects nothing); a wake verdict exits 3 with `WAKE:` (inject the
# loop prompt). Silence is the honest idle.
PARK_EXPIRY_TICKS_DEFAULT = 36  # ~3h at the 5m cadence: one honest re-proof
WAKE_STATE_REL = Path("runs") / ".wake-gate.json"


def wake_verdict(*, watchdog_fired: bool = False,
                 watchdog_reasons: list | None = None,
                 tick_events: 'set | list | tuple' = (),
                 quiet_streak: int = 0,
                 expiry_ticks: int | None = None) -> dict:
    """The #801 wake predicate (pure; main() owns persistence + rc).

    Wake iff ANY of:
      - the watchdog fired (cadence gap / stuck worker / failed step);
      - this pass consumed fresh wake-class bus events
        (settlement/stall/plan_review — the analysis moved);
      - park-expiry: the zero-work park has held >= expiry_ticks
        consecutive quiet passes (one periodic honest re-proof; prevents
        an eternal latch).

    Returns {"needed": bool, "reasons": [str, ...]}. A quiet verdict is
    the zero-token idle: nothing gets injected.
    """
    reasons: list[str] = []
    if watchdog_fired:
        wr = [str(r) for r in (watchdog_reasons or [])]
        if wr:
            reasons.extend(f"watchdog:{r}" for r in wr)
        else:
            reasons.append("watchdog:fired")
    if tick_events:
        reasons.append("events:" + ",".join(sorted(set(tick_events))))
    expiry = PARK_EXPIRY_TICKS_DEFAULT if expiry_ticks is None else expiry_ticks
    if not reasons and expiry > 0 and quiet_streak >= expiry:
        reasons.append(f"park-expiry:{quiet_streak}-quiet-ticks")
    return {"needed": bool(reasons), "reasons": reasons}


def run(script: str, ws: Path, *extra: str) -> dict:
    try:
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / script), str(ws), *extra],
            capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace",
        )
        # stdout AND stderr tails both ride the report (#381): a crashed step
        # (e.g. hooks_selfcheck import-time registry drift) prints its
        # traceback to stderr — stdout-only storage dropped the failure text,
        # leaving an rc=1 step mute in the report.
        return {"rc": r.returncode, "stdout": r.stdout.strip()[-300:],
                "stderr": r.stderr.strip()[-300:]}
    except Exception as exc:
        return {"rc": -1, "stdout": f"EXC {exc}", "stderr": ""}


def _renew_margin_low(ws: Path) -> bool:
    """True when < RENEW_MARGIN_LOW_MINUTES of the current activation remains.

    Fail-open by design (#365): missing/corrupt state, unparseable expiry —
    return False (no warning). The margin check must never fail the tick.
    """
    try:
        expires = ha.read_state(ws).get("expires_at")
        if not expires:
            return False
        exp = datetime.datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
        margin = exp - datetime.datetime.now(datetime.timezone.utc)
        return margin < datetime.timedelta(minutes=RENEW_MARGIN_LOW_MINUTES)
    except Exception:
        return False


def _oracle_registered(ws: Path) -> bool:
    """#473 gate power-on: true iff the workspace carries a non-empty
    task-oracle.yaml (the completion-gate anchor init registers + Phase 0
    backfills). Fail-open on read errors -> False (reported, never crashes
    the tick); does NOT change the tick exit code by itself (the
    selfcheck/renew/heartbeat rc weights stay authoritative)."""
    try:
        p = ws / "task-oracle.yaml"
        if not p.exists() or not p.read_text(encoding="utf-8").strip():
            return False
        # #473 review HIGH-1: the init skeleton marker is not a registered
        # oracle — the Phase-0 backfill (user's verbatim task) is what
        # powers the completion gate. Marker still present = still
        # unregistered (the nag line below must fire).
        return "pending-user-input-backfill" not in p.read_text(encoding="utf-8")
    except OSError:
        return False


ORACLE_MISSING_LINE = (
    "[gate] task-oracle.yaml not registered — the closing gate chain is "
    "unpowered; run Phase 0 backfill (write the user's task verbatim into "
    "task-oracle.yaml) before completion can be judged (#473)"
)


def _all_workers_waiting(ws: Path, *, now: 'datetime.datetime | None' = None) -> bool:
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
    try:
        # #863 Family B + #671: scripts→hooks loads go through the
        # append-only bridge (_hooks_path), never a raw insert(0) — the
        # canonical loader caches the hooks twin under its own name.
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
    except Exception:  # noqa: BLE001 — breaker failure must not fail the tick
        return False


def noop_breaker(ws: Path, current_hash: str,
                 threshold: int | None = None,
                 premise_hash: str | None = None) -> dict:
    """#634 Part B: no-progress circuit breaker state machine.

    Same content hash as the previous tick → consecutive_noop += 1; any
    change resets. At >= threshold (env KUNGLAO_NOOP_BREAKER_N, default 6)
    the breaker trips: the loop prompt treats rc=2 as a mandatory stop,
    not a warning. One healthy-freeze exemption: when the freeze is
    explained by workers WAITING (zero active, >=1 waiting) the breaker
    stays quiet with reason "all-workers-waiting" — idle spin-down, not a
    stall. Pure state helper — main() owns persistence+rc.

    H1c (autoresearch thin-base): `premise_hash` (premise_digest) rides the
    persisted state as EVIDENCE of what the loop was metabolizing — it
    never participates in the equality (premise churn must not reset the
    no-op counter; see state_fingerprint)."""
    import json as _json
    import runtime_switches
    ws = Path(ws)
    n = threshold if threshold is not None else \
        runtime_switches.get_int("KUNGLAO_NOOP_BREAKER_N")
    state_path = ws / "runs" / ".heartbeat-noop.json"
    prev = {}
    try:
        prev = _json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — absent/corrupt → fresh counter
        prev = {}
    if prev.get("hash") == current_hash:
        count = int(prev.get("count", 0)) + 1
    else:
        count = 1
    # issue 380 P3-3: the persisted premise_hash gets a READER — compare the
    # incoming digest against the previously persisted one and persist the
    # comparison verdict alongside the evidence. The RETURN shape is
    # untouched (the issue 275 trace contract pins it); the verdict lives in
    # runs/.heartbeat-noop.json for postmortems. Evidence only: premise
    # churn must never gate (or reset) the trip.
    prev_premise = prev.get("premise_hash")
    premise_changed = bool(prev_premise and premise_hash
                           and prev_premise != premise_hash)
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"hash": current_hash, "count": count}
        if premise_hash is not None:
            # H1c: evidence only — the premise digest never gates the trip.
            payload["premise_hash"] = premise_hash
            payload["premise_changed"] = premise_changed
        state_path.write_text(_json.dumps(payload), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — telemetry must not break the tick
        warn("noop_breaker_state_write", f"{type(exc).__name__}: {exc}")
    if count >= n and _all_workers_waiting(ws):
        return {"tripped": False, "reason": "all-workers-waiting",
                "consecutive_noop": count, "threshold": n}
    return {"tripped": count >= n, "consecutive_noop": count, "threshold": n}


def state_fingerprint(ws: Path) -> str:
    """#634 Part B hash input — H1c (autoresearch thin-base): the breaker
    sees OUTPUT, not churn.

    Equality input = claim-register.yaml + facts/_INDEX.md (real output
    surfaces). Changes vs the pre-H1 input (register + _INDEX + mission
    ledger):
      - runs/mission_ledger.yaml is EXCLUDED: the tick itself appends V_m
        history to it once per settle window (cockpit sample) with zero
        loop output — machinery churn alone reset the no-op counter, so the
        breaker never tripped through a pure burn (H1 premise (c): the
        campaign's no-output metabolism fooled the breaker).
      - premise-state is deliberately OUT of the equality input: it is
        hashed (below) but as OBSERVABILITY, not as a reset trigger.
        runs/env-state.json carries tick-fresh ts fields (env_state_probe
        rewrites it every tick) and blockers/*.md bodies are rewritten by
        premise metabolism/premise_expiry — hashing either into the
        equality input would reset the counter on machinery cadence and
        the breaker could never trip. Metabolizing a blocker (rewriting
        state around a false premise) is churn: it must not reset the
        no-op counter; a real state advance (claim-register change) still
        does.

    The premise digest (blockers/*.md contents only, issue 380 P3-3) is
    exposed via premise_digest() so the breaker state can carry it as
    evidence (what the loop was metabolizing) without it gating the trip.
    """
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
    """H1c: the premise-state hash — blockers/*.md contents ONLY
    (issue 380 P3-3: runs/env-state.json was hashed here too, but env_state_probe
    rewrites it every tick, so the persisted digest churned every tick and
    carried no signal; the digest must be stable under tick cadence and
    move only when premise metabolism rewrites a blocker).

    Evidence-side only: it rides the persisted breaker state
    (runs/.heartbeat-noop.json) so a postmortem can see premise churn, and
    it NEVER participates in the no-op equality (hashing it there would
    reset the counter on cadence rewrites — blocker bodies via
    premise_expiry). The persisted value now has a READER: noop_breaker
    compares it against the incoming digest and reports premise_changed."""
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


def _mission_history_due(ws: Path) -> bool:
    """issue 8 cockpit cadence gate — now a DELEGATE (issue 380 P3-7): the rule
    lives in mission_ledger.history_due so the
    eval runner's settle face shares the exact same semantics (a second
    un-gated sampler was the finding). Kept as a named wrapper to
    preserve the tick's monkeypatch/import face."""
    try:
        import mission_ledger as _ml
    except Exception:  # noqa: BLE001 — the gate must never fail the tick
        return False
    return _ml.history_due(ws)


def _run_mechanisms(ws: Path, runner, *, zero_llm: bool = False) -> dict:
    """#878 mechanism-scheduler face: one registry-driven scheduling pass
    (mechanisms.yaml, schema-gated + fail-closed on a broken registry),
    with the legacy tick-report keys back-filled from the scheduler results.

    The migration moves the TRIGGER, not the report contract: the loop
    prompt and the per-step wiring tests still consume
    env_state / monitor / feedback / verify_watch / rollup_sweep / think /
    backtrack verbatim, and `runner` stays THIS module's execution seam so
    per-script wiring keeps its monkeypatch point. zero_llm=True routes
    the #1086 S20 zero-LLM host posture into the scheduler (cheap-only
    dispatch + parked-gate exemption). Returns
    {"mechanisms": <compact face>, <legacy_key>: <result>, ...}."""
    import mechanism_scheduler as ms
    sched = ms.run_due(ws, runner=runner, zero_llm=zero_llm)
    payload = {"mechanisms": {
        "ts": sched["ts"], "ran": sched["ran"], "skipped": sched["skipped"],
        "dropped": sched["dropped"], "events_seen": sched["events_seen"],
        "budget_s": sched["budget_s"], "elapsed_ms": sched["elapsed_ms"],
        "error": sched["error"],
        "mechanisms": sched["mechanisms"]}}
    for name, key in ms.LEGACY_REPORT_KEYS.items():
        res = sched["results"].get(name)
        if res is not None:
            payload[key] = dict(res)
    return payload


def main(argv: list[str] | None = None) -> int:
    """argv: explicit CLI args (defaults to sys.argv[1:]) — lets the kunglao.py
    router pass the caller's workspace instead of the router's own argv
    (issue #370: bare main() resolved the subcommand token "tick" as the ws)."""
    # UTF-8 stdout unification (same pattern as scripts/mcp_probe.py) — scoped
    # to CLI execution so importing this module never mutates the importer's
    # stdout (kunglao.py router imports it). Without it the #365 warn line's
    # em-dash prints as cp936 on a GBK console/pipe and the caller's UTF-8
    # read sees mojibake (#457 triage #6).
    from _boot import reconfigure_stdout

    reconfigure_stdout()  # captured stream without reconfigure (pytest capsys) tolerated
    args = sys.argv[1:] if argv is None else argv
    # #6: argparse owns the CLI boundary — flags (--help, --anything) can no
    # longer be swallowed by _resolve_ws as a workspace path and mkdir'd into
    # a garbage tree. --help prints usage + exits 0 with zero side effects;
    # an unknown flag is a usage error (stderr + exit 2, argparse default).
    parser = argparse.ArgumentParser(
        prog="heartbeat_tick.py",
        description="ONE-command heartbeat tick (mechanical part): "
                    "selfcheck/reconcile/renew/heartbeat-check/oracle-check/"
                    "mechanisms against an initialized kunglao workspace.")
    parser.add_argument(
        "workspace", nargs="?", default=None,
        help="initialized workspace directory (default: probe cwd, then "
             "cwd/<workspace_dir>; never created — init owns that)")
    parser.add_argument(
        "--origin", choices=("manual", "cron"), default="manual",
        help="#616 tick provenance: 'cron' marks a tick executed from the "
             "durable /loop cron prompt (the one channel whose execution "
             "proves the scheduled loop ran); 'manual' (default) marks "
             "every direct/in-session run, including the re-arm chain. The "
             "durable sidecar row carries it; --reset-continuity honors "
             "only cron rows as proof the loop fired.")
    parser.add_argument(
        "--reset-continuity", action="store_true",
        help="#415: gated continuity-baseline reset for VERIFIED FRESH "
             "DEPLOYS — rotates runs/.heartbeat.log and rebuilds "
             "tick_history from now. Refused (fail-closed) when a "
             "cron-provenance tick row (origin=cron) or an unmarked legacy "
             "tick row exists, or the heartbeat state is older than 24h: "
             "those are real stalls (or unknown provenance), and the "
             "bounded re-arm chain is the remedy — a recovered cadence "
             "clears the stale gap within one window of on-cadence ticks.")
    parser.add_argument(
        "--wake-gate", action="store_true",
        help="#801 Face 1: pre-LLM wake-gate mode for the OS scheduler — "
             "the cron runs the tick DIRECTLY (zero LLM). Quiet verdict -> "
             "stdout QUIET: + exit 0 (inject nothing); wake verdict "
             "(watchdog fired / wake-class events / park-expiry) -> stdout "
             "WAKE: + exit 3 (inject the loop prompt). rc=2 breaker stop "
             "still wins.")
    parser.add_argument(
        "--zero-llm", action="store_true",
        help="#1086 S20: this pass is hosted with NO model turn in the loop "
             "(the wake-gate wrapper's own invocation). The machinery pass "
             "dispatches cheap tick mechanisms only — medium/expensive and "
             "the think seat keep their WAKE-turn host; the parked posture "
             "no longer suppresses the cheap clocks. The in-session tick "
             "the loop prompt teaches does NOT carry this flag.")
    parsed = parser.parse_args(args)
    if parsed.zero_llm and not parsed.wake_gate:
        parser.error("--zero-llm requires --wake-gate "
                     "(the zero-LLM host is the wake-gate wrapper)")
    ws_arg = parsed.workspace or None
    # A path-shaped positional must EXIST: the tick writes telemetry into the
    # ws (runs/ via the report write + noop_breaker), so a nonexistent path
    # would otherwise be materialized as a garbage directory tree. Exit 2
    # keeps the #228 strict family's "never guess a workspace" semantics.
    if ws_arg is not None and not Path(ws_arg).is_dir():
        print(f"ERROR: workspace {ws_arg!r} is not an existing directory — "
              "heartbeat_tick runs on an initialized workspace and never "
              "creates one (run kunglao init first)", file=sys.stderr)
        return 2
    ws = _resolve_ws(ws_arg)
    # event-wakeup topology: capture the PRE-tick durable-activity stamp
    # BEFORE this tick appends its own row - the watchdog's heartbeat-gap
    # verdict must see the cadence that LED HERE, not the bookkeeping this
    # tick is about to write (its own row can never mask a real gap).
    try:
        import loop_watchdog as _lw
        _pre_tick_activity = _lw.last_activity(ws)
    except Exception:  # noqa: BLE001 - watchdog is fail-open, never fatal
        _pre_tick_activity = None
        _lw = None
    # #415.3: the gated fresh-deploy reset face — early exit, it is not a
    # tick (nothing else in this run may execute off a reset).
    if parsed.reset_continuity:
        from heartbeat import reset_continuity_baseline
        result = reset_continuity_baseline(ws)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("status") == "reset" else 1
    # #415.1: THIS is a real main-flow tick — land the durable tick row
    # (actor="tick") so continuity counts real cadence, never hook pulses
    # (the sidecar had only hook/register rows before: hook activity then
    # masqueraded as ticks and deploy-day quiet gaps looked like dead crons).
    # #616: the row carries its PROVENANCE (origin) — 'cron' only when this
    # run came from the durable /loop prompt (--origin cron), 'manual' for
    # every direct/in-session run. The reset gate distinguishes the two.
    try:
        from heartbeat import append_tick_log
        append_tick_log(ws, actor="tick", origin=parsed.origin)
    except Exception as exc:  # noqa: BLE001 — telemetry must never kill the tick
        _note("tick_row", f"{type(exc).__name__}: {exc}")
    # #534 observability lifeline, #413 fix: the "module wired" row lands
    # HERE (resolved ws), not at import time — the import-time form could
    # never succeed and poisoned every report with degraded.module_emit.
    try:
        kunglao_log.emit(ws, actor="heartbeat_tick", action="dispatch",
                         detail="module wired")
    except Exception as exc:  # noqa: BLE001 — telemetry must never kill the tick
        _note("module_emit", f"{type(exc).__name__}: {exc}")
    # action_taken (issue #237): the tick MUST produce a convergence action or a
    # mechanical convergence argument. The orchestrator fills this field after
    # reading the report — what it dispatched / verified / solved / reactivated.
    # An empty field is the idle-tick fault signal (tokens burned with no action).
    report = {"ts": utc_now(), "workspace": str(ws), "action_taken": ""}
    if _DEGRADED:
        # issue 275 sidecar drain: import-time degradations land in the
        # report (conditional key — reports without degradations keep their
        # pre-batch byte shape).
        report["degraded"] = dict(_DEGRADED)

    report["selfcheck"] = run("hooks_selfcheck.py", ws)
    report["reconcile"] = run("hook_activation.py", ws, "--reconcile")
    # step 6 — renew, with pre-renewal margin warning (#365): measured BEFORE
    # --renew overwrites expires_at. Diagnostic only: the renew always runs,
    # healthy margin stays silent (field + line appear only when low).
    if _renew_margin_low(ws):
        report["renew_margin_low"] = True
        print(RENEW_MARGIN_LOW_LINE)
    report["renew"] = run("hook_activation.py", ws, "--renew")
    report["heartbeat"] = run("hook_activation.py", ws, "--heartbeat-check")
    # step 8 (#473): oracle registration check — one report field + one
    # actionable stdout line when missing (mechanical催告; the LLM reading
    # the tick acts). Report-only: rc weights unchanged.
    report["oracle_registered"] = _oracle_registered(ws)
    if not report["oracle_registered"]:
        print(ORACLE_MISSING_LINE)
    # #878: registry-driven mechanism scheduling — the tick is the ONLY time
    # host, so the advisory children are no longer hand-wired here. The
    # scheduler walks mechanisms.yaml (schema gate: trigger/cost_class/
    # cockpit_signal prerequisites, 不入册不许跑), evaluates cheap gates
    # first, queues expensive mechanisms by cost class, and enforces the
    # single-pass time cap. Fail-open like every other watcher: a crashed
    # scheduler is recorded and NEVER fails the tick. Sits where the old
    # hand-wired advisory block sat — before the report write and before the
    # cockpit sample + snapshot, so both still reflect the post-retro lag.
    # The zero-work park posture: when the parked conjunction holds (zero
    # dispatchable actions, zero fresh active workers, no fresh wake-class
    # bus rows, state fingerprint unchanged since the persisted noop hash;
    # a cold start never parks), the settlement/cockpit block is skipped
    # and the machinery runs at the host's ceiling — the tick budget stays
    # with the analysis instead of re-proving a quiet workspace. The
    # liveness core above, the watchdog verdict and the noop breaker below
    # stay armed on every parked pass; the breaker (not the park) owns the
    # stop verdict, so a parked chain escalates exactly as an idle chain
    # always did. The park never lengthens cadence past the activation TTL
    # — it is the cadence advisor's quiet branch at its ceiling, nothing
    # more. Fail-open: a crashed park evaluation degrades to NOT-parked
    # (the machinery runs), and action_taken names the park (an empty field
    # is the idle fault).
    # #1086 S20 — the zero-LLM host split: a pass driven by the wake-gate
    # wrapper (--zero-llm; no model turn in the loop) runs the machinery at
    # the CHEAP ceiling with the parked gate exempted — the cheap clocks
    # (env freshness / premise expiry / rotation induction) keep running
    # through a quiet day, or they lose their only run window the moment
    # the park engages. An in-session pass (with or without --wake-gate;
    # the loop prompt's own tick line) keeps the #740 posture verbatim:
    # parked -> full machinery skip, unparked -> the full cost-queued pass
    # (medium/expensive and the think seat keep their WAKE-turn host).
    parked = False
    try:
        import mechanism_scheduler as _ms
        parked = _ms.is_parked(ws)
    except Exception as exc:  # noqa: BLE001 — a failed park never parks
        warn("park_evaluation", f"{type(exc).__name__}: {exc}")
    if parked and not parsed.zero_llm:
        report["mechanisms"] = {"ran": [], "skipped": [], "dropped": [],
                                "events_seen": [], "parked": True}
        report["parked"] = {
            "reason": ("dispatchable=0 active=0 events=0 "
                       "fingerprint=unchanged"),
            "wake": []}
        report["action_taken"] = (
            "PARK zero-work idle posture — no dispatchable action, no "
            "active worker, no fresh event; machinery skipped this pass")
    else:
        try:
            if parsed.zero_llm:
                payload = _run_mechanisms(ws, runner=run, zero_llm=True)
            else:
                payload = _run_mechanisms(ws, runner=run)
        except Exception as exc:  # noqa: BLE001 — a crashed scheduler never fails the tick
            payload = {"mechanisms": {"error": [f"scheduler unavailable: {exc}"],
                                      "ran": [], "skipped": [], "dropped": []}}
        report["mechanisms"] = payload.pop("mechanisms")
        report.update(payload)
        if parked:
            # zero-LLM parked pass: the park posture still names itself and
            # still skips the settlement/cockpit block below — only the
            # machinery ceiling moved.
            report["mechanisms"]["parked"] = True
            report["parked"] = {
                "reason": ("dispatchable=0 active=0 events=0 "
                           "fingerprint=unchanged"),
                "wake": []}
            report["action_taken"] = (
                "PARK zero-work idle posture — no dispatchable action, no "
                "active worker, no fresh event; cheap mechanisms ran in "
                "the zero-LLM gate pass")
    # H1a (autoresearch thin-base): the tick's forensics faces ride the
    # ledger event bus. `events_seen` = the wake classes this pass consumed
    # (settlement/stall/plan_review); no event -> the faces are skipped and
    # the report simply omits them ("delete nothing — gate the faces behind
    # the event trigger"). Liveness core (selfcheck/reconcile/renew/
    # heartbeat-check/oracle) stays unconditional.
    tick_events = set((report.get("mechanisms") or {}).get("events_seen") or [])
    # #127: detector liveness — DORMANT detectors (evaluated, never fired)
    # surface as a ONE-TIME WARN (the #600 DORMANT_SENTINEL generalized to
    # every detector emitting the detector_eval/detector_fired pair). The
    # report carries the names; the nag line prints from dormant_warn.
    # Fail-open like every watcher: a crashed liveness read never fails
    # the tick. H1a: runs only when this pass saw a semantic event.
    if tick_events:
        try:
            import detector_liveness as _dl
            dormant = _dl.dormant_warn(ws)
            if dormant:
                report["detector_dormant"] = dormant
        except Exception as exc:  # noqa: BLE001 — liveness evidence must not fail the tick
            warn("detector_liveness", f"{type(exc).__name__}: {exc}")
    # #759 H1: THINK seat contract — a seat that REPORTS waiting with an
    # artifact substitutes action_taken (idle != EMPTY, #711 E1); anything
    # else keeps the orchestrator-filled #237 contract. Guarded: a scheduler
    # face without the think key (crash / registry fail-closed) skips too.
    if isinstance(report.get("think"), dict):
        try:
            think = json.loads(report["think"].get("stdout") or "{}")
        except ValueError:
            think = {}
        if isinstance(think, dict) and think.get("waiting") and think.get("artifact"):
            report["action_taken"] = f"THINK {think['artifact']}"

    sc = report["selfcheck"].get("stdout", "")[:80]
    hb = report["heartbeat"].get("stdout", "")[:120]
    rc_sc = report["selfcheck"].get("rc", -1)
    rc_renew = report["renew"].get("rc", -1)
    rc_hb = report["heartbeat"].get("rc", -1)
    # #617: the decisive rc reaches the summary; failures carry a loud banner
    # and a truncation-immune alert field in the persisted report.
    first_failure = None
    for name, rc in (("selfcheck", rc_sc), ("renew", rc_renew), ("heartbeat", rc_hb)):
        if rc != 0 and first_failure is None:
            first_failure = {"step": report[name].get("script", name), "rc": rc}
    report["alert"] = first_failure is not None
    report["first_failure"] = first_failure

    # event-wakeup topology: the cron heartbeat demotes to a TRUE watchdog -
    # the loop guidance fires ONLY when an expected event did not arrive
    # (cadence gap / silent worker / failed maintenance step). A quiet
    # verdict makes this wake a NO-OP for the LLM (the loop prompt reads
    # report["watchdog"]). Fail-open: a watchdog error never fails the tick.
    try:
        if _lw is None:
            import loop_watchdog as _lw
        report["watchdog"] = _lw.evaluate(
            ws,
            failed_steps=[name for name, rc in
                          (("selfcheck", rc_sc), ("renew", rc_renew),
                           ("heartbeat", rc_hb)) if rc != 0],
            activity=_pre_tick_activity)
        if report["watchdog"].get("fired"):
            print("*** WATCHDOG: expected event(s) missed - "
                  + "; ".join(report["watchdog"]["reasons"])
                  + " - act on these reasons only (event-wakeup topology) ***")
    except Exception as exc:  # noqa: BLE001 - watchdog never fails the tick
        warn("loop_watchdog", f"{type(exc).__name__}: {exc}")

    # #801 Face 1: the wake verdict rides every report; main() owns the
    # park-expiry streak persistence (runs/.wake-gate.json). The streak
    # accrues ONLY across parked passes; any wake reason resets it (the
    # wake happened).
    _prev_streak = 0
    try:
        _wstate = json.loads(
            (ws / WAKE_STATE_REL).read_text(encoding="utf-8"))
        _prev_streak = int(_wstate.get("quiet_streak", 0))
    except Exception:  # noqa: BLE001 — absent/corrupt streak = fresh counter
        _prev_streak = 0
    _wd = report.get("watchdog") or {}
    _streak_incl = (_prev_streak + 1) if parked else 0
    wake = wake_verdict(
        watchdog_fired=bool(_wd.get("fired")),
        watchdog_reasons=list(_wd.get("reasons") or []),
        tick_events=tick_events,
        quiet_streak=_streak_incl)
    report["wake"] = dict(wake, quiet_streak=_streak_incl)
    try:
        (ws / WAKE_STATE_REL).write_text(json.dumps({
            "quiet_streak": 0 if wake["needed"] else _streak_incl,
            "ts": utc_now()}), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — streak write never fails the tick
        warn("wake_state_write", f"{type(exc).__name__}: {exc}")

    # #801 R2a: tripped warn families surface in EVERY tick report — an
    # owned-noise state (circuit-break/escalate/downgrade per family) must
    # never live in an unread file again (the 41h-nobody-called shape).
    _wb_path = ws / Path("runs") / ".warn-breaker.json"
    if _wb_path.exists():  # absent state is the quiet normal — no warn spam
        try:
            _wb = json.loads(_wb_path.read_text(encoding="utf-8"))
            if _wb.get("families"):
                report["warn_breaker"] = _wb
        except (OSError, ValueError) as exc:
            warn("warn_breaker_state",
                 f"corrupt breaker state ignored: {type(exc).__name__}: "
                 f"{exc}")

    out = ws / "runs" / ".heartbeat-tick.json"
    try:
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — the report write never fails the tick
        warn("report_write", f"{type(exc).__name__}: {exc}")

    # #634 Part B: no-progress circuit breaker — N consecutive identical
    # state fingerprints is the suspended-workspace burn the issue documented
    # ($230+ of self-referential TTL renewal). rc=2 is a MANDATORY stop for
    # the loop prompt, mirroring how BLOCKED forces self-recovery.
    breaker_rc = None
    try:
        br = noop_breaker(ws, state_fingerprint(ws),
                          premise_hash=premise_digest(ws))
        if br["tripped"]:
            report["idle_circuit_breaker"] = {
                "tripped": True,
                "consecutive_noop": br["consecutive_noop"],
                "threshold": br["threshold"],
            }
            try:
                out.write_text(json.dumps(report, indent=2),
                               encoding="utf-8")
            except Exception as exc:  # noqa: BLE001 — breaker re-write is fail-open
                warn("breaker_report_write", f"{type(exc).__name__}: {exc}")
            print(f"*** IDLE CIRCUIT BREAKER: {br['consecutive_noop']} "
                  f"consecutive no-op ticks (>= {br['threshold']}) — "
                  f"PARK or end the session (#634) ***")
            breaker_rc = 2
    except Exception:  # noqa: BLE001 — breaker failure must not fail the tick
        breaker_rc = None

    # #873: per-checkpoint 座舱采样——V/D/ETA + cost/burn 落账。
    # mission_ledger 缺失的旧 workspace 跳过（零噪声）；异常 fail-open。
    # #8: the tick is also the SETTLEMENT host — update() stamps PROVEN
    # claims' answers_question -> PQ answered (idempotent, every tick);
    # value_m() appends the V_m history point that feeds V_m/d_slope, gated
    # by _mission_history_due so the trajectory samples once per window.
    # (H1a: the old `settlement_hosted` flag only proved ledger EXISTENCE —
    # true every tick — and gated nothing anymore; the snapshot face moved
    # to the real event gate `tick_events` above.)
    # Parked passes skip the block with the machinery (the park/preserved
    # split) — a quiet workspace re-proves nothing.
    if not parked:
        try:
            if (ws / "runs" / "mission_ledger.yaml").exists():
                import mission_ledger as _ml
                _ml.update(ws)
                if _mission_history_due(ws):
                    _ml.value_m(ws)
                from tuition_curve import cockpit_summary
                kunglao_log.emit(
                    Path(ws), actor="heartbeat_tick",
                    action="cockpit_sample",
                    detail=json.dumps(cockpit_summary(ws),
                                      ensure_ascii=False))
                # #801 Face 3: the machine:analysis ratio rides the tick
                # report when the capture hook has persisted a face.
                _cr = Path(ws) / "runs" / ".cockpit-ratio.json"
                if _cr.exists():
                    report["cockpit_ratio"] = json.loads(
                        _cr.read_text(encoding="utf-8"))
                    out.write_text(json.dumps(report, indent=2),
                                   encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 — cockpit 采样永不打断 tick
            warn("cockpit_sample", f"{type(exc).__name__}: {exc}")

    # step 11b (#142 follow-up, dual-use display): the SAME entropy-honesty
    # values the statusline renders ride the tick report. Computed AFTER the
    # settlement/cockpit block, so the frontier reflects this tick's
    # settlements, with the PREVIOUS STORED snapshot as the trend baseline
    # (the snapshot below is not written yet — both faces trend against the
    # same baseline). Decision-side consumers (policy/strategy arbiter)
    # read the display's numbers from the single-source module, never a
    # second computation. The report was serialized early (rc summary,
    # :416) — re-serialize here so the face lands in
    # runs/.heartbeat-tick.json, the same re-write pattern the #634
    # breaker uses. Fail-open like every report field.
    # H1a (autoresearch thin-base): EVENT-GATED — the entropy face rides the
    # ledger event bus (settlement/stall/plan_review), not bare tick
    # cadence; with no event the report omits the face (nothing deleted).
    if tick_events:
        try:
            import entropy_face
            _h = entropy_face.face(ws)
            report["h_bits"] = _h["h_bits"]
            report["h_pq"] = _h["h_pq"]
            report["h_trend"] = _h["h_trend"]
            out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 — a report face never fails the tick
            warn("entropy_face", f"{type(exc).__name__}: {exc}")

    # Issue 218: the Thompson rank face rides the same report — ONE
    # computation (scripts/rank_face.py) shared with the statusline snapshot:
    # the latest rank_feeds run (top claim + sampled score + age/staleness)
    # plus the emit-path health bit, so a crashed rank_feeds emit is visible
    # decision-side while the ranking result itself stays untouched. Its own
    # block (not folded into the entropy try) so neither face can take the
    # other down; fail-open like every report field.
    # H1a: EVENT-GATED (same trigger as the entropy face).
    if tick_events:
        try:
            import rank_face
            _r = rank_face.face(ws)
            report["rank"] = _r["rank"]
            report["rank_log"] = _r["rank_log"]
            out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 — a report face never fails the tick
            warn("rank_face", f"{type(exc).__name__}: {exc}")

    # step 11d (#342): the verify-backlog face rides the same report —
    # PARTIAL-fact count + the stalest partial's age in ticks, the
    # timeliness twin of the VERIFY_STALE anti-starvation event. Same face
    # contract as h_bits/rank: ONE computation shared with the display
    # consumers (scripts/verify_backlog_face.py), own try block so neither
    # face can take the other down, fail-open like every report field.
    # H1a: EVENT-GATED (same trigger as the entropy face).
    if tick_events:
        try:
            import verify_backlog_face
            _vb = verify_backlog_face.face(ws)
            report["verify_backlog"] = _vb["verify_backlog"]
            out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 — a report face never fails the tick
            warn("verify_backlog_face", f"{type(exc).__name__}: {exc}")

    # step 11c (#142 refinement, event-driven): when this tick HOSTED a
    # settlement/rollup (mission ledger present), that IS a semantic event
    # — it moved the frontier, and the display would otherwise lag it
    # indefinitely during LLM-idle. Write the snapshot here, AFTER the
    # report face above (same computed values, same stored baseline) and
    # with NO tool-use flow required. A ledger-less workspace hosts no
    # settlement event and writes nothing; beyond this, writes stay
    # event-only (tool use via heartbeat_touch) — stale is truthful.
    # Fail-open like every display dependency.
    # H1a: the pre-H1 gate was ledger EXISTENCE (true on every initialized
    # workspace, i.e. every tick) — the honest event gate is the bus: the
    # snapshot writes only when this pass consumed a semantic event.
    if tick_events:
        try:
            import statusline_snapshot as _sls
            _sls.write_snapshot(ws)
        except Exception as exc:  # noqa: BLE001 — 快照永不打断 tick
            warn("snapshot_write", f"{type(exc).__name__}: {exc}")

    # the per-tick audit join row (host=heartbeat_tick): the cron host's
    # end-of-tick face, joining the tick's durable rows. Runs before the
    # verdict prints so every return path below is post-row. Fail-open in
    # its own cage: the row never fails the tick (same posture as every
    # report field above).
    try:
        from tick_summary import emit_tick_summary
        emit_tick_summary(ws, host="heartbeat_tick")
    except Exception as exc:  # noqa: BLE001 — the row never fails the tick
        warn("tick_summary", f"{type(exc).__name__}: {exc}")

    action = report["action_taken"] or "(EMPTY — must be filled: what was dispatched/verified/resolved/reactivated)"
    print(f"heartbeat_tick: {sc} | selfcheck_rc={rc_sc} | renew_rc={rc_renew} | heartbeat_rc={rc_hb} | {hb}")
    if first_failure is not None:
        print(f"*** HEARTBEAT ALERT: step {first_failure['step']} failed (rc={first_failure['rc']}) — re-arm before next dispatch ***")
    print(f"action_taken: {action}")
    print(f"report: {out}")
    # #381: selfcheck rc weighs in — a crashed selfcheck (registry drift at
    # import, failed rebuild) must fail the tick, not ride it silently.
    if breaker_rc is not None:
        return breaker_rc
    # #801 Face 1: the OS-scheduler face — the verdict decides injection.
    if parsed.wake_gate:
        if wake["needed"]:
            print("WAKE: " + "; ".join(wake["reasons"])
                  + " — inject the loop prompt (exit 3)")
            return 3
        print("QUIET: no LLM action needed — idle ≈ 0 tokens (report: "
              f"{out})")
        return 0
    return 0 if rc_hb == 0 and rc_renew == 0 and rc_sc == 0 else 1


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
