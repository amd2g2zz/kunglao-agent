#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/skill_store.py — the workspace skill store: staging, admission,
promotion and demotion for learned skills.

Homes — one representation of a learned skill:

    <ws>/.claude/skill-staging/<name>/   candidate; the skill loader does
                                         not read this tree
    <ws>/.claude/skills/<name>/          active and invocable

A candidate carries a SKILL.md whose YAML frontmatter declares the
executable cue::

    cue:
      check: <shell command>
      timeout: <seconds>

Promotion is admission by evidence, never by rank or capacity: the cue
must pass in the promoting workspace AND at least two independent
verified outcomes must exist, deduplicated by workspace. An outcome is a
recorded (claim, workspace) reference; it counts only when that
workspace's settled round_credit ledger holds the claim with positive
credited content, read through rollout_chain's settled-credit accessor —
settlement is never recomputed here. Staging may grow without bound;
there is no top-k, no line budget and no eviction.

Demotion is evidence-triggered. A failed or refuted settled outcome
demotes the skill back to staging and appends one tombstone row to
runs/skill-tombstones.jsonl. A tombstone persistence fault is one
canonical WARN; it is never silent.

Writes are atomic: files land through a same-directory temp file plus
os.replace, promotion/demotion are single directory renames, and the
outcome and tombstone logs append one JSON line per row.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

from harness_common import utc_now_z as _utc_now
from kunglao_log import warn

#: the two homes, relative to the workspace root
STAGING_REL = ".claude/skill-staging"
ACTIVE_REL = ".claude/skills"

#: the one file that makes a directory a skill
SKILL_FILE = "SKILL.md"

#: the per-skill outcome evidence log (travels with the skill directory)
OUTCOMES_FILE = "outcomes.jsonl"

#: the store-level tombstone log
TOMBSTONES_REL = "runs/skill-tombstones.jsonl"

SCHEMA_OUTCOME = "skill-outcome/1"
SCHEMA_TOMBSTONE = "skill-tombstone/1"

OUTCOME_VERIFIED = "verified"
OUTCOME_FAILED = "failed"
OUTCOME_REFUTED = "refuted"
OUTCOME_VERDICTS = frozenset(
    {OUTCOME_VERIFIED, OUTCOME_FAILED, OUTCOME_REFUTED})
#: demotion evidence must be a failed or refuted use
RETIREMENT_VERDICTS = frozenset({OUTCOME_FAILED, OUTCOME_REFUTED})

#: the claim-register status words whose settled outcome retires the
#: skills a chain used, each mapped to the store verdict the tombstone
#: records. Mirrors rollout_chain's failed-terminal set — the map is
#: pinned against it by test (drift over-retires on a non-failed
#: terminal or misses a failed one).
_RETIREMENT_STATUS_MAP = {
    "NEGATIVE": OUTCOME_FAILED,
    "REFUTED": OUTCOME_REFUTED,
    "DEAD": OUTCOME_FAILED,
}

#: the admission floor: distinct workspaces with a verified outcome
MIN_INDEPENDENT_WORKSPACES = 2

#: cue execution bounds (seconds)
DEFAULT_CUE_TIMEOUT_S = 30.0
MAX_CUE_TIMEOUT_S = 300.0

#: a skill name is a plain path-safe token; anything else is refused
#: loudly before any path is built
_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]*\Z")


# --------------------------------------------------------------- root faces
def staging_root(ws) -> Path:
    """The candidate root of one workspace; the loader never reads it."""
    return Path(ws) / STAGING_REL


def active_root(ws) -> Path:
    """The active skill root of one workspace (the native loader face)."""
    return Path(ws) / ACTIVE_REL


def _require_ws(ws) -> Path:
    path = Path(ws)
    if not path.is_dir():
        raise ValueError(f"skill store: workspace is not a directory: {path}")
    return path


def _valid_name(name) -> str:
    text = str(name or "").strip()
    if not _NAME_RE.match(text) or ".." in text:
        raise ValueError(f"skill store: invalid skill name: {name!r}")
    return text


def _home(ws: Path, name: str) -> tuple[str, Path] | None:
    """The one existing home of a skill, or None. Both homes at once is
    a corrupt store state and is refused loudly."""
    staged = staging_root(ws) / name
    active = active_root(ws) / name
    staged_ok = (staged / SKILL_FILE).is_file()
    active_ok = (active / SKILL_FILE).is_file()
    if staged_ok and active_ok:
        raise RuntimeError(
            f"skill store: {name!r} exists in both homes "
            f"({STAGING_REL} and {ACTIVE_REL})")
    if staged_ok:
        return "candidate", staged
    if active_ok:
        return "active", active
    return None


def _list_skills(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir()
                  if p.is_dir() and (p / SKILL_FILE).is_file())


def list_candidates(ws) -> list[str]:
    """Candidate names in one workspace (sorted; active list excluded)."""
    return _list_skills(staging_root(Path(ws)))


def list_active(ws) -> list[str]:
    """Active skill names in one workspace (sorted)."""
    return _list_skills(active_root(Path(ws)))


# ------------------------------------------------------------ atomic writes
def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError as exc:
            warn("rlvr.skill_store.atomic_write_cleanup", f"{tmp}: {exc}")
        raise


def _append_jsonl(path: Path, row: dict) -> None:
    """One row, one line, one O_APPEND write (torn lines are refused by
    the tolerant reader below with a WARN, never silently dropped)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def _read_jsonl(path: Path, scope: str) -> list[dict]:
    if not path.is_file():
        return []
    rows: list[dict] = []
    text = path.read_text(encoding="utf-8")
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            warn(f"rlvr.skill_store.{scope}",
                 f"{path}:{lineno}: unreadable row: {exc}")
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            warn(f"rlvr.skill_store.{scope}",
                 f"{path}:{lineno}: non-object row skipped")
    return rows


# -------------------------------------------------------------- the cue face
def parse_frontmatter(text: str) -> dict | None:
    """The SKILL.md YAML frontmatter mapping, or None when the file does
    not open with a closed ---/--- fence or the block is unreadable."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            block = "\n".join(lines[1:i])
            try:
                doc = yaml.safe_load(block) if block.strip() else {}
            except yaml.YAMLError:
                return None
            return doc if isinstance(doc, dict) else None
    return None


def _cue_of(skill_md: str) -> tuple[dict | None, str]:
    doc = parse_frontmatter(skill_md)
    if doc is None:
        return None, "no-frontmatter"
    cue = doc.get("cue")
    if not isinstance(cue, dict):
        return None, "cue-missing"
    check = cue.get("check")
    if not isinstance(check, str) or not check.strip():
        return None, "cue-check-invalid"
    timeout = cue.get("timeout", DEFAULT_CUE_TIMEOUT_S)
    if (isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not timeout > 0):
        return None, "cue-timeout-invalid"
    return {"check": check.strip(),
            "timeout_s": min(float(timeout), MAX_CUE_TIMEOUT_S)}, ""


def evaluate_cue(ws, name) -> dict:
    """Run the skill's executable cue with the workspace as cwd, bounded
    by the declared timeout. Non-zero exit, timeout, a fault and an
    unparseable or missing cue are all failures (an unevaluable cue is
    not a pass). The result names the check, the workspace and the exit
    status so a denial can cite them."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    result: dict = {"ok": False, "reason": "no-skill", "skill": skill,
                    "workspace": str(ws_path), "check": None,
                    "timeout_s": None, "returncode": None, "output": ""}
    home = _home(ws_path, skill)
    if home is None:
        return result
    try:
        text = (home[1] / SKILL_FILE).read_text(encoding="utf-8")
    except OSError as exc:
        return {**result, "reason": f"unreadable-skill:{exc}"}
    cue, why = _cue_of(text)
    if cue is None:
        return {**result, "reason": why}
    result.update(check=cue["check"], timeout_s=cue["timeout_s"])
    try:
        proc = subprocess.run(
            cue["check"], shell=True, cwd=str(ws_path),
            capture_output=True, text=True, timeout=cue["timeout_s"])
    except subprocess.TimeoutExpired:
        return {**result, "reason": "cue-timeout"}
    except OSError as exc:
        return {**result, "reason": f"cue-exec-fault:{exc}"}
    output = ((proc.stderr or "") + (proc.stdout or "")).strip()
    result.update(returncode=proc.returncode, output=output[-300:])
    if proc.returncode != 0:
        return {**result, "reason": f"cue-failed:{proc.returncode}"}
    return {**result, "ok": True, "reason": "pass"}


# ----------------------------------------------------------- candidate writes
def create_candidate(ws, name, skill_md: str) -> dict:
    """Create <ws>/.claude/skill-staging/<name>/SKILL.md atomically.
    Invalid names and name clashes are refused loudly."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    if not isinstance(skill_md, str) or not skill_md.strip():
        raise ValueError("skill store: SKILL.md content is empty")
    skill_dir = staging_root(ws_path) / skill
    if (skill_dir.exists()) or ((active_root(ws_path) / skill).exists()):
        raise FileExistsError(
            f"skill store: skill name already in use: {skill}")
    skill_dir.mkdir(parents=True, exist_ok=False)
    body = skill_md if skill_md.endswith("\n") else skill_md + "\n"
    _atomic_write_text(skill_dir / SKILL_FILE, body)
    return {"created": True, "skill": skill, "path": str(skill_dir)}


# ------------------------------------------------------------- the outcomes
def record_outcome(ws, name, *, claim, outcome_ws=None,
                   verdict: str = OUTCOME_VERIFIED) -> dict:
    """Append one outcome reference to the skill's evidence log. The row
    names the workspace where the use happened and the settled-ledger
    claim it points at; nothing is admitted here."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    claim_text = str(claim or "").strip()
    if not claim_text:
        raise ValueError("skill store: outcome claim reference is empty")
    verdict_text = str(verdict or "").strip()
    if verdict_text not in OUTCOME_VERDICTS:
        raise ValueError(
            f"skill store: unknown outcome verdict: {verdict!r}")
    home = _home(ws_path, skill)
    if home is None:
        warn("rlvr.skill_store.record_outcome", f"{skill}: no such skill")
        return {"recorded": False, "reason": "no-skill", "skill": skill}
    outcome = Path(outcome_ws) if outcome_ws is not None else ws_path
    row = {"schema": SCHEMA_OUTCOME, "skill": skill, "claim": claim_text,
           "workspace": str(outcome.resolve()), "verdict": verdict_text,
           "ts": _utc_now()}
    try:
        _append_jsonl(home[1] / OUTCOMES_FILE, row)
    except OSError as exc:
        warn("rlvr.skill_store.record_outcome", f"{skill}: {exc}")
        return {"recorded": False, "reason": f"persist-failed:{exc}",
                "skill": skill}
    return {"recorded": True, "row": row}


def list_outcomes(ws, name) -> list[dict]:
    """The recorded outcome rows of one skill (oldest first)."""
    home = _home(Path(ws), _valid_name(name))
    if home is None:
        return []
    return _read_jsonl(home[1] / OUTCOMES_FILE, "outcome")


def _settled(workspace: str, claim: str) -> dict | None:
    """The settled round_credit references for one claim, through the
    existing chain accessor; None = not settled yet."""
    from rlvr import rollout_chain  # lazy sibling import (cycle-free leaf)
    return rollout_chain._settled_credit(Path(workspace), claim)


def verified_outcomes(ws, name) -> list[dict]:
    """Recorded outcomes that count as admission evidence: the verdict is
    verified AND the referenced claim reads as settled with positive
    credited content through the settled-credit accessor. Each returned
    row is the evidence row joined with the settled references."""
    skill = _valid_name(name)
    out: list[dict] = []
    for row in list_outcomes(ws, skill):
        if str(row.get("verdict") or "") != OUTCOME_VERIFIED:
            continue
        claim = str(row.get("claim") or "").strip()
        workspace = str(row.get("workspace") or "").strip()
        if not claim or not workspace:
            continue
        settled = _settled(workspace, claim)
        if settled is None:
            continue
        if float(settled.get("credit_units") or 0.0) <= 0.0:
            continue
        out.append({**row, **settled})
    return out


# -------------------------------------------------------- promotion admission
def promote(ws, name) -> dict:
    """Admit a candidate: cue passes in this workspace and at least two
    independent verified outcomes (distinct workspaces). No rank, no
    top-k, no capacity."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    staged = staging_root(ws_path) / skill
    active = active_root(ws_path) / skill
    if not (staged / SKILL_FILE).is_file():
        return {"promoted": False, "reason": "no-candidate", "skill": skill}
    if active.exists():
        return {"promoted": False, "reason": "active-exists", "skill": skill}
    cue = evaluate_cue(ws_path, skill)
    if not cue["ok"]:
        return {"promoted": False, "reason": f"cue-refused:{cue['reason']}",
                "skill": skill, "cue": cue}
    outcomes = verified_outcomes(ws_path, skill)
    workspaces = sorted({str(Path(row["workspace"])) for row in outcomes})
    if len(workspaces) < MIN_INDEPENDENT_WORKSPACES:
        return {"promoted": False, "reason": "insufficient-evidence",
                "skill": skill, "outcomes": len(outcomes),
                "workspaces": workspaces}
    try:
        active.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, active)
    except OSError as exc:
        warn("rlvr.skill_store.promote", f"{skill}: {exc}")
        return {"promoted": False, "reason": f"move-failed:{exc}",
                "skill": skill}
    return {"promoted": True, "reason": "promoted", "skill": skill,
            "outcomes": len(outcomes), "workspaces": workspaces,
            "path": str(active)}


# --------------------------------------------------------------- demotion
def demote(ws, name, *, claim, outcome_ws=None,
           verdict: str, reason: str = "") -> dict:
    """Demote an active skill on a failed or refuted settled outcome:
    move it back to staging, then append one tombstone row naming the
    evidence. A tombstone persistence fault is one WARN, never silent,
    and never undoes the demotion."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    verdict_text = str(verdict or "").strip()
    if verdict_text not in RETIREMENT_VERDICTS:
        raise ValueError(
            "skill store: demotion evidence must be failed or refuted, "
            f"got {verdict!r}")
    claim_text = str(claim or "").strip()
    if not claim_text:
        raise ValueError("skill store: outcome claim reference is empty")
    active = active_root(ws_path) / skill
    staged = staging_root(ws_path) / skill
    if not (active / SKILL_FILE).is_file():
        return {"demoted": False, "reason": "not-active", "skill": skill}
    if staged.exists():
        return {"demoted": False, "reason": "staging-exists", "skill": skill}
    outcome = Path(outcome_ws) if outcome_ws is not None else ws_path
    workspace = str(outcome.resolve())
    settled = _settled(workspace, claim_text)
    if settled is None:
        return {"demoted": False, "reason": "unsettled-outcome",
                "skill": skill}
    try:
        staged.parent.mkdir(parents=True, exist_ok=True)
        os.replace(active, staged)
    except OSError as exc:
        warn("rlvr.skill_store.demote", f"{skill}: {exc}")
        return {"demoted": False, "reason": f"move-failed:{exc}",
                "skill": skill}
    tombstone = {"schema": SCHEMA_TOMBSTONE, "skill": skill,
                 "claim": claim_text, "workspace": workspace,
                 "verdict": verdict_text, "reason": str(reason or ""),
                 "credit_ref": settled.get("credit_ref"),
                 "credit_units": settled.get("credit_units"),
                 "ts": _utc_now()}
    try:
        _append_jsonl(Path(ws_path) / TOMBSTONES_REL, tombstone)
        persisted = True
    except OSError as exc:
        warn("rlvr.skill_store.demote_tombstone", f"{skill}: {exc}")
        persisted = False
    return {"demoted": True, "tombstone": persisted, "skill": skill,
            "reason": "", "path": str(staged)}


def tombstones(ws) -> list[dict]:
    """The tombstone rows of one workspace (oldest first)."""
    return _read_jsonl(Path(ws) / TOMBSTONES_REL, "tombstone")


# ------------------------------------------- the settle-wire retirement face
def demote_failed_uses(ws, claim, status) -> list[dict]:
    """On one claim's FAILED-word settlement, demote every active skill
    whose use evidence names that claim in this workspace (#1138 D5:
    retirement is evidence-triggered, never rank). The settle pass's
    disposition wire calls this per settled claim with the claim's
    register status word; a passed or non-failed word is a no-op.
    Fail-open: a scan or demotion fault is one canonical warn and the
    remaining skills still process — the face never raises into the
    settle pass."""
    ws_path = Path(ws)
    claim_text = str(claim or "").strip()
    verdict = _RETIREMENT_STATUS_MAP.get(
        str(status or "").strip().upper())
    if verdict is None or not claim_text:
        return []
    out: list[dict] = []
    try:
        here = str(ws_path.resolve())
        for skill in list_active(ws_path):
            try:
                used = any(
                    str(row.get("claim") or "").strip() == claim_text
                    and str(row.get("workspace") or "").strip() == here
                    for row in list_outcomes(ws_path, skill))
                if not used:
                    continue
                res = demote(ws_path, skill, claim=claim_text,
                             outcome_ws=ws_path, verdict=verdict,
                             reason=f"settled {status} on claim {claim_text}")
                out.append(res)
                if not res.get("demoted"):
                    warn("rlvr.skill_store.demote_failed_uses",
                         f"{skill}: {res.get('reason')}")
            except Exception as exc:  # noqa: BLE001 — one bad skill never
                warn("rlvr.skill_store.demote_failed_uses",  # stops the sweep
                     f"{skill}: {type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 — never the settle pass
        warn("rlvr.skill_store.demote_failed_uses",
             f"{type(exc).__name__}: {exc}")
    return out
