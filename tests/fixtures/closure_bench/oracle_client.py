# -*- coding: utf-8 -*-
"""closure-bench fixture oracle client — the captured implementation-under-test.

The fixture task's "captured artifact" includes an oracle harness: this
client implements the runner's ``compute(params) -> dict`` contract and
mechanically runs the workspace's runnable generator against the
workspace's checker over the declared challenge vectors. It is fixture
task material (like the checker itself), not a substituted orchestration
seam: the real oracle_runner stages, loads and executes it.

The client locates the workspace by ascending from the current working
directory (the cadence host runs with cwd == workspace), with an
absolute ``workspace`` param as the explicit override.

Contract highlights:
  - ``LIVENESS_CONTRACT = 2`` and ``liveness_marker: "alive"`` (the
    strict-era probe face);
  - the mechanical answer is ``all_valid`` (every generated key accepted)
    and its declared-anchor projection ``verdict`` (PASS/FAIL) used by
    the anchor-compiled cases;
  - a missing/broken generator is an honest FAIL, never a crash.
"""
from __future__ import annotations

import importlib.util
import itertools
import sys
from pathlib import Path

LIVENESS_CONTRACT = 2

_LOAD_COUNTER = itertools.count()


def _ws_root(params: dict) -> Path:
    explicit = str(params.get("workspace") or "").strip()
    if explicit:
        return Path(explicit)
    here = Path.cwd()
    for cand in (here, *here.parents[:4]):
        if (cand / "claim-register.yaml").is_file() or (
                (cand / "runs").is_dir() and (cand / "oracle").is_dir()):
            return cand
    return Path(__file__).resolve().parent.parent


def _load_module(path: Path):
    name = f"closure_bench_fixture_{next(_LOAD_COUNTER)}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load fixture module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def compute(params):
    params = params if isinstance(params, dict) else {}
    root = _ws_root(params)
    out = {"liveness_marker": "alive", "probe": "closure-bench"}
    generator = root / str(params.get("generator") or "evidence/generator.py")
    checker = root / str(params.get("checker") or "checker.py")
    challenges = params.get("challenges")
    if not isinstance(challenges, list) or not challenges:
        try:
            challenges = list(_load_module(checker).CHALLENGES)
        except Exception:  # noqa: BLE001 — honest fail, never a crash
            challenges = []
    out["generator_present"] = generator.is_file()
    out["checker_present"] = checker.is_file()
    if not (generator.is_file() and checker.is_file() and challenges):
        out["all_valid"] = False
        out["verdict"] = "FAIL"
        return out
    try:
        gen_module = _load_module(generator)
        chk_module = _load_module(checker)
        results = []
        for challenge in challenges:
            key = gen_module.generate(str(challenge))
            results.append(bool(chk_module.check(str(challenge), key)))
        out["valid_count"] = sum(results)
        out["of"] = len(results)
        out["all_valid"] = all(results)
    except Exception as exc:  # noqa: BLE001 — a broken generator is a FAIL
        out["all_valid"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
    out["verdict"] = "PASS" if out["all_valid"] else "FAIL"
    return out
