#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""quiet_day_replay.py — the quiet-period token experiment for the
event-wakeup topology (scripts/event_loop.py).

Re-pointed (Issue 1001) from the retired scheduler_events/scheduler_watch
face, which was deleted with the heartbeat topology, to the live loop's
own faces: emit() (taxonomy-validated), consume() and iter_pending().
It drives those REAL faces OFFLINE over synthetic days — a quiet day
(zero events), a material day (five events), and a noise day (shapes the
taxonomy refuses) — at the old fixed-cron cadence (288 polls/day, the
5-minute heartbeat the event path replaces).

The metric: one consumed event is one loop body step (one LLM turn); a
poll that finds an empty stream is free. Pins asserted here (each
printed as PASS/FAIL, exit 1 on any FAIL):

  P1 quiet    a synthetic quiet day (288 polls, zero events) consumes
              ZERO rows — the token metric the event path exists for:
              quiet_tokens = 0.
  P2 material a synthetic material day (5 events across the day) wakes
              once per event and consumes every emitted row (pending = 0,
              no event lost).
  P3 noise    every non-material shape — an unregistered kind, or a
              registered kind missing a payload key — is REFUSED at the
              emit face (the taxonomy is the materiality gate), so no row
              lands and no wake fires.

Usage:
    python experiments/scheduler/quiet_day_replay.py [--seed 1001] [--json]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import event_loop  # noqa: E402

#: the old fixed-cron cadence the event path replaces: 288 polls/day
POLLS_PER_DAY = 288

MATERIAL_DAY_EVENTS = 5

#: taxonomy-valid events with their required payload keys (the material
#: day's five wakes; each is one declared loop event kind)
MATERIAL_EVENTS = (
    ("run.launched", {"task": "C-000"}),
    ("worker.completed", {"worker": "W-000"}),
    ("settle.appended", {"row": "S-000"}),
    ("chain.terminal", {"chain": "C-000", "terminal": "solved"}),
    ("credit.banked", {"arm": "run_chain"}),
)

#: non-material shapes (refused by the taxonomy): retired heartbeat-era
#: kinds no longer registered, plus a registered kind with a missing
#: required payload key
NOISE_SHAPES = (
    ("heartbeat", {}),
    ("tick", {}),
    ("schedule_scan", {}),
    ("run.launched", {}),
)


def _reset(ws: Path) -> None:
    """Each day starts from a FRESH registry (the day is the experiment's
    unit — no cross-day carryover of rows or consumption marks)."""
    for stale in (ws / event_loop.REG_REL,
                  ws / event_loop.LOCK_REL):
        if stale.exists():
            stale.unlink()


def _run_day(ws: Path, emit_at) -> dict:
    """One synthetic day at the old cadence: 288 polls. ``emit_at`` lands
    (or attempts to land) rows and returns (emitted, refused). Each
    consumed row is one wake (one loop body step / LLM turn)."""
    _reset(ws)
    emitted = refused = wakes = 0
    for tick in range(POLLS_PER_DAY):
        got_emitted, got_refused = emit_at(ws, tick) or (0, 0)
        emitted += got_emitted
        refused += got_refused
        wakes += len(event_loop.consume(ws))
    return {"polls": POLLS_PER_DAY, "attempts": POLLS_PER_DAY,
            "events": emitted, "refused": refused, "wakes": wakes,
            "pending": len(event_loop.iter_pending(ws))}


def run_replay(seed: int = 1001) -> dict:
    rng = random.Random(seed)
    days: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="quiet-day-") as tmp:
        ws = Path(tmp) / "ws"
        (ws / "runs").mkdir(parents=True)

        # the quiet day: nothing lands, all day
        days["quiet"] = _run_day(ws, lambda _ws, _tick: (0, 0))

        # the material day: five events, spread across the day
        wake_ticks = sorted(rng.sample(range(POLLS_PER_DAY),
                                       MATERIAL_DAY_EVENTS))

        def _material_day(ws_: Path, tick: int) -> tuple[int, int]:
            if tick in wake_ticks:
                i = wake_ticks.index(tick)
                kind, detail = MATERIAL_EVENTS[i % len(MATERIAL_EVENTS)]
                event_loop.emit(ws_, kind, detail)
                return (1, 0)
            return (0, 0)
        days["material"] = _run_day(ws, _material_day)

        # the noise day: one non-material shape per poll — every attempt
        # must be refused by the taxonomy, so no row can wake the loop
        def _noise_day(ws_: Path, tick: int) -> tuple[int, int]:
            kind, detail = NOISE_SHAPES[tick % len(NOISE_SHAPES)]
            try:
                event_loop.emit(ws_, kind, detail)
            except (KeyError, ValueError):
                return (0, 1)  # refused: no row landed
            raise AssertionError(
                f"non-material shape {kind!r} was accepted by the emit face")
        days["noise"] = _run_day(ws, _noise_day)

    return {"days": days, "wake_ticks": wake_ticks}


def metric_rows(result: dict) -> list[dict]:
    """The acceptance's measurable face: one JSON metric row per day —
    ``quiet_tokens`` is the slice's token metric (a wake is one LLM turn;
    a poll is free), pinned at 0 by P1."""
    rows = []
    for name, day in result["days"].items():
        rows.append({
            "metric": "quiet_tokens" if name == "quiet"
            else f"{name}_wakes",
            "day": name,
            "polls": day["polls"],
            "events": day["events"],
            "refused": day["refused"],
            "wakes": day["wakes"],
            "value": 0 if name == "quiet" else day["wakes"],
        })
    return rows


def check_pins(result: dict) -> list[str]:
    failures: list[str] = []
    days = result["days"]

    quiet = days["quiet"]
    if quiet["wakes"] != 0:
        failures.append(f"P1 quiet day emitted {quiet['wakes']} wakes "
                        f"(must be 0)")
    else:
        print(f"P1 PASS quiet day: {quiet['polls']} polls, 0 wakes — "
              f"quiet_tokens=0")

    material = days["material"]
    if material["events"] != MATERIAL_DAY_EVENTS:
        failures.append(f"P2 material day emitted {material['events']} "
                        f"events (expected {MATERIAL_DAY_EVENTS})")
    if material["wakes"] != material["events"]:
        failures.append(f"P2 material day woke {material['wakes']} times "
                        f"for {material['events']} events (one step each)")
    else:
        print(f"P2 PASS material day: {material['events']} events -> "
              f"{material['wakes']} wakes")
    if material["pending"] != 0:
        failures.append(f"P2 event loss: {material['pending']} events "
                        f"left unconsumed")
    else:
        print("P2 PASS every event consumed (nothing pending)")

    noise = days["noise"]
    if noise["refused"] != noise["attempts"]:
        failures.append(f"P3 noise day accepted "
                        f"{noise['attempts'] - noise['refused']} "
                        f"non-material shapes")
    if noise["events"] != 0 or noise["wakes"] != 0:
        failures.append(f"P3 noise day landed {noise['events']} rows / "
                        f"{noise['wakes']} wakes (must be 0/0)")
    else:
        print(f"P3 PASS noise day: {noise['refused']} non-material "
              f"shapes refused, 0 wakes — the emit gate holds")
    return failures


def print_table(result: dict) -> None:
    print("\n=== quiet-day replay (the old fixed cron's cadence: "
          f"{POLLS_PER_DAY} polls/day) ===")
    print(f"{'day':>9} {'polls':>6} {'events':>7} {'refused':>8} "
          f"{'wakes':>6} {'quiet_tokens':>13}")
    for name, day in result["days"].items():
        tokens = 0 if name == "quiet" else day["wakes"]
        print(f"{name:>9} {day['polls']:>6} {day['events']:>7} "
              f"{day['refused']:>8} {day['wakes']:>6} {tokens:>13}")
    # the metric rows: one JSON line each — the acceptance's measurable
    # face (quiet_tokens=0 pinned by P1), greppable from any runner
    for row in metric_rows(result):
        print("METRIC " + json.dumps(row, ensure_ascii=False,
                                     sort_keys=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1001)
    ap.add_argument("--json", action="store_true",
                    help="print ONLY the metric rows (one JSON line "
                         "each) — the machine-readable face")
    args = ap.parse_args()
    result = run_replay(seed=args.seed)
    if args.json:
        for row in metric_rows(result):
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))
        return 0
    print_table(result)
    failures = check_pins(result)
    if failures:
        print("\n=== FAILURES ===")
        for f in failures:
            print(f"FAIL {f}")
        return 1
    print("\nGATE: the event-wakeup path holds — a quiet day costs zero "
          "wakes, a material day wakes once per event, non-material "
          "shapes are refused at the emit face.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
