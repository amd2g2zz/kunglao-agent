# -*- coding: utf-8 -*-
"""tests/_realsample_e2e_1316.py — the phase 2 E2E harness.

Classes drive the four-step loop on the packed sample:

  SampleWorkspace      the staged fixture workspace (stage claims + ELF)
  SampleSolution       the docker dynamic-solve output + stage derivations
  SampleContainer      the isolation container dir the sample verifies in
  RealSampleLoop       decision -> dispatch envelope -> ChainEnvironment
  SampleProductionRunner  RunnerProtocol binding: CCDispatchRunner dispatch
                       transaction + the sample role artifacts
  TrajectoryBundle     deterministic replay bundle over the run ledgers

Helpers: ``selection_distribution`` (the operator draw distribution) and
``validate_chain_plan`` (the registered-operator chain contract).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from _realsample1316 import UnitSpec

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BUNDLE_SCHEMA = "trajectory-bundle/1316"


class SampleWorkspace:
    """The staged fixture workspace (task + claims + sample artifact)."""

    def __init__(self, root, spec: UnitSpec | None = None):
        self.root = Path(root)
        self.spec = spec or UnitSpec()

    def stage(self) -> "SampleWorkspace":
        raise NotImplementedError

    @property
    def ws(self) -> Path:
        return self.root


class SampleSolution:
    """The pinned dynamic-solve output + stage derivations."""

    def __init__(self, spec: UnitSpec, solved: dict):
        self.spec = spec
        self.solved = dict(solved)

    def stage_value(self, stage_id: str) -> str:
        raise NotImplementedError


class SampleContainer:
    """The isolation container dir for sample verify runs."""

    def __init__(self, root):
        self.root = Path(root)

    def stage(self) -> "SampleContainer":
        raise NotImplementedError

    def verify_stdout(self, serial: str) -> str:
        raise NotImplementedError


class SampleProductionRunner:
    """CCDispatchRunner dispatch transaction + real sample role artifacts."""

    carries_dispatch = True

    def __init__(self, ws, spec: UnitSpec, solution: SampleSolution, *,
                 dispatch_prompt: str, container=None, defect=None,
                 session: str = "rs-sess"):
        self.ws = Path(ws)
        self.spec = spec
        self.solution = solution
        self.dispatch_prompt = dispatch_prompt
        self.container = container
        self.defect = defect
        self.session = session
        self.calls: list[dict] = []

    def run(self, *, prompt=None, workspace=None, timeout_s=None, role="",
            claim="", family="", step_id="") -> dict:
        raise NotImplementedError


class RealSampleLoop:
    """The four-step loop over ChainEnvironment + policy."""

    def __init__(self, ws, spec: UnitSpec, solution: SampleSolution, *,
                 container: SampleContainer):
        self.ws = Path(ws)
        self.spec = spec
        self.solution = solution
        self.container = container
        self.chains: list[dict] = []

    def run_stage(self, stage_id: str, *, seed: int, decision_id: str,
                  claim: str | None = None, defect: str | None = None) -> dict:
        raise NotImplementedError


class TrajectoryBundle:
    """Deterministic trajectory bundle over one loop's ledgers."""

    def __init__(self, loop: RealSampleLoop):
        self.loop = loop

    def build(self) -> dict:
        raise NotImplementedError

    @staticmethod
    def to_json(document: dict) -> str:
        return json.dumps(document, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))


def selection_distribution(ws, *, seed: int = 0) -> dict:
    """The operator (method-family) draw distribution at this state."""
    raise NotImplementedError


def validate_chain_plan(doc: dict, spec: UnitSpec, *, claim: str) -> None:
    """The registered-operator chain contract; raises AssertionError."""
    raise NotImplementedError
