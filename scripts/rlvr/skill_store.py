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
must pass in the promoting workspace AND at least two independent settled
chains in that workspace must support the candidate, deduplicated by
claim. Learning reads never cross workspaces: an outcome row recorded in
another workspace is not admission evidence here. An outcome counts only
when this workspace's settled round_credit ledger holds the claim with
positive credited content, read through rollout_chain's settled-credit
accessor — settlement is never recomputed here. A candidate declaring a
privileged surface (gate, tool, credential, harness) is held until its
frontmatter carries an owner approval reference. Staging may grow
without bound; there is no top-k, no line budget and no eviction.

Demotion is evidence-triggered. A failed or refuted settled outcome
demotes the skill back to staging and appends one tombstone row to
runs/skill-tombstones.jsonl. The demotion also appends a barrier row to
the skill's outcome log: prior outcomes stop counting, so re-admission
needs fresh settled chains. A tombstone or barrier persistence fault is
one canonical WARN; it is never silent.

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
SCHEMA_DEMOTION = "skill-demotion/1"

OUTCOME_PENDING = "pending"
OUTCOME_VERIFIED = "verified"
OUTCOME_FAILED = "failed"
OUTCOME_REFUTED = "refuted"
OUTCOME_VERDICTS = frozenset(
    {OUTCOME_PENDING, OUTCOME_VERIFIED, OUTCOME_FAILED, OUTCOME_REFUTED})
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

#: the successful terminal status words whose settled positive-credit
#: outcome attributes a pending use as verified (settlement-time
#: attribution — a use row is never stamped verified at use time).
_SUCCESS_CLAIM_STATUSES = frozenset({"PROVEN", "VERIFIED"})

#: the admission floor: independent settled chains (distinct claims) in
#: the promoting workspace
MIN_INDEPENDENT_OUTCOMES = 2

#: candidate surfaces held for owner approval; the declaration rides the
#: SKILL.md frontmatter (`sensitive: true` or a category list) and the
#: name/description/scope/tags are scanned for the same category words
_SENSITIVE_TERMS = {
    "credential": ("credential", "credentials", "secret", "password",
                   "apikey", "api-key"),
    "gate": ("gate", "gates", "hook", "hooks", "settings"),
    "harness": ("harness", "allowedtools"),
    "tool": ("tool", "tools", "toolchain", "install"),
}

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


def validate_skill_md(name, skill_md) -> dict:
    """Validate a candidate's SKILL.md before staging: parseable
    frontmatter, the requested name, a non-empty description and a valid
    executable cue. Returns ``{"ok", "reason", "frontmatter", "cue"}``;
    the reason words name the first failed check."""
    try:
        skill = _valid_name(name)
    except ValueError as exc:
        return {"ok": False, "reason": str(exc), "frontmatter": None,
                "cue": None}
    if not isinstance(skill_md, str) or not skill_md.strip():
        return {"ok": False, "reason": "skill-md-empty",
                "frontmatter": None, "cue": None}
    doc = parse_frontmatter(skill_md)
    if doc is None:
        return {"ok": False, "reason": "no-frontmatter",
                "frontmatter": None, "cue": None}
    declared = doc.get("name")
    if not isinstance(declared, str) or declared.strip() != skill:
        return {"ok": False, "reason": "name-mismatch", "frontmatter": doc,
                "cue": None}
    description = doc.get("description")
    if not isinstance(description, str) or not description.strip():
        return {"ok": False, "reason": "description-missing",
                "frontmatter": doc, "cue": None}
    cue, why = _cue_of(skill_md)
    if cue is None:
        return {"ok": False, "reason": why, "frontmatter": doc,
                "cue": None}
    return {"ok": True, "reason": "", "frontmatter": doc, "cue": cue}


# ------------------------------------------------------------- the outcomes
def record_outcome(ws, name, *, claim, outcome_ws=None,
                   verdict: str = OUTCOME_PENDING,
                   dispatch_id: str | None = None,
                   session_id: str | None = None,
                   attributed: bool = False,
                   credit_units=None) -> dict:
    """Append one outcome reference to the skill's evidence log (the
    workspace, the settled-ledger claim; nothing is admitted here). A
    use row defaults to ``pending`` — the outcome is earned at settlement
    time or stated explicitly; ``attributed`` marks an attribution row."""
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
    if str(dispatch_id or "").strip():
        row["dispatch_id"] = str(dispatch_id).strip()
    if str(session_id or "").strip():
        row["session_id"] = str(session_id).strip()
    if attributed:
        row["attributed"] = True
    if isinstance(credit_units, (int, float)) \
            and not isinstance(credit_units, bool):
        row["credit_units"] = float(credit_units)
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


def _evidence_rows(ws_path: Path, skill: str) -> list[dict]:
    """Outcome rows after the last demotion barrier: demotion resets the
    evidence window, so only fresh settled chains re-admit."""
    rows = list_outcomes(ws_path, skill)
    cut = 0
    for index, row in enumerate(rows):
        if row.get("schema") == SCHEMA_DEMOTION:
            cut = index + 1
    return rows[cut:]


def verified_outcomes(ws, name) -> list[dict]:
    """Recorded outcomes that count as admission evidence: the verdict is
    verified, the use happened in THIS workspace, the referenced claim
    reads as settled with positive credited content through the
    settled-credit accessor, and the claim has not already been counted.
    Each returned row is the evidence row joined with the settled
    references; learning reads stay inside the task's workspace."""
    skill = _valid_name(name)
    ws_path = Path(ws)
    here = str(ws_path.resolve())
    seen: set[str] = set()
    out: list[dict] = []
    for row in _evidence_rows(ws_path, skill):
        if str(row.get("verdict") or "") != OUTCOME_VERIFIED:
            continue
        claim = str(row.get("claim") or "").strip()
        workspace = str(row.get("workspace") or "").strip()
        if not claim or workspace != here or claim in seen:
            continue
        settled = _settled(workspace, claim)
        if settled is None:
            continue
        if float(settled.get("credit_units") or 0.0) <= 0.0:
            continue
        seen.add(claim)
        out.append({**row, **settled})
    return out


# -------------------------------------------------------- promotion admission
def candidate_sensitivity(ws, name) -> dict:
    """The candidate's declared privileged surface: frontmatter
    ``sensitive`` plus the category words in its name, description,
    scope and tags. ``owner_approval`` is the release reference that
    lifts the hold."""
    skill = _valid_name(name)
    skill_md = staging_root(Path(ws)) / skill / SKILL_FILE
    try:
        doc = parse_frontmatter(skill_md.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        warn("rlvr.skill_store.candidate_sensitivity", f"{skill}: {exc}")
        doc = {}
    declared = doc.get("sensitive")
    categories: set[str] = set()
    if isinstance(declared, bool):
        if declared:
            categories.add("declared")
    elif isinstance(declared, str):
        if declared.strip():
            categories.add(declared.strip().lower())
    elif isinstance(declared, list):
        categories |= {str(item).strip().lower()
                       for item in declared if str(item).strip()}
    tags = doc.get("tags")
    if isinstance(tags, (list, tuple)):
        tags_text = " ".join(str(item) for item in tags)
    else:
        tags_text = str(tags or "")
    probe = " ".join([skill, str(doc.get("description") or ""),
                      str(doc.get("scope") or ""), tags_text])
    for category, terms in _SENSITIVE_TERMS.items():
        if any(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])",
                         probe, re.IGNORECASE) for term in terms):
            categories.add(category)
    approval = doc.get("owner_approval")
    if isinstance(approval, (list, tuple)):
        approval = " ".join(str(item) for item in approval)
    return {"sensitive": bool(categories),
            "categories": sorted(categories),
            "owner_approval": str(approval or "").strip()}


def promote(ws, name) -> dict:
    """Admit a candidate: its cue passes in this workspace, at least two
    independent settled chains (distinct claims) in this workspace
    support it, and a sensitive surface carries an owner approval
    reference. No rank, no top-k, no capacity."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    staged = staging_root(ws_path) / skill
    active = active_root(ws_path) / skill
    if not (staged / SKILL_FILE).is_file():
        return {"promoted": False, "reason": "no-candidate", "skill": skill}
    if active.exists():
        return {"promoted": False, "reason": "active-exists", "skill": skill}
    sensitivity = candidate_sensitivity(ws_path, skill)
    if sensitivity["sensitive"] and not sensitivity["owner_approval"]:
        return {"promoted": False, "reason": "owner-approval-required",
                "skill": skill, "categories": sensitivity["categories"]}
    cue = evaluate_cue(ws_path, skill)
    if not cue["ok"]:
        return {"promoted": False, "reason": f"cue-refused:{cue['reason']}",
                "skill": skill, "cue": cue}
    outcomes = verified_outcomes(ws_path, skill)
    claims = sorted({str(row["claim"]) for row in outcomes})
    if len(claims) < MIN_INDEPENDENT_OUTCOMES:
        return {"promoted": False, "reason": "insufficient-evidence",
                "skill": skill, "outcomes": len(claims), "claims": claims,
                "workspace": str(ws_path.resolve())}
    try:
        active.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staged, active)
    except OSError as exc:
        warn("rlvr.skill_store.promote", f"{skill}: {exc}")
        return {"promoted": False, "reason": f"move-failed:{exc}",
                "skill": skill}
    return {"promoted": True, "reason": "promoted", "skill": skill,
            "outcomes": len(claims), "claims": claims,
            "path": str(active)}


def promote_staged(ws) -> list[dict]:
    """The settle pass's promotion executor: attempt every staged
    candidate whose evidence already meets the floor. Candidates below
    the floor are skipped without running their cue; a per-candidate
    fault is one canonical warn and never stops the sweep."""
    ws_path = Path(ws)
    out: list[dict] = []
    for skill in list_candidates(ws_path):
        try:
            if len(verified_outcomes(ws_path, skill)) \
                    < MIN_INDEPENDENT_OUTCOMES:
                continue
            out.append(promote(ws_path, skill))
        except (ImportError, OSError, RuntimeError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001
            # one bad skill never stops the sweep
            warn("rlvr.skill_store.promote_staged",
                 f"{skill}: {type(exc).__name__}: {exc}")
            out.append({"promoted": False, "reason": "error", "skill": skill})
    return out


# --------------------------------------------------------------- demotion
def _retire_verdict(verdict) -> str:
    verdict_text = str(verdict or "").strip()
    if verdict_text not in RETIREMENT_VERDICTS:
        raise ValueError(
            "skill store: demotion evidence must be failed or refuted, "
            f"got {verdict!r}")
    return verdict_text


def _demote_homes(ws_path: Path, skill: str):
    active = active_root(ws_path) / skill
    staged = staging_root(ws_path) / skill
    if not (active / SKILL_FILE).is_file():
        return active, staged, {"demoted": False, "reason": "not-active",
                                "skill": skill}
    if staged.exists():
        return active, staged, {"demoted": False, "reason": "staging-exists",
                                "skill": skill}
    return active, staged, None


def _demotion_workspace(ws_path: Path, outcome_ws, skill: str):
    outcome = Path(outcome_ws) if outcome_ws is not None else ws_path
    workspace = str(outcome.resolve())
    if workspace != str(ws_path.resolve()):
        return workspace, {"demoted": False,
                           "reason": "out-of-scope-workspace",
                           "skill": skill}
    return workspace, None


def _write_demotion_records(ws_path: Path, staged: Path, skill: str,
                            claim_text: str, workspace: str,
                            verdict_text: str, settled: dict,
                            reason: str) -> bool:
    barrier = {"schema": SCHEMA_DEMOTION, "skill": skill,
               "claim": claim_text, "workspace": workspace,
               "verdict": verdict_text, "ts": _utc_now()}
    try:
        _append_jsonl(staged / OUTCOMES_FILE, barrier)
    except OSError as exc:
        warn("rlvr.skill_store.demote_barrier", f"{skill}: {exc}")
    tombstone = {"schema": SCHEMA_TOMBSTONE, "skill": skill,
                 "claim": claim_text, "workspace": workspace,
                 "verdict": verdict_text, "reason": str(reason or ""),
                 "credit_ref": settled.get("credit_ref"),
                 "credit_units": settled.get("credit_units"),
                 "ts": _utc_now()}
    try:
        _append_jsonl(Path(ws_path) / TOMBSTONES_REL, tombstone)
        return True
    except OSError as exc:
        warn("rlvr.skill_store.demote_tombstone", f"{skill}: {exc}")
        return False


def demote(ws, name, *, claim, outcome_ws=None,
           verdict: str, reason: str = "") -> dict:
    """Demote an active skill on a failed or refuted settled outcome:
    move it back to staging, append a barrier row to its outcome log
    (prior evidence stops counting) and one tombstone row naming the
    evidence. A persistence fault is one WARN, never silent, and never
    undoes the demotion. Only evidence from this workspace can demote."""
    ws_path = _require_ws(ws)
    skill = _valid_name(name)
    verdict_text = _retire_verdict(verdict)
    claim_text = str(claim or "").strip()
    if not claim_text:
        raise ValueError("skill store: outcome claim reference is empty")
    active, staged, refusal = _demote_homes(ws_path, skill)
    if refusal is not None:
        return refusal
    workspace, refusal = _demotion_workspace(ws_path, outcome_ws, skill)
    if refusal is not None:
        return refusal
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
    persisted = _write_demotion_records(
        ws_path, staged, skill, claim_text, workspace, verdict_text,
        settled, reason)
    return {"demoted": True, "tombstone": persisted, "skill": skill,
            "reason": "", "path": str(staged)}


def tombstones(ws) -> list[dict]:
    """The tombstone rows of one workspace (oldest first)."""
    return _read_jsonl(Path(ws) / TOMBSTONES_REL, "tombstone")


# ------------------------------------------- the settle-wire retirement face
def _attribution_verdict(ws_path: Path, claim: str,
                         status) -> tuple:
    """(verdict, credit_units) earned by a SETTLED claim, else (None, None)."""
    word = str(status or "").strip().upper()
    verdict = _RETIREMENT_STATUS_MAP.get(word)
    if verdict is None and word not in _SUCCESS_CLAIM_STATUSES:
        return None, None
    settled = _settled(str(ws_path.resolve()), claim)
    if settled is None:
        return None, None
    if verdict is not None:
        return verdict, None
    credit = settled.get("credit_units")
    if isinstance(credit, (int, float)) and not isinstance(credit, bool) \
            and float(credit) > 0.0:
        return OUTCOME_VERIFIED, float(credit)
    return None, None


def _attribute_skill_use(ws_path, skill, claim_text, here, verdict,
                         credit_units):
    """One skill's pending-use attribution row (None = nothing to do)."""
    try:
        rows = list_outcomes(ws_path, skill)
        same = [r for r in rows if r.get("schema") == SCHEMA_OUTCOME
                and str(r.get("claim") or "").strip() == claim_text
                and str(r.get("workspace") or "").strip() == here]
        if any(r.get("attributed") is True for r in same):
            return None
        pending = [r for r in same
                   if str(r.get("verdict") or "") == OUTCOME_PENDING]
        if not pending:
            return None
        did = next((str(r.get("dispatch_id")).strip() for r in pending
                    if str(r.get("dispatch_id") or "").strip()), None)
        return record_outcome(
            ws_path, skill, claim=claim_text, outcome_ws=ws_path,
            verdict=verdict, dispatch_id=did, attributed=True,
            credit_units=credit_units)
    except (ImportError, OSError, RuntimeError, ValueError,
            KeyError, TypeError, AttributeError) as exc:  # noqa: BLE001
        # one bad skill never stops the sweep
        warn("rlvr.skill_store.attribute_claim_outcomes",
             f"{skill}: {type(exc).__name__}: {exc}")
        return None


def attribute_claim_outcomes(ws, claim, status) -> list[dict]:
    """Attribute pending skill uses naming ``claim`` from its settled
    outcome (K21). Append-only, idempotent, fail-open."""
    ws_path = Path(ws)
    claim_text = str(claim or "").strip()
    verdict, credit_units = (_attribution_verdict(ws_path, claim_text,
                                                  status)
                             if claim_text else (None, None))
    if verdict is None:
        return []
    here = str(ws_path.resolve())
    out: list[dict] = []
    try:
        names = sorted(set(list_active(ws_path))
                       | set(list_candidates(ws_path)))
    except (ImportError, OSError, RuntimeError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001
        # never the settle pass
        warn("rlvr.skill_store.attribute_claim_outcomes",
             f"{type(exc).__name__}: {exc}")
        return out
    for skill in names:
        res = _attribute_skill_use(ws_path, skill, claim_text, here,
                                   verdict, credit_units)
        if res is not None:
            out.append(res)
    return out


def settle_claim_skills(ws, claim, status) -> dict:
    """The settle pass's skill disposition for one claim: attribute the
    pending uses from the settled outcome, then the retirement sweep."""
    attributed = attribute_claim_outcomes(ws, claim, status)
    demoted = demote_failed_uses(ws, claim, status)
    return {"attributed": len(attributed), "demoted": len(demoted)}


def outcome_counts(ws, name) -> tuple[float, float]:
    """(success, failure) of THIS workspace's attributed settled outcomes."""
    here = str(Path(ws).resolve())
    success = failure = 0.0
    for row in list_outcomes(ws, name):
        if row.get("schema") != SCHEMA_OUTCOME \
                or str(row.get("workspace") or "").strip() != here \
                or row.get("attributed") is not True:
            continue
        verdict = str(row.get("verdict") or "")
        if verdict == OUTCOME_VERIFIED:
            success += 1.0
        elif verdict in RETIREMENT_VERDICTS:
            failure += 1.0
    return success, failure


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
                    row.get("schema") == SCHEMA_OUTCOME
                    and str(row.get("claim") or "").strip() == claim_text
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
            except (ImportError, OSError, RuntimeError, ValueError,
                    KeyError, TypeError, AttributeError) as exc:  # noqa
                # one bad skill never stops the sweep
                warn("rlvr.skill_store.demote_failed_uses",
                     f"{skill}: {type(exc).__name__}: {exc}")
    except (ImportError, OSError, RuntimeError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001
        # never the settle pass
        warn("rlvr.skill_store.demote_failed_uses",
             f"{type(exc).__name__}: {exc}")
    return out
