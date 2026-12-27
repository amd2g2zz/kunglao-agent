# -*- coding: utf-8 -*-
"""devkit/testsuites/scenario.py — the DST scenario model + YAML loader.

A scenario is a DECLARATION, never code: the workspace fixture, the
hook faces it deploys (real implementations, LLM faces stubbed), the
op program (each op = one production-face call or one scripted stub
step), the fault injections at declared seams, and the expected
result-level properties. The harness (dst_harness.py) interprets the
program mechanically; the qa subagent derives scenarios from regression
forms — never hand-frozen lists (owner 12-25 ruling).

YAML schema ``dst-scenario/1``::

    schema: dst-scenario/1
    id: fi-01-self-settlement          # unique, stable
    kind: fault                        # fault | green
    origin: tr-air/cc-cleanner ...     # the regression form it derives from
    hooks: [dispatch_gate, worker_budget, completion_gate, rt_read_barrier,
            round_closure]             # real faces deployed + invoked
    properties:                        # result-level assertions (ids)
      - settlement-identity
    faults: {}                         # seam -> fault parameter
    ops:                               # the program, in order
      - {op: seed_claims, claims: [...]}
      - {op: sample, as: claim}
      ...

Fail loud at load: an unknown op, property, hook, or kind is a schema
error (a scenario that cannot be interpreted must refuse, never run
half a program and guess).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

SCENARIO_SCHEMA = "dst-scenario/1"

#: the real hook faces a scenario may deploy + invoke (LLM faces are
#: stubbed; these five are the production enforcement chain)
HOOK_FACES = ("dispatch_gate", "worker_budget", "completion_gate",
              "rt_read_barrier", "round_closure")

#: the op vocabulary — each op maps to a production face or a stub
#: seam in dst_harness.OpRunner (a new op extends both places)
OP_NAMES = (
    "seed_claims",        # write claim rows into the register
    "sample",             # DTS-style claim sampling (stub or ranker)
    "dispatch",           # the real dispatch seam (gate + transaction)
    "worker_run",         # scripted worker stub (artifacts + status)
    "closure",            # real SubagentStop hook face
    "redteam",            # scripted red-team stub (audit report)
    "park_settlement",    # real blind-input parking face
    "settler_rule",       # scripted settler ruling (verdict doc)
    "settle",             # real settle_parked blind face
    "settle_round",       # real round-credit settlement entrance
    "chain_open",         # real rollout_chain.open
    "chain_compile",      # real typed chain compiler + typed chain open
    "chain_close",        # real rollout_chain.close
    "posterior_update",   # real posterior-store bank face
    "transition",         # real claims_store terminal transition
    "resample",           # sample again (the replay-detection seam)
    "advance_clock",      # controlled clock tick
    "env_overrides_probe",  # env injection -> observability face (#1274)
    "watcher_fault_probe",  # faulty watcher -> ReAct escalation
    "declaration_completeness_probe",  # missing seven-step handler -> red
    "loop_dispatch",      # the loop's own DTS draw + dispatch transaction
)

#: the result-level property ids (invariant ids + harness-level faces)
PROPERTY_IDS = (
    "settlement-identity",
    "settlement-idempotent",
    "failed-credit-sign",
    "decision-receipt-typed",
    "promotion-traceable",
    "posterior-monotone",
    "settler-session-registration",
    "seven-steps-complete",
    "settler-identity-100",
    "dispatch-covers-dispatchable",
    "sample-diversity-under-updated-belief",
    "liveness-settled",
    "liveness-promotion",
    "liveness-posterior-bump",
)

_KINDS = ("fault", "green")


class ScenarioError(ValueError):
    """A scenario document that cannot be interpreted — fail loud."""


@dataclass(frozen=True)
class ScenarioDoc:
    """One validated scenario declaration."""
    scenario_id: str
    kind: str
    origin: str
    hooks: tuple[str, ...]
    properties: tuple[str, ...]
    faults: dict
    ops: tuple[dict, ...]
    expect: str
    path: Path
    seed: int = field(default=0)


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ScenarioError(msg)


def load_scenario(path: Path) -> ScenarioDoc:
    """Load + validate one scenario YAML. Every violation is loud."""
    path = Path(path)
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ScenarioError(f"{path}: unreadable: {exc}") from exc
    _require(isinstance(doc, dict), f"{path}: not a mapping")
    _require(doc.get("schema") == SCENARIO_SCHEMA,
             f"{path}: schema must be {SCENARIO_SCHEMA!r}, "
             f"got {doc.get('schema')!r}")
    sid = str(doc.get("id") or "")
    _require(bool(sid), f"{path}: missing id")
    kind = str(doc.get("kind") or "")
    _require(kind in _KINDS, f"{path}: kind must be one of {_KINDS}")
    hooks = tuple(doc.get("hooks") or ())
    _require(all(h in HOOK_FACES for h in hooks),
             f"{path}: unknown hook face in {hooks!r} "
             f"(real faces: {HOOK_FACES})")
    props = tuple(doc.get("properties") or ())
    _require(all(p in PROPERTY_IDS for p in props),
             f"{path}: unknown property id in {props!r} "
             f"(known: {PROPERTY_IDS})")
    ops = tuple(doc.get("ops") or ())
    _require(bool(ops), f"{path}: empty op program")
    for op in ops:
        _require(isinstance(op, dict) and op.get("op") in OP_NAMES,
                 f"{path}: unknown op {op!r} (known: {OP_NAMES})")
    expect = str(doc.get("expect") or "")
    _require(expect in ("red", "green"),
             f"{path}: expect must be red|green")
    return ScenarioDoc(
        scenario_id=sid, kind=kind, origin=str(doc.get("origin") or ""),
        hooks=hooks, properties=props,
        faults=dict(doc.get("faults") or {}), ops=ops, expect=expect,
        path=path, seed=int(doc.get("seed") or 0))


def scenario_dir() -> Path:
    """The bundled scenario library (devkit/testsuites/scenarios/)."""
    return Path(__file__).resolve().parent / "scenarios"


def list_scenarios(directory: Path | None = None) -> list[ScenarioDoc]:
    """Every scenario in the library, sorted by id (stable listing)."""
    directory = Path(directory) if directory else scenario_dir()
    out = [load_scenario(p) for p in sorted(directory.glob("*.yaml"))]
    return sorted(out, key=lambda s: s.scenario_id)
