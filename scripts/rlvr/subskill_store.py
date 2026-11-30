#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/subskill_store.py — the learnable rollout sub-skill store
(rollout-chain Card C).

Card C generalizes the #960 family-playbook machinery ONE level up:
beside the family playbook (stable strategy facts) each FAMILY now has
at most one SUB-SKILL file — the admitted, distilled "how to roll this
family out" entries — injected WHOLE at init beside the playbook block.

THE GRAIN IS THE FAMILY (the recorded assumption; the WP-R2 cell
factory may later refine it — the file face does not preclude that
move). One file per family IS the novelty/dedup rule: a NEW sub-skill
file is only ever created when no file covers the family yet.

THE ADMISSION FUNNEL (the #1105 minimal rule, no tunable parameter):
a sub-skill file is CREATED only for a family holding at least
``MIN_INDEPENDENT_OBSERVATIONS`` independent settled terminal
observations (one terminal of one mission workspace = one observation;
the ledger dedups by workspace so observations stay independent). The
same fixed constant the experience-curation floor uses elsewhere
(compose.CARD_MIN_BACKING_ROWS). Below the floor every gate-clean op
is HELD (``below-admission-floor``) — never half-landed, nothing
accumulates; the model re-drafts from fresh terminal material at a
later terminal (宁缺毋滥). An EXISTING file takes modify/retire/add
adjustments through the mechanical gate without re-passing the floor:
adjusting an admitted file is not minting a new file.

THE STORE: one markdown file per family at
``experiments/blocked-path-units/subskills/<family>.md`` —
operator-local, NEVER tracked (``KUNGLAO_SUBSKILL_ROOT`` wins at call
time, else the repo-relative default; /experiments/ is gitignored).
Schema ``rollout-subskill/1``: the SAME markdown entry shape as the
playbook store (situation-precondition -> strategy line(s) ->
evidence refs), the SAME hard line budget, the SAME eviction policy.
The immutable entry/doc types, the tolerant reader and the culling
policy are REUSED from family_playbook by import — this module owns
only its schema stamp, its canonical serializer (the stamp line
differs), the observation ledger, the admission funnel and the
injection/version faces.

THE OBSERVATION LEDGER: ``observations.jsonl`` in the store root —
one append-only row ``{"family", "ws", "ts"}`` per settled terminal
observation, deduped on (family, resolved workspace) so one mission is
one observation. It is the admission currency ONLY; it is not a
settlement ledger (settlement truth stays in the run ledgers).

TRAINING-FREE (the owner's frequency restraint, HARD): this module
adds ZERO frozen-model calls. The single per-terminal playbook_distill
call extends its output contract with an optional per-op ``target``
field; the sub-skill share of that ONE call's patch is what this store
admits. Nothing here calls a model.

The injection face is ``session_block`` (labeled whole-file block,
empty when the family has no file — the caller's prompt stays
byte-identical to the no-sub-skill shape) and the read/display face is
``version`` (a stable content token display consumers may reference).

stdlib only.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    # direct-path execution: the package parent (scripts/) is NOT on
    # sys.path (path[0] is scripts/rlvr/) — insert it before the sibling
    # imports (the q_cells direct-execution pattern)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rlvr import family_playbook as fpb  # noqa: E402

#: the schema stamp (the comment line of every canonical file)
SCHEMA_COMMENT = ("<!-- kunglao-rollout-subskill/1; injected whole at "
                  "init; hard line budget -->")

#: the hard line budget of a canonical sub-skill file — the SAME
#: discipline the playbook store enforces; the eviction policy
#: (宁缺毋滥) is enforced against THIS number
SUBSKILL_LINE_BUDGET = 60

#: the injection-time line cap (the playbook store's injection budget:
#: a hand-seeded, never gate-checked oversized file must not ride into
#: every init prompt whole)
INJECTION_LINE_CAP = 120

#: the #1105 minimal admission floor: the SAME fixed constant the
#: experience-curation floor uses (compose.CARD_MIN_BACKING_ROWS); no
#: tunable parameter enters (pinned in tests)
MIN_INDEPENDENT_OBSERVATIONS = 2

#: operator-root override (KUNGLAO_PLAYBOOK_ROOT convention: read at
#: CALL time so tests and runners can redirect without import-order
#: traps)
ENV_SUBSKILL_ROOT = "KUNGLAO_SUBSKILL_ROOT"

ROOT = Path(__file__).resolve().parents[2]

#: the reason string carried when the funnel holds every gate-clean op
BELOW_FLOOR = "below-admission-floor"

#: the admitted file's default title line
_TITLE_PREFIX = "# subskill:"

#: the audit-row stamp of an ADMITTED sub-skill write (ONE row in the
#: workspace telemetry family when the funnel admits content; registered
#: in consolidated_ledger.NATIVE_SCHEMAS so a dead face reads 0, never
#: absent — the orphan-resolution precedent; emitted by the RUNNER, the
#: store itself stays pure filesystem)
SCHEMA = "rollout-subskill-distill/1"


# ---- the store faces (reuse fpb's immutable types verbatim) -----------------
PlaybookEntry = fpb.PlaybookEntry
PlaybookDoc = fpb.PlaybookDoc
entry_line_count = fpb.entry_line_count


def subskill_root() -> Path:
    """THE sub-skill-root face: the declared root override wins, else
    the repo-relative operator-local default (never a tracked path)."""
    import runtime_switches  # noqa: PLC0415 — leaf face, import-light
    override = runtime_switches.get_str(ENV_SUBSKILL_ROOT)
    return Path(override) if override else (
        ROOT / "experiments" / "blocked-path-units" / "subskills")


def subskill_path(family: str, root: Path | None = None) -> Path | None:
    """The family's sub-skill file, or None when the family name is not
    a plain path-safe token — the SAME fail-closed sanitation face as
    the playbook store (a hostile family string can never escape the
    subskills directory)."""
    base = Path(root) if root is not None else subskill_root()
    return fpb.playbook_path(family, root=base)


def parse(text: str, family: str = "") -> PlaybookDoc:
    """Parse a sub-skill file body — the playbook store's TOLERANT
    reader verbatim (blank lines, HTML comments and out-of-form
    preamble are dropped; the rollout-subskill/1 stamp IS an HTML
    comment, so the shared reader parses canonical files unchanged)."""
    return fpb.parse(text, family=family)


def serialize(doc: PlaybookDoc) -> str:
    """The ONE canonical form of a sub-skill file: the subskill title,
    THIS schema stamp, then the playbook store's entry blocks. The
    byte-stable round-trip half (pinned in tests)."""
    title = doc.title or (f"{_TITLE_PREFIX} {doc.family}"
                          if doc.family else _TITLE_PREFIX)
    body = fpb.serialize(fpb.PlaybookDoc(family=doc.family, title=title,
                                         entries=doc.entries))
    lines = body.split("\n")
    lines[1] = SCHEMA_COMMENT  # swap the playbook stamp for THIS stamp
    return "\n".join(lines)


def line_count(doc: PlaybookDoc) -> int:
    """The budgeted quantity: the canonical file's line count."""
    return len(serialize(doc).splitlines())


def fit_budget(doc: PlaybookDoc,
               budget: int = SUBSKILL_LINE_BUDGET) -> tuple[PlaybookDoc,
                                                            int]:
    """Capacity culling — the playbook store's eviction policy verbatim
    (lowest-evidence-count entries first, later position on ties; the
    loop always terminates on the two-line header). The count differs
    from fpb.line_count only by stamp CONTENT, never by line NUMBER, so
    the culling decisions are identical; reimplemented here only to
    count THIS serializer's lines."""
    entries = list(doc.entries)
    culled = 0
    while entries and line_count(
            PlaybookDoc(family=doc.family, title=doc.title,
                        entries=tuple(entries))) > budget:
        worst = min(range(len(entries)),
                    key=lambda i: (len(entries[i].evidence), -i))
        entries.pop(worst)
        culled += 1
    return (PlaybookDoc(family=doc.family, title=doc.title,
                        entries=tuple(entries)), culled)


def load_family(family: str, root: Path | None = None) -> PlaybookDoc | None:
    """The whole sub-skill for a family, or None when there is no file
    (no sub-skill is a NORMAL state — a family below the funnel — never
    an error). Unreadable file also degrades to None: the injection is
    an enhancement; a broken store must never block a session."""
    path = subskill_path(family, root)
    if path is None or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return parse(text, family=str(family))


def save(doc: PlaybookDoc, path: Path) -> Path:
    """Write the canonical form (ONE write — the admission funnel builds
    the complete new file in memory first, so a half-applied patch is
    structurally impossible)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialize(doc), encoding="utf-8")
    return path


def version(family: str, root: Path | None = None) -> str:
    """The read/display face: a stable content token for the family's
    sub-skill (sha256 of the canonical file bytes, first 12 hex chars).
    Empty when the family has no file. Display consumers (chains /
    statusline / feed) reference THIS token — never file paths."""
    path = subskill_path(family, root)
    if path is None or not path.is_file():
        return ""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


# ---- the observation ledger (the admission currency) ------------------------
def _utc_now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def observations_path(root: Path | None = None) -> Path:
    """The append-only observation ledger, in the store root."""
    base = Path(root) if root is not None else subskill_root()
    return base / "observations.jsonl"


def _read_observations(root: Path | None) -> list[dict]:
    path = observations_path(root)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8",
                               errors="replace").splitlines()
    except OSError:
        return []
    rows: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # a torn tail line never counts as an observation
        if isinstance(row, dict):
            rows.append(row)
    return rows


def record_observation(family: str, ws, *, root: Path | None = None
                       ) -> bool:
    """Record ONE settled terminal observation of the family: an
    append-only ``{"family", "ws", "ts"}`` row, deduped on (family,
    resolved workspace) so one mission stays ONE independent
    observation. Returns True when a NEW row landed. Fail-closed on a
    hostile family name (no row, no file, no raise)."""
    name = str(family or "").strip()
    if subskill_path(name, root) is None:
        return False
    ws_id = str(Path(ws).resolve())
    rows = _read_observations(root)
    for row in rows:
        if str(row.get("family") or "") == name \
                and str(row.get("ws") or "") == ws_id:
            return False
    path = observations_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"family": name, "ws": ws_id, "ts": _utc_now_z()}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def observation_count(family: str, *, root: Path | None = None) -> int:
    """The family's independent settled observations: DISTINCT recorded
    workspaces (the dedup happened at record time; a torn or duplicated
    tail row cannot inflate the count)."""
    name = str(family or "").strip()
    seen: set[str] = set()
    for row in _read_observations(root):
        if str(row.get("family") or "") == name:
            seen.add(str(row.get("ws") or ""))
    return len(seen)


# ---- the admission funnel ----------------------------------------------------
def _apply_ops(doc: PlaybookDoc, ops: list[dict],
               family: str) -> PlaybookDoc:
    """Apply gate-clean ops to the doc — the playbook distill apply
    shape (retire removes, modify replaces text and unions evidence,
    add appends), local so the funnel owns the whole write. Ignores
    contract fields outside the op vocabulary (e.g. ``target``)."""
    entries = list(doc.entries)
    for op in ops:
        kind, section = op["op"], op["section"]
        if kind == "retire":
            entries = [e for e in entries if e.situation != section]
            continue
        text_lines = tuple(str(op["text"]).splitlines())
        if kind == "modify":
            entries = [
                e if e.situation != section else PlaybookEntry(
                    situation=e.situation, lines=text_lines,
                    evidence=tuple(
                        list(e.evidence)
                        + [r for r in op["evidence_refs"]
                           if r not in e.evidence]))
                for e in entries]
            continue
        entries.append(PlaybookEntry(
            situation=section, lines=text_lines,
            evidence=tuple(op["evidence_refs"])))
    title = doc.title or (f"{_TITLE_PREFIX} {family}" if family
                          else _TITLE_PREFIX)
    return PlaybookDoc(family=family or doc.family, title=title,
                       entries=tuple(entries))


def apply_admitted(ops: list[dict], family: str, *,
                   root: Path | None = None,
                   min_observations: int = MIN_INDEPENDENT_OBSERVATIONS
                   ) -> dict:
    """THE ADMISSION FUNNEL: gate-clean sub-skill ops land only here.

    - no file yet + observations below the floor -> every op HELD
      (``below-admission-floor``), the store untouched (宁缺毋滥:
      nothing accumulates below the floor; a later terminal re-drafts
      from fresh material);
    - no file + floor reached -> the file is created (the one novelty
      door — the family grain IS the dedup);
    - file exists -> the ops are adjustments to the admitted file, no
      new floor.

    Deterministic; immutable (the new file is built in memory, written
    once). Returns {"applied", "patch", "held", "observations"}."""
    name = str(family or "").strip()
    empty = {"applied": False, "patch": [], "held": "",
             "observations": 0}
    if subskill_path(name, root) is None:
        empty["held"] = "unsanitary-family-name"
        return empty
    if not ops:
        empty["observations"] = observation_count(name, root=root)
        return empty
    obs = observation_count(name, root=root)
    empty["observations"] = obs
    doc = load_family(name, root)
    if doc is None and obs < min_observations:
        empty["held"] = BELOW_FLOOR
        return empty
    merged = _apply_ops(doc if doc is not None else PlaybookDoc(
        family=name, title=""), ops, name)
    fitted, _culled = fit_budget(merged)
    if not fitted.entries:
        # the ops retired/over-culled everything: an empty sub-skill
        # file is not admitted knowledge — hold (the file stays as-is)
        empty["held"] = "empty-after-cull"
        return empty
    save(fitted, subskill_path(name, root))
    return {"applied": True, "patch": list(ops), "held": "",
            "observations": obs}


# ---- the injection face -------------------------------------------------------
BLOCK_LABEL = (
    "ROLLOUT SUB-SKILL (injected WHOLE at init from the operator-local "
    "sub-skill store — the admitted learned sub-skill entries for this "
    "family, distilled from prior settled rollouts and admitted only "
    "past the observation funnel; provenance context, not a task "
    "instruction):")


def session_block(family: str, root: Path | None = None) -> str:
    """The init-injection block: label + the whole canonical sub-skill
    file. Empty when the family has no file (or an unreadable one) —
    the caller's prompt stays byte-identical to the no-sub-skill shape.
    NO retrieval, NO selection: the whole file or nothing. The line
    budget is enforced at INJECTION too (a hand-seeded oversized file
    must not ride into every init prompt whole)."""
    doc = load_family(family, root)
    if doc is None or not doc.entries:
        return ""
    body = serialize(doc).rstrip(chr(10))
    if (body.count(chr(10)) + 1) > INJECTION_LINE_CAP:
        import kunglao_log as _kl
        _kl.warn("subskill_store", f"{family}: sub-skill exceeds the "
                 "injection budget — skipped (shrink the sub-skill)")
        return ""
    return f"{BLOCK_LABEL}\n\n{body}"
