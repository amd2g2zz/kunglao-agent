# -*- coding: utf-8 -*-
"""tests/test_quiet_day_replay.py — Issue 1001: the quiet-period token
metric pinned against the live event-wakeup topology.

The experiment (experiments/scheduler/quiet_day_replay.py) drives the REAL
event-loop faces (scripts/event_loop.py: emit / consume / iter_pending)
offline over synthetic days at the retired fixed-cron cadence. Each
consumed event is one loop body step (one LLM turn); a poll is free.

  - a quiet day emits nothing -> zero wakes -> quiet_tokens = 0 (the
    harness-tax metric the event path exists for);
  - a material day wakes once per event and consumes every emitted row
    (no event loss);
  - every non-material shape is refused at the taxonomy emit gate, so it
    can never wake the loop.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments" / "scheduler" / "quiet_day_replay.py"
for _p in (ROOT / "experiments" / "scheduler", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import quiet_day_replay  # noqa: E402


@pytest.fixture(scope="module")
def replay() -> dict:
    return quiet_day_replay.run_replay()


def test_quiet_day_costs_zero_llm_turns(replay):
    quiet = replay["days"]["quiet"]
    metric = {row["metric"]: row
              for row in quiet_day_replay.metric_rows(replay)}

    assert quiet["wakes"] == 0
    assert metric["quiet_tokens"]["value"] == 0


def test_material_day_wakes_once_per_event_and_loses_none(replay):
    material = replay["days"]["material"]

    assert material["events"] == quiet_day_replay.MATERIAL_DAY_EVENTS
    assert material["wakes"] == quiet_day_replay.MATERIAL_DAY_EVENTS
    assert material["pending"] == 0


def test_non_material_shapes_are_refused_at_the_emit_gate(replay):
    noise = replay["days"]["noise"]

    assert noise["refused"] == noise["attempts"]
    assert noise["events"] == 0
    assert noise["wakes"] == 0


def test_the_replay_cli_exits_zero_and_prints_the_quiet_metric():
    proc = subprocess.run(
        [sys.executable, str(EXPERIMENT), "--json"],
        capture_output=True, text=True, timeout=120)

    assert proc.returncode == 0, proc.stderr
    rows = [json.loads(line) for line in proc.stdout.splitlines()
            if line.strip()]
    assert any(row["metric"] == "quiet_tokens" and row["value"] == 0
               for row in rows), proc.stdout
