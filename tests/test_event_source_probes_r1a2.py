# -*- coding: utf-8 -*-
"""tests/test_event_source_probes_r1a2.py — the DST source probes.

Pins the two R1a2 result-level probe faces directly (also exercised by
the bundled scenarios): a faulty watcher escalates through the ReAct
takeover, and a subscription table missing a seven-step handler fails
the completeness validation.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from devkit.testsuites.machinery import HarnessError  # noqa: E402
from devkit.testsuites.source_probes import (  # noqa: E402
    DeclarationCompletenessProbe, WatcherFaultProbe)


class TestWatcherFaultProbe:
    def test_faulty_watcher_escalates_through_react(self, tmp_path: Path):
        out = WatcherFaultProbe(tmp_path).run()
        kinds = out["events"]
        assert "handler.failed" in kinds
        assert "handler.react" in kinds
        assert "handler.escalated" in kinds


class TestDeclarationCompletenessProbe:
    def test_missing_handler_is_refused_with_its_name(self,
                                                       tmp_path: Path):
        out = DeclarationCompletenessProbe(tmp_path).run("env_update")
        assert out["rejected"] == "env_update"
        assert out["complete_started"] is True

    def test_unknown_handler_name_refuses(self, tmp_path: Path):
        with pytest.raises(HarnessError, match="unknown seven-step"):
            DeclarationCompletenessProbe(tmp_path).run("not_a_handler")
