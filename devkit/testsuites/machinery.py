# -*- coding: utf-8 -*-
"""devkit/testsuites/machinery.py — the DST harness's deterministic
machinery: the controlled clock, the scripted stub, and the run/result
records. Split out of dst_harness (the 800-line discipline); dst_harness
re-exports these names so its public import face is unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

#: the controlled clock's default origin (fixed so replays are byte-stable)
DEFAULT_CLOCK_ORIGIN = "2026-12-25T00:00:00Z"


class HarnessError(RuntimeError):
    """The harness cannot continue a scenario (fail loud, never guess)."""


class HarnessClock:
    """The controlled clock: fixed origin + manual advance, no wall reads.
    Sleep/timeout/deadline scenarios thread `now` through the ops that
    accept it; the harness never reads the wall clock itself."""

    def __init__(self, origin: str = DEFAULT_CLOCK_ORIGIN,
                 tick_seconds: int = 60) -> None:
        self._now = datetime.strptime(origin, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
        self._tick = int(tick_seconds)

    def now(self) -> datetime:
        return self._now

    def now_z(self) -> str:
        return self._now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def advance(self, minutes: float = 0.0) -> str:
        """Advance the clock (at least one tick) and return the new time."""
        self._now += timedelta(minutes=minutes or (self._tick / 60.0))
        return self.now_z()


@dataclass
class OpTrace:
    """One executed op: name, verdict/receipt, detail (the audit trail)."""
    op: str
    ok: bool
    detail: dict = field(default_factory=dict)


@dataclass
class ScenarioResult:
    """The result-level verdict over one scenario run."""
    scenario_id: str
    expect: str
    verdict: str                 # green | red
    verdict_class: str           # intended-red | intended-green | unexpected
    violations: list             # the property violations (dicts)
    liveness: dict
    trace: list                  # the op audit trail (OpTrace dict form)
    seed: int
    workspace: str
    error: str | None = None

    def as_dict(self) -> dict:
        return {"scenario_id": self.scenario_id, "expect": self.expect,
                "verdict": self.verdict,
                "verdict_class": self.verdict_class,
                "violations": self.violations,
                "liveness": self.liveness, "trace": self.trace,
                "seed": self.seed, "workspace": self.workspace,
                "error": self.error}


class StubScript:
    """A scripted stub at an LLM seam: the behavior list comes from the
    scenario YAML (the derived regression form), the harness executes it
    and records every call (the stub is visible in the trace)."""

    def __init__(self, name: str, behaviors: list) -> None:
        self.name = name
        self._behaviors = list(behaviors)
        self.calls: list[dict] = []

    def call(self, **kw) -> dict:
        """Take the next scripted behavior; the LAST one repeats (a
        stub that runs out of script is a scenario bug — repeated
        behavior keeps long programs deterministic)."""
        if not self._behaviors:
            raise HarnessError(
                f"stub {self.name!r} has no scripted behavior")
        idx = min(len(self.calls), len(self._behaviors) - 1)
        behavior = self._behaviors[idx]
        self.calls.append({"step": len(self.calls), **kw})
        return behavior
