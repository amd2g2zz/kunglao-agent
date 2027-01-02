# -*- coding: utf-8 -*-
"""tests/test_event_source_probes_r1a2.py — the DST source probes.

Pins the R1a2 result-level probe face directly (also exercised by the
bundled scenarios): a faulty watcher escalates through the ReAct
takeover. (The seven-step declaration-completeness probe retired with
the seven-step declaration module itself.)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from devkit.testsuites.source_probes import WatcherFaultProbe  # noqa: E402


class TestWatcherFaultProbe:
    def test_faulty_watcher_escalates_through_react(self, tmp_path: Path):
        out = WatcherFaultProbe(tmp_path).run()
        kinds = out["events"]
        assert "handler.failed" in kinds
        assert "handler.react" in kinds
        assert "handler.escalated" in kinds
