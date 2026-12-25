# -*- coding: utf-8 -*-
"""Shared test fixture factories (863-h Family L, issue #863).

Consolidates the three most-duplicated fixture-seeding shapes from the
2026-09-01 code-hygiene audit: hook_state writers, claim-register seeds
and bins/sample.exe seeds - importable plain functions so test modules
stop hand-rolling them per file.

Import note: test modules must use "from _factories import ...", NOT
"from conftest import ...": pytest.ini pythonpath lists the repo root
first, so the name conftest resolves to the ROOT conftest.py. tests/ is
on sys.path via pytest prepend import mode, so the bare module name
_factories is unambiguous.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOOK_STATE_FILE = ".hook_state.json"
# Far-future expiry of the armed-forever inline shapes.
FAR_FUTURE = "2099-12-31T23:59:59Z"
# The dominant synthetic PE sample payload (MZ header + zero tail).
DEFAULT_SAMPLE = b"MZ\x90\x00" + b"\x00" * 64


def stamp_current(ws: Path) -> Path:
    """Write the primary stamp carrier (CLAUDE.md) at the executing skill
    version (0.1.6 version gate: synthetic workspaces must carry a stamp
    matching the agent or the analysis entry refuses with rc 67)."""
    import sys
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import template_version
    carrier = ws / "CLAUDE.md"
    carrier.write_text(
        template_version.stamp_line(template_version.read_skill_version())
        + "\n", encoding="utf-8")
    return carrier


def _in_minutes(minutes: float) -> str:
    """Timestamp now+minutes, second precision, Z suffix."""
    return (datetime.now(tz=timezone.utc) + timedelta(minutes=minutes)
            ).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_hook_state(ws: Path, *, active_hooks: list[str],
                     paused_hooks: list[str] | None = (),
                     expires_at: str | None = FAR_FUTURE,
                     expires_minutes: float | None = None,
                     phase: str | None = None,
                     tier: str | None = None,
                     ts: str | None = None,
                     user_override: dict | None = None,
                     extra: dict | None = None) -> Path:
    """Write the workspace hook-state file.

    Field-presence semantics mirror the inline shapes this factory
    replaces: active_hooks is always emitted; paused_hooks defaults to
    the empty list and is omitted entirely when passed None (the 2-key
    backtrack shape); expires_at is emitted as given (None becomes JSON
    null, the dispatch_contract shape) unless expires_minutes computes a
    now-relative stamp; ts/tier/phase/user_override are emitted only
    when not None (full-schema sites pass all four).
    """
    state: dict = {"active_hooks": list(active_hooks)}
    if paused_hooks is not None:
        state["paused_hooks"] = list(paused_hooks)
    if expires_minutes is not None:
        state["expires_at"] = _in_minutes(expires_minutes)
    else:
        state["expires_at"] = expires_at
    if ts is not None:
        state["ts"] = ts
    if tier is not None:
        state["tier"] = tier
    if phase is not None:
        state["phase"] = phase
    if user_override is not None:
        state["user_override"] = user_override
    if extra:
        state.update(extra)
    path = ws / HOOK_STATE_FILE
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


# Canonical 6-field defaults of the ws_factory claim-register dialect.
_CLAIM_DEFAULTS = ((
    ("status", "OPEN"),
    ("boundary_type", "positive_observation"),
    ("evidence_tier_attempted", 0),
    ("promotion_attempts", 0),
    ("depends_on", "[]"),
))

def seed_execution_evidence(ws: Path, claim: str = "C-001") -> Path:
    """Seed ONE claim-attributed step record — the execution evidence the
    plan gates arm on.

    An approval anchor alone no longer arms ``check_worker_plan`` /
    ``check_claim_granularity`` (the live audit caught repeat approvals
    with ``dispatched_ids`` empty). The row matches what the step grain
    writes at a real settle: the hash-only v2 whitelist with ``claim_ref``.
    """
    import sys
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from rlvr import step_ledger
    step_ledger.record_step_grain(ws, {
        "schema": "step-record/2", "ts": "2026-01-01T00:00:00Z",
        "session_id": "sess-seed", "step_id": f"step-{claim}",
        "claim_ref": claim, "tool_calls": 0, "call_ids": [],
        "first_ts": "", "last_ts": "", "duration_ms": 1})
    return ws / "runs" / "experience.jsonl"


def write_claims_register(ws: Path, claims: list[dict],
                          *, defaults: bool = False) -> Path:
    """Write the workspace claim-register.yaml (text dialect).

    defaults=False emits only the keys present on each claim (bools
    lowercased, lists JSON-encoded) - the sparse inline dialect.
    defaults=True emits the five canonical fields with the historical
    ws_factory defaults (byte-identical to pre-consolidation output).
    Consumers parse YAML, so both dialects are parse-equivalent for the
    same input.
    """
    lines = ["claims:"]
    for c in claims:
        lines.append(f"- id: {c['id']}")
        if defaults:
            for key, dflt in _CLAIM_DEFAULTS:
                lines.append(f"  {key}: {c.get(key, dflt)}")
        else:
            for key, value in c.items():
                if key == "id":
                    continue
                if isinstance(value, str):
                    lines.append(f"  {key}: {value}")
                elif isinstance(value, bool):
                    lines.append(f"  {key}: {str(value).lower()}")
                elif isinstance(value, list):
                    lines.append(f"  {key}: {json.dumps(value)}")
                else:
                    lines.append(f"  {key}: {value}")
    path = ws / "claim-register.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def seed_bins(ws: Path, *, name: str = "sample.exe",
              payload: bytes = DEFAULT_SAMPLE) -> Path:
    """Create the bins/ directory with one synthetic sample.

    Replaces the two-line mkdir+write_bytes shape that 26 test files
    hand-rolled (issue #863 Family L, sample.exe fixture family).
    """
    bins = ws / "bins"
    bins.mkdir(parents=True, exist_ok=True)
    target = bins / name
    target.write_bytes(payload)
    return target


def seed_oracle_anchors(ws: Path, *, goal: str = "legacy goal",
                        criterion: str = "legacy criterion",
                        method: str = "manual",
                        lane: str | None = "malware") -> Path:
    """Write an anchor-complete task_spec.yaml (the three REQUIRED intake
    answers + the lane). For tests that pin semantics OTHER than the
    intake interview: the analysis-entry and resume gates refuse a
    workspace whose contract lacks these, so fixture workspaces that
    exercise the loop machinery carry a completed interview.

    The lane rides the completed-interview contract since the lane-less
    default retired (rc7 s0c): the intake asks when nothing is declared,
    so a fixture that means to REACH the post-intake machinery declares
    the malware lane here (the default) or passes ``lane=None`` to pin
    the ask itself."""
    path = ws / "task_spec.yaml"
    lane_line = f"lane: {lane}\n" if lane else ""
    if not path.exists():
        path.write_text(
            f"{lane_line}"
            f"goal_verbatim: {goal}\n"
            f"success_criterion: {criterion}\n"
            f"verification_method: {method}\n", encoding="utf-8")
    return path


def write_worker_status(ws: Path, name: str, status: str,
                        age_min: float | None = None) -> Path:
    """#915 item 8: the ONE runs/worker-status-<name>.md seeding shape.

    Two-line body (in-progress history + last line carrying `status`), the
    dominant fixture shape across scan_waiting/wait_signal/liveness tests.
    age_min backdates the mtime (stale-worker scenarios)."""
    p = ws / "runs" / f"worker-status-{name}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        f"[12:00] step: started task | status: in-progress\n"
        f"[12:30] wait: awaiting signal | status: {status}\n",
        encoding="utf-8")
    if age_min is not None:
        import os
        import time
        old = time.time() - age_min * 60
        os.utime(p, (old, old))
    return p


def seed_difficulty(ws: Path, tier: str = "easy") -> Path:
    """#16: seed evidence/difficulty.json with a fixed tier (#15 feed shape).

    Promotion fixtures pinning LEGACY single-verification behavior seed
    tier="easy" — post-#16 a feed-less workspace fails closed to hard
    (two DISTINCT verifier records required for PROVEN)."""
    doc = {"schema": "difficulty-calibration/1", "tier": tier, "score": 0.0,
           "dominant_factor": "evidence_gap", "factors": {}, "families": {},
           "coverage": {"die": False, "apkid": False},
           "notes": ["test seed"], "generated_at": "2026-09-05T00:00:00Z"}
    ev = ws / "evidence"
    ev.mkdir(parents=True, exist_ok=True)
    path = ev / "difficulty.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def seed_verifier_dispatch(ws: Path, claim_id: str = "C-001") -> Path:
    """#57 gate 5: seed the verifier-dispatch evidence for one claim.

    Writes the kunglao-redteam write contract — the DIFF at
    runs/verify-redteam-<claim>.md whose text names the claim — i.e. the
    on-disk proof that a verifier WAS dispatched. The PROVEN happy-path
    fixtures (blind_gate / contradiction / inference / fail-closed suites)
    call this before promoting, because the verifier-dispatch gate blocks a
    claim that reaches PROVEN-candidate with no dispatched verifier.
    """
    runs = ws / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    diff = runs / f"verify-redteam-{claim_id}.md"
    diff.write_text(
        f"# Red-team verification: {claim_id}\n\n"
        "## My independent derivation\n"
        "recomputed from the raw artifact; static anchors hold.\n\n"
        "RED-TEAM VERDICT: CONFIRMED\n",
        encoding="utf-8")
    return diff


def write_certified_fact(ws: Path, fid: str, claim: str, *,
                         status: str = "INFERRED",
                         source: str = "inference") -> Path:
    """A grammar-clean fact citing `claim` — the fact-certification
    gate's certified shape for non-terminal statuses (a terminal status
    additionally requires the claim register-PROVEN)."""
    import hashlib
    if status in ("PROVEN", "VERIFIED", "REFUTED"):
        confidence = "high"
        source = ("public-osint" if source == "inference" else source)
    else:
        confidence = "medium"
    today = datetime.now().date().isoformat()
    sha = hashlib.sha256(f"{fid}:{status}".encode()).hexdigest()
    p = ws / "facts" / f"{fid}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        f"---\nid: {fid}-fact\ntype: fact\ntitle: {fid}\n"
        f"created: {today}\nlast_reviewed: {today}\n"
        f"boundary_type: confirmed\npromotion_gate:\n"
        f"provenance:\n  - role: public_doc\n"
        f"    path: facts/{fid}.md\n    content_sha256: {sha}\n"
        f"    credibility: B2\nclaim: claim statement\n"
        f"reproduce: cmd\nexpected: out\nverified: pending\n"
        f"claim_id: {claim}\nsource: {source}\n"
        f"confidence: {confidence}\nstatus: {status}\n"
        f"---\n\nbody\n", encoding="utf-8")
    return p
