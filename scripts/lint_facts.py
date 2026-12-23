#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lint_facts.py — kunglao facts × malware-veri-notes frontmatter schema, aligned lint (#336).

Strict schema validation for workspace facts (facts/F*.md). Enforces the FULL
schema documented in malware-veri-notes/references/frontmatter-schema.md —
including the checks the external lint-notes.py does NOT cover (title/created/
last_reviewed/source enum/status×source×confidence matrix/provenance
content_sha256/credibility/alternatives). lint-notes.py remains the
cross-project gate for notes; this wrapper is the kunglao gate for facts.

Exit 0 = clean, 1 = errors found, 2 = usage error.

Usage:
    python scripts/lint_facts.py <WORKSPACE> [--json]

Design notes
------------
- Parses frontmatter with PyYAML first, falls back to a tolerant key/value
  parser (semantics ported from malware-veri-notes parse_fm.py — tolerant of
  the loose YAML-ish subset that pre-migration kunglao facts used).
- kunglao extension layer (claim/reproduce/expected/verified) is validated for
  key presence only — value semantics stay with scripts/kunglao_verify.py (#332).
- Two-layer state mapping (claim-register workflow state ↔ status+verify_status)
  lives in references/schemas/state-mapping.md; drift between layers is a WARNING here,
  never an error — the claim register is authoritative for workflow state.
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

# ---------- schema constants (mirror frontmatter-schema.md) ----------

# #536: fact schema pin — the revision of templates/fact-frontmatter.md that
# facts are written against. Emitted in every lint output mode (text +
# --json `active_schema_rev`) so consumers can detect version skew against
# the schema authority in the live skill dir. Bump ONLY on a
# backward-incompatible frontmatter schema change (a new optional field is
# not a revision bump).
ACTIVE_SCHEMA_REV = 2  # #663 anomaly detection schema bump

VALID_STATUS = {"PROVEN", "INFERRED", "NEGATIVE", "REFUTED", "OPEN", "DEFERRED", "VERIFIED"}
VALID_SOURCE = {
    "static-decompile", "dynamic-trace", "frida-capture", "qiling-emu",
    "vt-pivot", "public-osint", "inference", "analyst-judgment",
}
VALID_CONFIDENCE = {"high", "medium", "low"}
VALID_BOUNDARY_TYPE = {
    "confirmed", "capability_not_executed", "link_not_closed", "source_derived",
    "observation", "coordinate", "pure_negative", "contradiction", "numeric",
    "anomaly",
}
OPEN_BOUNDARY_TYPES = {"capability_not_executed", "link_not_closed",
                       "source_derived", "observation", "numeric"}
EMPTY_GATE_TYPES = {"confirmed", "pure_negative", "contradiction", "coordinate", "anomaly"}
VALID_VERIFY_STATUS = {"pending", "passes", "partial", "fails", "stale"}
# issue 215: the evidence-class extension (claim gate input). triage =
# string/byte scanning without decompilation or execution; decompile =
# decompiled source or decompiler-grade index/taint; dynamic = runtime
# observation. Absent/unrecognized reads as triage at the gate.
VALID_EVIDENCE_CLASSES = {"triage", "decompile", "dynamic"}
VALID_CONFIDENCE_ZH = {"可确认", "表明", "倾向于", "可关联", "不支持"}
VALID_PROVENANCE_ROLES = {"sample_raw", "decompiled_c", "disassembled_s",
                          "recompute_script", "hex_bytes_inline", "capture_log",
                          "screenshot", "public_doc", "other"}
CODE_SOURCE_VALUES = {"static-decompile", "dynamic-trace", "qiling-emu"}
NEGATIVE_SOURCE_VALUES = {"static-decompile", "dynamic-trace", "qiling-emu",
                          "vt-pivot", "public-osint"}
# issue 803: the web lane's native evidence sources — registered in ONE
# place (scripts/evidence_certify.WEB_SOURCE_ENUM) and mirrored here for
# the frontmatter contract. On lane: web the mandatory set slims to the
# ~6 load-bearing fields and these sources join the status x source
# matrix; off the web lane they are NOT in the enum (the lane contract
# never leaks into the malware projection).
WEB_MANDATORY_FIELDS = ("id", "type", "title", "status", "source",
                        "claim_id")


def web_source_values() -> frozenset:
    """The web-native source enum (lazy import — the certification face
    owns the vocabulary, the lint face consumes it)."""
    from evidence_certify import WEB_SOURCE_ENUM
    return frozenset(WEB_SOURCE_ENUM)


def workspace_lane(ws) -> str | None:
    """<ws>/task_spec.yaml `lane:` — None on absent/blank/unknown (the
    lane gate owns refusal at init; the lint face never guesses a lane
    to enforce a contract on). Mirrors dispatch_gate._workspace_lane's
    read without importing the hook."""
    path = Path(ws) / "task_spec.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8",
                                             errors="replace"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("lane")
    if isinstance(raw, str) and raw.strip().lower() in {
            "malware", "algorithm", "protocol", "web", "data", "app"}:
        return raw.strip().lower()
    return None

ID_RE = re.compile(r"^F\d{3,}-[a-z0-9]+(?:-[a-z0-9]+)*$")
CLAIM_ID_RE = re.compile(r"^C-\d{3,}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CREDIBILITY_RE = re.compile(r"^[A-F][1-6]$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

STALENESS_WARN_DAYS = 30

# status → (legal sources, legal confidence). OPEN/DEFERRED omit both.
LEGAL_COMBOS = {
    "PROVEN": (VALID_SOURCE - {"inference", "analyst-judgment"}, {"high"}),
    "INFERRED": (VALID_SOURCE, {"medium"}),
    "NEGATIVE": (NEGATIVE_SOURCE_VALUES, {"high"}),
    "REFUTED": (VALID_SOURCE - {"inference", "analyst-judgment"}, {"high"}),
    "OPEN": (set(), set()),
    "DEFERRED": (set(), set()),
    "VERIFIED": (VALID_SOURCE - {"inference", "analyst-judgment"}, {"high"}),
}

# confidence_zh 5-verb mapping (frontmatter-schema.md §confidence_zh mapping)
CONFIDENCE_ZH_RULES = [
    ("可确认", {"high"}, {"PROVEN", "VERIFIED", "REFUTED"}),
    ("表明", {"high"}, {"INFERRED"}),
    ("倾向于", {"medium"}, {"INFERRED"}),
    ("可关联", {"low"}, {"INFERRED"}, {"public-osint", "vt-pivot"}),
    ("不支持", {"high"}, {"NEGATIVE"}, NEGATIVE_SOURCE_VALUES),
]

# two-layer state mapping (references/schemas/state-mapping.md) — WARNING-only drift check
WORKFLOW_TO_GATE = {
    "PROVEN": {"passes"}, "VERIFIED": {"pending", "partial", "passes"},  # verifier-side / maker shape
    "REFUTED": {"passes"}, "NEGATIVE": {"passes", "partial"},
    "INFERRED": {"pending", "partial"},
    "OPEN": {"pending"}, "DEFERRED": {"pending"},
}

EXTENSION_FIELDS = ("claim", "reproduce", "expected", "verified")

# L-1 (#532): the fact frontmatter fields that CITE a claim. Pre-#532 only the
# singular `claim_id` was validated, and only against CLAIM_ID_RE — the live
# 2026-08-20 dump used `claim_ids: [C-001, q1]` and passed clean because the
# plural alias was never read and the register was never opened.
# NOTE: the extension-layer `claim` field is the claim STATEMENT (free text,
# e.g. "Sample Overview: Language, Architecture, Packer" — see the #336
# template and migrate_facts), not a claim reference. It is deliberately NOT
# a claim-ref field; the live-dump shapes this closes are claim_id/claim_ids
# (+ a plural `claims` list), all of which carry C-NNN ids by convention.
CLAIM_REF_FIELDS = ("claim_id", "claim_ids", "claims")

# L-3 (#532): the closed set of legal frontmatter keys. Anything else warns
# (never errors — schema growth must not hard-block a write). Drawn from
# lint_fact() + the template are the golden basis; a per-workspace curated
# migrate output is NOT part of it (#809: migration is opt-in --map +
# fingerprint-gated — un-gated migrate output is exactly how the live-run sample
# workspace got poisoned).
KNOWN_FRONTMATTER_KEYS = frozenset({
    "id", "type", "title", "status", "claim_id", "claim_ids", "claims", "claim",
    "created", "last_reviewed", "boundary_type", "promotion_gate", "source",
    "confidence", "confidence_zh", "confidence_band", "verify_status", "verified_by_run",
    "verifier_sign_off", "provenance", "reproduce", "expected",
    "expected_sha256", "output", "output_sha256", "verified", "facts_used",
    "depends_on", "alternatives", "supersedes", "superseded_by", "iocs",
    "hypothesis",
    "trace_id",  # #879 trace identity: mission chain id (worker echo channel)
    "creator",  # issue-379 round-credit provenance: the dispatch id that created this fact
    "created_by_dispatch",  # harness stamp: the dispatch that created this fact (at write time)
    "evidence_class",  # issue 215: evidence-grade class (claim-gate input)
    "assumptions",  # issue 250: '<topic>=<polarity>' premises (semantic refutation)
    "temporal_scope",  # issue 341: 'runtime' for volatile runtime-state facts
    "subject_slot",  # issue 341: stable slot id (e.g. config-decrypt-key)
    "value_fingerprint",  # issue 341: sha256 hex of the observed value only
    "captured_at",  # issue 341: ISO-8601 capture timestamp
    "uncertainty",  # optional per-fact counter-hypothesis / not-yet-confirmed note (non-empty string when present)
    "next_probe",  # optional next runnable experiment, dispatch-consumable as a verbatim sub-goal (non-empty string when present)
})

# L-4 (#532): the body '## Status' line must reconcile with frontmatter status.
BODY_STATUS_RE = re.compile(r"^##\s+Status\s*$\n+^\s*([A-Z][A-Z-]*)\s*$",
                            re.MULTILINE)

# issue 250: observation-vs-world wording. An observational-source fact whose
# TITLE asserts a world-existential without a tool-scope qualifier stores a
# tool observation as a world claim ("tool X found no Y" != "no Y exists" —
# the xref-null->uncalled incident).
OBSERVATIONAL_SOURCES = CODE_SOURCE_VALUES | {"frida-capture"}
WORLD_EXISTENTIAL_RE = re.compile(
    r"\b(no callers?|no xrefs?|no references?|no call sites?|uncalled|"
    r"not called|never called|does not exist|doesn'?t exist)\b",
    re.IGNORECASE)
TOOL_SCOPE_RE = re.compile(
    r"(xref|cross[- ]reference|decompil|ghidra|ida\b|binja|frida|qiling|"
    r"debugger|jdb\b|tracer|objdump|radare|\br2\b|static analysis|"
    r"dynamic analysis|static dump|dynamic trace|observation:|found by|"
    r"found via|per [a-z]|via [a-z])",
    re.IGNORECASE)


# ---------- frontmatter parsing ----------

def _coerce_yaml_scalars(obj):
    if isinstance(obj, datetime.datetime):
        return obj.date().isoformat()
    if isinstance(obj, datetime.date):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _coerce_yaml_scalars(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_coerce_yaml_scalars(v) for v in obj]
    return obj


def parse_frontmatter(text: str):
    """Return (fm, body, error). fm={} when no fence; error set when unparseable.

    Tolerant parser fallback semantics ported from malware-veri-notes
    scripts/parse_fm.py (kv + list-block subset), credited upstream."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, "no-frontmatter"
    end = None
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            end = i
            break
    if end is None:
        return {}, text, "no-closing-fence"
    fm_text = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1:])
    if yaml is not None:
        try:
            fm = yaml.safe_load(fm_text)
            if isinstance(fm, dict):
                return _coerce_yaml_scalars(fm), body, None
        except yaml.YAMLError as exc:
            warn("parse_frontmatter", f"{type(exc).__name__}: {exc}")
    fm = _parse_kv_block(lines[1:end])
    return fm, body, "yaml-unparseable"


def _parse_kv_block(lines):
    """Tolerant key/value + list-of-dicts block parser (parse_fm.py semantics)."""
    fm: dict = {}
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if not raw[:1].isspace() and ":" in stripped:
            key, _, val = stripped.partition(":")
            key = key.strip()
            val = val.strip()
            if val in ("", "|", ">"):
                j = i + 1
                block = []
                while j < len(lines) and (lines[j].startswith(" ") or lines[j].startswith("\t")):
                    block.append(lines[j])
                    j += 1
                fm[key] = _parse_block(block)
                i = j
                continue
            if val.startswith("[") and val.endswith("]"):
                fm[key] = _parse_inline_list(val)
                i += 1
                continue
            fm[key] = _parse_scalar(val)
        i += 1
    return fm


def _parse_block(block):
    if not block:
        return []
    if all(b.lstrip().startswith("- ") or not b.strip() for b in block):
        items = []
        groups = []
        cur = []
        for b in block:
            s = b.lstrip()
            if s.startswith("- "):
                if cur:
                    groups.append(cur)
                cur = [s[2:]]
            else:
                cur.append(s)
        if cur:
            groups.append(cur)
        for g in groups:
            if not g:
                continue
            first = g[0].strip()
            if first.startswith("{") and first.endswith("}"):
                items.append(_parse_inline_dict(first))
            elif ":" in first and not (first.startswith('"') or first.startswith("'")):
                item = {}
                k, _, v = first.partition(":")
                item[k.strip()] = _parse_scalar(v.strip())
                for extra in g[1:]:
                    if ":" in extra and not extra.lstrip().startswith("- "):
                        k2, _, v2 = extra.partition(":")
                        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k2.strip()):
                            item[k2.strip()] = _parse_scalar(v2.strip())
                items.append(item)
            else:
                items.append(_parse_scalar(first))
        return items
    d = {}
    for b in block:
        s = b.strip()
        if ":" in s and not s.startswith("-"):
            k, _, v = s.partition(":")
            d[k.strip()] = _parse_scalar(v.strip())
    return d


def _parse_inline_dict(s):
    inner = s.strip()[1:-1].strip()
    d = {}
    depth = 0
    in_str = None
    cur = ""
    for ch in inner:
        if in_str:
            cur += ch
            if ch == in_str:
                in_str = None
        elif ch in '"\'':
            in_str = ch
            cur += ch
        elif ch in "([{":
            depth += 1
            cur += ch
        elif ch in ")]}":
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            _add_kv(d, cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        _add_kv(d, cur.strip())
    return d


def _add_kv(d, pair):
    if ":" not in pair:
        return
    k, _, v = pair.partition(":")
    d[k.strip()] = _parse_scalar(v.strip())


def _parse_inline_list(s):
    inner = s.strip()[1:-1].strip()
    if not inner:
        return []
    out = []
    depth = 0
    cur = ""
    in_str = None
    for ch in inner:
        if in_str:
            cur += ch
            if ch == in_str:
                in_str = None
        elif ch in "\"'":
            in_str = ch
            cur += ch
        elif ch in "([{":
            depth += 1
            cur += ch
        elif ch in ")]}":
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            out.append(_parse_item(cur.strip()))
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(_parse_item(cur.strip()))
    return out


def _parse_item(s):
    s = s.strip()
    if s.startswith("{") and s.endswith("}"):
        return _parse_inline_dict(s)
    return _parse_scalar(s)


def _parse_scalar(s):
    s = s.strip()
    if not s:
        return ""
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s in ("null", "~"):
        return None
    if s.lower() in ("true", "yes"):
        return True
    if s.lower() in ("false", "no"):
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if s.startswith("[") and s.endswith("]"):
        return s  # raw bracketed scalar — caller handles inline lists
    return s


def _load_fact(path: Path):
    """Return parsed frontmatter dict ({} if unparseable/no fence)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    fm, _body, _err = parse_frontmatter(text)
    return fm or {}


# ---------- L-1 claim-existence lookback (#532) ----------

def read_register_claim_ids(ws: Path) -> tuple[set[str], bool]:
    """(claim ids present in claim-register.yaml, register_found).

    Tolerant: an unparseable register returns (set(), False) so the caller
    degrades to NO_REGISTER (warning) instead of turning every fact into a
    ghost-claim error.
    """
    reg = Path(ws) / "claim-register.yaml"
    if not reg.is_file():
        return set(), False
    try:
        data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, RecursionError) as exc:
        # tolerant read, same posture as parse_frontmatter — but seen
        warn("lint_facts.register_ids", f"claim register unreadable: "
                                        f"{type(exc).__name__}: {exc}")
        return set(), False
    claims = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(claims, list):
        return set(), False
    return {str(c.get("id")) for c in claims
            if isinstance(c, dict) and c.get("id")}, True


def collect_claim_refs(fm: dict) -> list[str]:
    """Every claim id this fact cites, across singular and plural fields."""
    refs: list[str] = []
    for field in CLAIM_REF_FIELDS:
        v = fm.get(field)
        if v is None:
            continue
        if isinstance(v, (list, tuple)):
            refs.extend(str(x) for x in v)
        else:
            refs.append(str(v))
    return [r for r in refs if r]


# ---------- the fact-certification gate ----------

def read_register_proven(ws: Path) -> set:
    """Claim ids the register carries as PROVEN. The promotion gate is
    the only sanctioned writer of that status (ws_yaml single-writer +
    the claims-count monotonicity wall), so this set is the anchor the
    certification gate backs terminal fact statuses against. Tolerant:
    an unreadable register yields an empty set — every terminal status
    goes uncertified (the fail-closed-on-reward direction)."""
    reg = Path(ws) / "claim-register.yaml"
    if not reg.is_file():
        return set()
    try:
        data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, RecursionError) as exc:
        # tolerant read, the register posture — but seen
        warn("lint_facts.register_proven", f"claim register unreadable: "
                                           f"{type(exc).__name__}: {exc}")
        return set()
    claims = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(claims, list):
        return set()
    return {str(c.get("id")) for c in claims
            if isinstance(c, dict) and c.get("id")
            and str(c.get("status") or "").strip().upper() == "PROVEN"}


def certification_defects(fm: dict, body: str, proven: set,
                          fact_ids: set,
                          lane: str | None = None) -> list:
    """One fact's certification defects: the fact grammar's error
    defects (lint_fact) plus the terminal-status provenance rule — a
    PROVEN/VERIFIED status counts as verified only when EVERY claim the
    fact cites is register-PROVEN; a terminal status without any claim
    citation is uncertifiable. Non-terminal statuses carry no
    certification defect (the grammar still applies)."""
    errs = [d for d in lint_fact(str(fm.get("id") or ""), fm, fact_ids,
                                 body, lane=lane) if d[0] == "error"]
    status = str(fm.get("status") or "").strip().upper()
    if status in ("PROVEN", "VERIFIED"):
        refs = collect_claim_refs(fm)
        if not refs:
            errs.append(_issue("error", "UNCERTIFIABLE_TERMINAL",
                               str(fm.get("id") or ""),
                               "terminal status without a claim citation "
                               "is not certifiable"))
        elif not all(r in proven for r in refs):
            errs.append(_issue(
                "error", "TERMINAL_NOT_REGISTER_BACKED",
                str(fm.get("id") or ""),
                "terminal status is not register-backed (cited claims "
                "not PROVEN: "
                f"{sorted(r for r in refs if r not in proven)})"))
    return errs


def certification_scan(ws: Path) -> dict:
    """The workspace certification scan: one tolerant pass over
    facts/*.md returning stem -> {certified, status, refs}. A fact is
    CERTIFIED iff its grammar is clean (lint_fact, error severity) and
    a terminal status (PROVEN/VERIFIED) is register-backed (the
    promotion write-back sync is the sanctioned terminal writer).
    Malformed files scan as uncertified; never a raise."""
    ws = Path(ws)
    facts_dir = ws / "facts"
    out: dict = {}
    if not facts_dir.is_dir():
        return out
    fact_ids: set = set()
    parsed: list = []
    for p in sorted(facts_dir.glob("*.md")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        fm, body, _err = parse_frontmatter(text)
        fid = str((fm or {}).get("id") or p.stem)
        if fm and fm.get("id"):
            fact_ids.add(str(fm.get("id")))
        parsed.append((p, fid, fm or {}, body))
    proven = read_register_proven(ws)
    lane = workspace_lane(ws)
    for p, fid, fm, body in parsed:
        if not fm:
            out[p.stem] = {"certified": False, "status": "", "refs": []}
            continue
        errs = certification_defects(fm, body, proven, fact_ids, lane=lane)
        out[p.stem] = {
            "certified": not errs,
            "status": str(fm.get("status") or "").strip().upper(),
            "refs": collect_claim_refs(fm),
        }
    return out


# ---------- Issue 648: creator provenance vs dispatch anchors ----------

def claim_has_dispatch_anchor(ws: Path, claim_id: str) -> bool:
    """True when the claim's approval-point anchor log carries content.

    The anchor log (`runs/.dispatch-anchor-<key>.jsonl`, key = claim id with
    dashes stripped — the worker_budget_gates.stamp_dispatch_anchor
    convention) is appended at the dispatch APPROVAL point, so a non-empty
    log is proof that at least one dispatch ran for this claim. The question
    here is presence-of-content ("was this claim ever dispatched?"), so any
    non-blank line counts — unlike the anchor EVIDENCE reads, which skip
    unparseable rows.
    """
    key = str(claim_id).replace("-", "")
    log = Path(ws) / "runs" / f".dispatch-anchor-{key}.jsonl"
    try:
        return any(ln.strip() for ln in log.read_text(
            encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return False


# ---------- L-2 / W-4: facts/_INDEX.md row linter (#532) ----------
# #538 constraint: tools/_lib/index_schema.py is THE single _INDEX parser.
# The row grammar derives from it (SEP=' | ', 4 columns, status in
# FACT_STATUSES) so the linter and the writer can never disagree on format.

_LIB_DIR = Path(__file__).resolve().parent.parent / "tools" / "_lib"

_INDEX_SEPARATOR_RE = re.compile(r"^\|[\s|:-]+\|$")


def _index_status_values() -> frozenset[str]:
    """Canonical status set from the single parser (import-guarded — the
    linter degrades to VALID_STATUS when tools/_lib is absent).

    #863 conflict ruling: the workflow-layer word PARTIALLY-VERIFIED is NOT
    a legal facts/_INDEX.md status column value (workflow state belongs to
    claim-register / references/schemas/state-mapping.md, same posture as the
    frontmatter BAD_STATUS rule). Memoized: called once per _INDEX row."""
    cached = _INDEX_STATUS_CACHE.get("v")
    if cached is not None:
        return cached
    if str(_LIB_DIR) not in sys.path:
        sys.path.insert(0, str(_LIB_DIR))
    try:
        from index_schema import FACT_STATUSES
        values = frozenset(FACT_STATUSES)
    except ImportError:
        values = frozenset(VALID_STATUS)
    _INDEX_STATUS_CACHE["v"] = values
    return values


_INDEX_STATUS_CACHE: dict = {}


def lint_index_row(row: str, lineno: int) -> list:
    """Validate ONE facts/_INDEX.md table row (L-2/W-4 #532).

    Two row grammars are accepted, mirroring the repo's real indexes: the
    pipe-table form ('| fact | status | claim | conclusion |') and the
    #538 canonical form ('fact | status | claim | conclusion'). The first
    three columns are strict; the conclusion column is free text and may
    contain ' | ' (#538 single-schema rule: parsers join, not split) — an
    escaped pipe ('\\|') is not a separator."""
    s = row.strip()
    unescaped = s.replace("\\|", "\x00")
    cells = [c.strip().replace("\x00", "|") for c in unescaped.strip("|").split("|")]
    if len(cells) < 4:
        return [("error", "BAD_INDEX_SHAPE",
                 f"_INDEX.md:{lineno}: expected 4 columns, got {len(cells)}: {s!r}")]
    fact_id, status, claim_id = cells[0], cells[1], cells[2]
    issues = []
    if not fact_id:
        issues.append(("error", "BAD_INDEX_FACT_ID",
                       f"_INDEX.md:{lineno}: empty fact id column"))
    if status not in _index_status_values():
        issues.append(("error", "BAD_INDEX_STATUS",
                       f"_INDEX.md:{lineno}: status {status!r} is not one of "
                       f"{sorted(_index_status_values())} — column drift"))
    if claim_id and not CLAIM_ID_RE.match(claim_id):
        issues.append(("error", "BAD_INDEX_CLAIM_ID",
                       f"_INDEX.md:{lineno}: claim column {claim_id!r} is not a C-NNN id"))
    return issues


def _index_data_rows(path: Path):
    """(lineno, raw line) of every data row of facts/_INDEX.md —
    comments, blanks, the pipe-table header and separator rows skipped
    (the single skip set both lint_index and the 1-F4 divergence
    detector walk)."""
    if not Path(path).is_file():
        return
    for lineno, line in enumerate(
            Path(path).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if _INDEX_SEPARATOR_RE.fullmatch(s):
            continue
        if s.startswith("|") and s.lower().startswith("| fact"):
            continue  # pipe-table header row
        yield lineno, line


def lint_index(path: Path) -> list:
    """Every data row of facts/_INDEX.md. Comments, blanks, pipe-table
    header + separator rows skipped. Pipe-table rows keep their leading
    '|' (strip() handles it) and both row grammars validate through
    lint_index_row."""
    issues: list = []
    for lineno, line in _index_data_rows(path):
        issues.extend(lint_index_row(line.strip(), lineno))
    return issues


# 1-F4: the row ↔ frontmatter agreement detector. The only index
# writer is promotion-scoped (fact_status_sync), so every other status
# transition leaves the row behind; this join is the audit-named
# cheapest detector (lint validated row SHAPE, never agreement).
_FACT_TOKEN_RE = re.compile(r"^F\d+")


def _index_status_divergence(parsed: dict, index_path: Path) -> list:
    """Warning-level rows whose status column disagrees with the fact
    file's frontmatter status. The join normalizes the slugged file name
    and the bare F<NNN> row token (an ambiguous token — several facts —
    is skipped, never guessed); a row naming no fact file has no
    frontmatter to compare and stays the shape validator's domain."""
    by_key: dict[str, str] = {}
    by_token: dict[str, str | None] = {}
    for p, (fm, _body, _perr) in parsed.items():
        status = str(fm.get("status") or "").strip().upper()
        if not status:
            continue
        for key in (str(fm.get("id") or "").strip(), Path(p).stem):
            if key:
                by_key[key] = status
        m = _FACT_TOKEN_RE.match(Path(p).stem)
        if m:
            token = m.group(0)
            if by_token.get(token, status) != status:
                by_token[token] = None  # ambiguous: two facts, two statuses
            else:
                by_token[token] = status
    issues: list = []
    for lineno, line in _index_data_rows(index_path):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue  # BAD_INDEX_SHAPE owns the structural defect
        fact_cell, status_cell = cells[0], cells[1]
        status = by_key.get(fact_cell)
        if status is None:
            m = _FACT_TOKEN_RE.match(fact_cell)
            status = by_token.get(m.group(0)) if m else None
        if status is None or status_cell.upper() == status:
            continue
        issues.append(("warning", "INDEX_STATUS_DIVERGENCE",
                       f"_INDEX.md:{lineno}: row status {status_cell!r} "
                       f"disagrees with fact {fact_cell!r} frontmatter "
                       f"status {status!r} — reconcile the row (the "
                       f"promotion sync only covers PROVEN) (1-F4)"))
    return issues


# ---------- lint rules ----------

def _issue(sev, code, fact_id, msg):
    return (sev, code, f"fact {fact_id}: {msg}")


def lint_fact(fid: str, fm: dict, fact_ids: set, body: str = "",
              lane: str | None = None) -> list:
    issues = []
    t = fm.get("type")
    if t != "fact":
        issues.append(_issue("error", "BAD_TYPE", fid,
                             f"type must be 'fact' (got {t!r})"))
    # Layer 1 + 1b mandatory — one code per field so drift reports are specific
    FIELD_CODES = {
        "id": "MISSING_ID", "title": "MISSING_TITLE", "status": "MISSING_STATUS",
        "created": "MISSING_CREATED", "last_reviewed": "MISSING_LAST_REVIEWED",
        "claim_id": "MISSING_CLAIM_ID", "boundary_type": "MISSING_BOUNDARY_TYPE",
        "promotion_gate": "MISSING_PROMOTION_GATE", "provenance": "MISSING_PROVENANCE",
        "source": "MISSING_SOURCE", "confidence": "MISSING_CONFIDENCE",
    }
    # issue 803: the web lane slims the mandatory set to the ~6
    # load-bearing fields (type stays through the BAD_TYPE structural
    # check above — file identity, not schema ceremony); every other
    # field may still be WRITTEN, it is just not mandatory.
    mandatory = (set(FIELD_CODES) if lane != "web"
                 else set(WEB_MANDATORY_FIELDS) - {"type"})
    for f, code in FIELD_CODES.items():
        if f not in fm and f in mandatory:
            issues.append(_issue("error", code, fid, f"missing mandatory field {f}"))
    # Layer 2 — omitted only for OPEN/DEFERRED (matrix default)
    if fm.get("status") in ("OPEN", "DEFERRED"):
        issues[:] = [i for i in issues if not (i[0] == "error" and i[1] in ("MISSING_SOURCE", "MISSING_CONFIDENCE"))]
    # kunglao extension layer (lint-notes.py parity: claim/reproduce/expected/verified)
    # — web lane omits it (the certification face carries the replayable
    # instruction; the frontmatter ceremony is not load-bearing there)
    for f in (EXTENSION_FIELDS if lane != "web" else ()):
        if f not in fm:
            issues.append(_issue("error", "MISSING_EXTENSION_FIELD", fid,
                                 f"kunglao extension layer requires {f}"))
    fid_raw = str(fm.get("id", ""))
    if fm.get("id") and not fid_raw.startswith("F"):
        issues.append(_issue("error", "BAD_FACT_ID", fid, f"id must start with 'F' (got {fid_raw!r})"))
    elif fm.get("id") and not ID_RE.fullmatch(fid_raw):
        issues.append(_issue("error", "BAD_ID_NO_SLUG", fid,
                             f"id must be <FNNN>-<slug> (got {fid_raw!r})"))
    st = fm.get("status")
    if st is not None and st not in VALID_STATUS:
        issues.append(_issue("error", "BAD_STATUS", fid,
                             f"status {st!r} not in {sorted(VALID_STATUS)} — the maker vocabulary is VERIFIED / INFERRED / NEGATIVE / REFUTED / OPEN / DEFERRED; "
                             "PROVEN (+ confidence_band: PROVEN-FULL) is the verifier-side post-verification shape; workflow states (PARTIALLY-VERIFIED/STAMP) belong to claim-register, not frontmatter (see references/schemas/state-mapping.md)"))
    for date_field in ("created", "last_reviewed"):
        dv = fm.get(date_field)
        if dv is None:
            continue
        if isinstance(dv, datetime.date):
            dv = dv.isoformat()
        dv = str(dv)
        if not DATE_RE.fullmatch(dv):
            issues.append(_issue("error", "BAD_DATE", fid,
                                 f"{date_field} must be ISO-8601 YYYY-MM-DD (got {dv!r})"))
    created = str(fm.get("created", ""))
    reviewed = str(fm.get("last_reviewed", ""))
    if DATE_RE.fullmatch(created) and DATE_RE.fullmatch(reviewed):
        if reviewed < created:
            issues.append(_issue("error", "BACKDATED", fid,
                                 f"last_reviewed {reviewed} precedes created {created} — never backdate"))
        else:
            days = (datetime.date.today() - datetime.date.fromisoformat(reviewed)).days
            if days > STALENESS_WARN_DAYS:
                issues.append(_issue("warning", "STALE_LAST_REVIEWED", fid,
                                     f"last_reviewed is {days} days old (>{STALENESS_WARN_DAYS})"))
    src = fm.get("source")
    valid_source = VALID_SOURCE | (web_source_values()
                                   if lane == "web" else frozenset())
    if src is not None and src not in valid_source:
        issues.append(_issue("error", "BAD_SOURCE_ENUM", fid,
                             f"source {src!r} not in {sorted(valid_source)}"))
    ec = fm.get("evidence_class")
    if ec is not None and str(ec) not in VALID_EVIDENCE_CLASSES:
        issues.append(_issue("error", "BAD_EVIDENCE_CLASS", fid,
                             f"evidence_class {ec!r} not in "
                             f"{sorted(VALID_EVIDENCE_CLASSES)} — an "
                             f"undeclared class reads as triage at the "
                             f"claim gate, so a typo silently weakens "
                             f"the fact"))
    conf = fm.get("confidence")
    if conf is not None and conf not in VALID_CONFIDENCE:
        issues.append(_issue("error", "BAD_CONFIDENCE", fid,
                             f"confidence {conf!r} not in {sorted(VALID_CONFIDENCE)}"))
    # status × source × confidence matrix
    if st in LEGAL_COMBOS and src and conf:
        legal_src, legal_conf = LEGAL_COMBOS[st]
        if lane == "web":
            legal_src = legal_src | web_source_values()
        if src not in legal_src:
            issues.append(_issue("error", "ILLEGAL_SOURCE_FOR_STATUS", fid,
                                 f"status={st} does not allow source={src!r}"))
        if conf not in legal_conf:
            issues.append(_issue("error", "ILLEGAL_CONFIDENCE_FOR_STATUS", fid,
                                 f"status={st} does not allow confidence={conf!r}"))
    cid = fm.get("claim_id")
    if cid is not None and not CLAIM_ID_RE.fullmatch(str(cid)):
        issues.append(_issue("error", "BAD_CLAIM_ID", fid,
                             f"claim_id must match C-NNN (got {cid!r})"))
    bt = fm.get("boundary_type")
    if bt is not None and bt not in VALID_BOUNDARY_TYPE:
        issues.append(_issue("error", "BAD_BOUNDARY_TYPE", fid,
                             f"boundary_type {bt!r} not in {sorted(VALID_BOUNDARY_TYPE)}"))
    gate = fm.get("promotion_gate")
    gate_text = str(gate).strip() if gate is not None else ""
    if bt in OPEN_BOUNDARY_TYPES and not gate_text:
        issues.append(_issue("error", "EMPTY_PROMOTION_GATE", fid,
                             f"boundary_type={bt!r} requires a non-empty promotion_gate "
                             "(the promotion condition, NOT a verification command)"))
    if bt in EMPTY_GATE_TYPES and gate_text:
        issues.append(_issue("error", "NONEMPTY_PROMOTION_GATE", fid,
                             f"boundary_type={bt!r} requires an empty promotion_gate (got {gate!r})"))
    if bt == "pure_negative" and st != "NEGATIVE":
        issues.append(_issue("warning", "PURE_NEG_STATUS", fid,
                             f"boundary_type=pure_negative usually pairs with status=NEGATIVE (got {st!r})"))
    # confidence_zh 5-verb consistency
    czh = fm.get("confidence_zh")
    if czh is not None and czh not in VALID_CONFIDENCE_ZH:
        issues.append(_issue("error", "BAD_CONFIDENCE_ZH", fid,
                             f"confidence_zh {czh!r} not in {sorted(VALID_CONFIDENCE_ZH)}"))
    elif czh is not None:
        for verb, confs, statuses, *rest in CONFIDENCE_ZH_RULES:
            if czh == verb:
                srcs = rest[0] if rest else None
                if conf not in confs or st not in statuses or (srcs and src not in srcs):
                    issues.append(_issue("error", "CONFIDENCE_ZH_MISMATCH", fid,
                                         f"confidence_zh={czh!r} requires confidence in {sorted(confs)}, "
                                         f"status in {sorted(statuses)}"
                                         + (f", source in {sorted(srcs)}" if srcs else "")
                                         + f" (got conf={conf!r} status={st!r} source={src!r})"))
    if bt == "pure_negative" and czh and czh != "不支持":
        issues.append(_issue("error", "PURE_NEG_CONFIDENCE", fid,
                             f"boundary_type=pure_negative requires confidence_zh='不支持' (got {czh!r})"))
    # provenance (web lane: optional — not in the #803 slim mandatory
    # set; when present it is still validated by the branch below)
    prov = fm.get("provenance")
    if not prov and lane != "web":
        issues.append(_issue("error", "MISSING_PROVENANCE", fid,
                             "provenance must be a non-empty list — every artifact the fact depends on"))
    elif isinstance(prov, list):
        for j, p in enumerate(prov):
            if not isinstance(p, dict) or "role" not in p:
                issues.append(_issue("error", "BAD_PROVENANCE", fid,
                                     f"provenance[{j}] must be a dict with a 'role' key"))
                continue
            role = str(p.get("role", ""))
            if role not in VALID_PROVENANCE_ROLES:
                issues.append(_issue("warning", "UNKNOWN_PROVENANCE_ROLE", fid,
                                     f"provenance[{j}].role={role!r} not in {sorted(VALID_PROVENANCE_ROLES)}"))
            if not any(k in p for k in ("path", "url", "bytes")):
                issues.append(_issue("error", "BAD_PROVENANCE", fid,
                                     f"provenance[{j}] needs path/url/bytes"))
            sha = str(p.get("content_sha256", ""))
            if not sha:
                issues.append(_issue("error", "PROVENANCE_NO_CONTENT_SHA256", fid,
                                     f"provenance[{j}] ({role}) missing content_sha256 — "
                                     "required for byte-exact verifier replay (ICD-203 #1)"))
            elif not SHA256_RE.fullmatch(sha):
                issues.append(_issue("error", "BAD_CONTENT_SHA256", fid,
                                     f"provenance[{j}] content_sha256 {sha!r} is not a 64-hex sha256"))
            cred = str(p.get("credibility", ""))
            if not cred:
                issues.append(_issue("error", "PROVENANCE_NO_CREDIBILITY", fid,
                                     f"provenance[{j}] ({role}) missing credibility — "
                                     "Admiralty A1-F6 source rating required (ICD-203 #1)"))
            elif not CREDIBILITY_RE.fullmatch(cred):
                issues.append(_issue("error", "BAD_CREDIBILITY", fid,
                                     f"provenance[{j}] credibility {cred!r} must match [A-F][1-6] "
                                     "(Admiralty source-reliability × information-credibility)"))
            if role == "recompute_script" and "path" in p and not str(p["path"]).startswith("tools/"):
                issues.append(_issue("warning", "RECOMPUTE_NOT_UNDER_TOOLS", fid,
                                     f"provenance[{j}] recompute_script path {p['path']!r} — "
                                     "kunglao keeps verify scripts under runs/ (documented deviation)"))
    elif prov is not None:
        issues.append(_issue("error", "BAD_PROVENANCE", fid,
                             "provenance must be a list of {role, path, content_sha256, credibility} dicts"))
    # code-source visibility (mirrors lint-notes.py NO_CODE_SOURCE)
    if src in CODE_SOURCE_VALUES:
        has_excerpt = "## Code excerpt" in body or "## code excerpt" in body.lower()
        has_prov_c = any(isinstance(p, dict) and p.get("role") == "decompiled_c"
                         for p in (prov if isinstance(prov, list) else []))
        if not has_excerpt and not has_prov_c:
            issues.append(_issue("error", "NO_CODE_SOURCE", fid,
                                 f"source={src!r} needs a '## Code excerpt' body section or a "
                                 "decompiled_c provenance entry — verifier cannot reproduce"))
    # verify_status (verifier gate layer)
    vs = fm.get("verify_status")
    if vs is not None and vs not in VALID_VERIFY_STATUS:
        issues.append(_issue("error", "BAD_VERIFY_STATUS", fid,
                             f"verify_status={vs!r} not in {sorted(VALID_VERIFY_STATUS)}"))
    if vs is None:
        issues.append(_issue("warning", "VERIFY_STATUS_ABSENT", fid,
                             "verify_status missing — two-layer mapping prefers an explicit verifier gate"))
    elif st in WORKFLOW_TO_GATE and vs not in WORKFLOW_TO_GATE[st]:
        issues.append(_issue("warning", "VERIFY_STATUS_STATUS_DRIFT", fid,
                             f"status={st} expects verify_status in {sorted(WORKFLOW_TO_GATE[st])} "
                             f"(got {vs!r}) — see references/schemas/state-mapping.md"))
    # edges
    for d in (fm.get("depends_on") or []):
        if d not in fact_ids:
            issues.append(_issue("error", "MISSING_DEPENDENCY", fid,
                                 f"depends_on references {d!r} but no such fact id"))
    # alternatives (ICD-203 #4 ACH trace)
    alts = fm.get("alternatives")
    if alts is not None:
        if not isinstance(alts, list) or not all(
                isinstance(a, dict) and a.get("hypothesis") and a.get("rejected_because")
                for a in alts):
            issues.append(_issue("error", "BAD_ALTERNATIVES", fid,
                                 "alternatives must be a list of {hypothesis, rejected_because} dicts"))
    # issue 250: fact assumptions — the semantic-refutation anchors. Shape is
    # error-checked; an entry without 'topic=polarity' can never be
    # invalidated, so it warns (the premise is untrackable as written).
    asm = fm.get("assumptions")
    if asm is not None:
        if not isinstance(asm, list) or not all(
                isinstance(a, str) and a.strip() for a in asm):
            issues.append(_issue("error", "BAD_ASSUMPTIONS", fid,
                                 "assumptions must be a list of non-empty "
                                 "'<topic>=<polarity>' strings "
                                 "(issue #250)"))
        else:
            for entry in asm:
                if "=" not in entry:
                    issues.append(_issue("warning", "ASSUMPTION_UNKEYED", fid,
                                         f"assumption {entry!r} has no "
                                         "'<topic>=<polarity>' form — it can "
                                         "never be semantically invalidated "
                                         "(issue #250)"))
    # per-fact hypothesis fields: the counter-hypothesis / not-yet-confirmed
    # note and the next runnable experiment. Optional — absent is the common
    # case. Present, each must be a non-empty string: an empty or non-string
    # value can neither be cited by a red-team pass nor consumed verbatim by
    # the dispatch face, so it is a broken shape, not a sparse one.
    for probe_field, probe_code in (("uncertainty", "BAD_UNCERTAINTY"),
                                    ("next_probe", "BAD_NEXT_PROBE")):
        pv = fm.get(probe_field)
        if pv is None:
            continue
        if not isinstance(pv, str) or not pv.strip():
            issues.append(_issue("error", probe_code, fid,
                                 f"{probe_field} must be a non-empty string "
                                 f"when present (got {pv!r})"))
    # issue 250: observation-vs-world wording — an observational-source fact
    # whose title asserts a world-existential needs a tool-scope qualifier.
    title = str(fm.get("title") or "")
    observational = OBSERVATIONAL_SOURCES | (web_source_values()
                                             if lane == "web"
                                             else frozenset())
    if src in observational and title:
        if WORLD_EXISTENTIAL_RE.search(title) and not TOOL_SCOPE_RE.search(title):
            issues.append(_issue("error", "OBSERVATION_WORLD_BLUR", fid,
                                 f"title {title!r} asserts a world claim on "
                                 "an observational source without a tool-"
                                 "scope qualifier — state the tool scope "
                                 "('xref: no callers', 'found by static "
                                 "analysis') instead of world truth "
                                 "('no callers exist') (issue #250)"))
    # L-3 (#532): unknown frontmatter key — warn, never error (schema growth
    # must not hard-block a write; it must be SEEN and curated instead).
    for key in fm:
        if str(key) not in KNOWN_FRONTMATTER_KEYS:
            issues.append(_issue("warning", "UNKNOWN_KEY", fid,
                                 f"unknown frontmatter key {key!r} — not in the "
                                 f"#532 known-key table (schema drift or typo)"))
    # L-4 (#532): the body '## Status' line is a reader-facing mirror of the
    # frontmatter status — the 2026-08-20 dump carried INFERRED up top and
    # PROVEN in the body. Reconcile both spellings before the write lands.
    m = BODY_STATUS_RE.search(body or "")
    if m and str(fm.get("status") or "").upper() != m.group(1).upper():
        issues.append(_issue("error", "STATUS_MISMATCH", fid,
                             f"body '## Status' says {m.group(1)!r} but "
                             f"frontmatter status is {fm.get('status')!r} (L-4)"))
    return issues


def lint_workspace(ws: Path):
    """Lint every fact in <ws>/facts/ + fact-reference cross-links in notes/.

    Returns (errors, warnings); each item = (severity, code, message)."""
    facts_dir = ws / "facts"
    errors: list = []
    warnings: list = []
    lane = workspace_lane(ws)
    if not facts_dir.is_dir():
        return [("error", "NO_FACTS_DIR", f"{facts_dir} not a directory")], []
    fact_ids: set = set()
    parsed: dict = {}
    no_fm_files: list = []
    for p in sorted(facts_dir.glob("F*.md")):
        if p.name == "_INDEX.md" or not p.name.upper().startswith("F"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        fm, body, perr = parse_frontmatter(text)
        if perr == "no-frontmatter":
            errors.append(("error", "NO_FRONTMATTER",
                           f"{p.name}: fact has no YAML frontmatter fence — cannot validate"))
            # L-7 (#532): NO_FRONTMATTER no longer skips the whole file. The
            # body still gets the body-side checks (L-4 status mirror, code
            # visibility) via a synthetic empty-frontmatter pass — a body
            # claiming PROVEN with no frontmatter has more than one defect.
            no_fm_files.append((p, body))
            continue
        if perr == "yaml-unparseable":
            # #863 conflict ruling: yaml.YAMLError is a HARD lint error even
            # when the tolerant kv fallback yielded a parse. The tolerant
            # parse stays available to the runtime gate (bash_fact_guard's
            # hand-edit read); the lint never silently passes broken YAML.
            errors.append(("error", "UNPARSEABLE_FRONTMATTER",
                           f"{p.name}: frontmatter unparseable (YAML error — "
                           "fix the fence block by hand)"))
            continue
        if perr and not fm:
            errors.append(("error", "UNPARSEABLE_FRONTMATTER",
                           f"{p.name}: frontmatter unparseable"))
            continue
        fid = str(fm.get("id") or "")
        if fid and fid in fact_ids:
            errors.append(("error", "DUPLICATE_ID", f"{p.name}: duplicate fact id {fid!r}"))
        if fid:
            fact_ids.add(fid)
        parsed[p] = (fm, body, perr)
    for p, (fm, body, _perr) in sorted(parsed.items()):
        fid = str(fm.get("id") or "")
        for sev, code, msg in lint_fact(fid or p.stem, fm, fact_ids, body,
                                        lane=lane):
            if sev == "error":
                errors.append((sev, code, f"{p.name}: {msg}"))
            else:
                warnings.append((sev, code, f"{p.name}: {msg}"))
    # L-7 (#532): body-only pass for no-frontmatter facts — the body checks
    # that do not depend on frontmatter (currently the L-4 mirror against an
    # empty frontmatter = guaranteed mismatch when the body claims a status).
    for p, body in no_fm_files:
        fm = {"id": p.stem}
        for sev, code, msg in lint_fact(p.stem, fm, fact_ids, body):
            if sev == "error" and code != "STATUS_MISMATCH":
                continue  # MISSING_* / BAD_TYPE noise: frontmatter is KNOWN absent
            if sev == "error":
                errors.append((sev, code, f"{p.name}: {msg}"))
    # L-1 (#532): every claim reference (singular AND plural fields) must
    # point at a claim that exists in claim-register.yaml. No register →
    # warning, never a fact-side error (pre-init / partial scaffold).
    known_claims, register_found = read_register_claim_ids(ws)
    if not register_found:
        warnings.append(("warn", "NO_REGISTER",
                         "claim-register.yaml missing/unparseable — claim "
                         "existence (L-1) not checked"))
    for p, (fm, _body, _perr) in sorted(parsed.items()):
        for ref in collect_claim_refs(fm):
            if not CLAIM_ID_RE.match(ref):
                errors.append(("error", "BAD_CLAIM_ID",
                               f"{p.name}: claim reference {ref!r} is not a C-NNN id"))
            elif register_found and ref not in known_claims:
                errors.append(("error", "GHOST_CLAIM",
                               f"{p.name}: cites claim {ref!r} which is absent "
                               f"from claim-register.yaml (L-1)"))
    # Issue 648: creator provenance — WARN (never error) when a fact lacks
    # `creator` while its claim carries dispatch anchors. The anchors prove
    # dispatches happened, so the round-credit ladder (issue 379) has no per-dispatch
    # link to this fact and degrades to the trace_id fallback (mission-level
    # attribution). Facts are write-guarded carriers — the lint never
    # backfills an existing fact; the warning is the creation-time contract's
    # enforcement face (and CI visibility into a workspace-wide gap).
    anchor_seen: dict[str, bool] = {}
    for p, (fm, _body, _perr) in sorted(parsed.items()):
        if str(fm.get("creator") or "").strip():
            continue
        for ref in collect_claim_refs(fm):
            if not CLAIM_ID_RE.match(ref):
                continue
            if ref not in anchor_seen:
                anchor_seen[ref] = claim_has_dispatch_anchor(ws, ref)
            if anchor_seen[ref]:
                warnings.append((
                    "warn", "MISSING_CREATOR",
                    f"{p.name}: fact lacks `creator` while claim {ref} has "
                    f"dispatch anchors (runs/.dispatch-anchor-"
                    f"{ref.replace('-', '')}.jsonl) — write "
                    f"`creator: {ref}` at creation so round-credit can "
                    f"attribute this fact to its dispatch (issue #648)"))
                break
    # L-2/W-4 (#532): facts/_INDEX.md rows share one definition with the
    # writer (update_index → tools/_lib/index_schema.py).
    for sev, code, msg in lint_index(facts_dir / "_INDEX.md"):
        (errors if sev == "error" else warnings).append((sev, code, msg))
    # 1-F4: row ↔ frontmatter status agreement — the promotion-
    # scoped sync never covers the PARTIAL/verify_status edge, so any
    # other transition leaves the row behind (WARNING: drift is
    # visibility; the register stays authoritative).
    for sev, code, msg in _index_status_divergence(parsed,
                                                   facts_dir / "_INDEX.md"):
        (errors if sev == "error" else warnings).append((sev, code, msg))
    # notes' fact references must point at existing (slugged) fact ids
    notes_dir = ws / "notes"
    if notes_dir.is_dir():
        for p in sorted(notes_dir.glob("*.md")):
            text = p.read_text(encoding="utf-8", errors="replace")
            fm, _body, _perr = parse_frontmatter(text)
            for f in (fm.get("facts_used") or []):
                if f not in fact_ids:
                    errors.append(("error", "MISSING_FACT",
                                   f"notes/{p.name}: facts_used references {f!r} but no such fact id"))
            for d in (fm.get("depends_on") or []):
                if d not in fact_ids:
                    errors.append(("error", "MISSING_DEPENDENCY",
                                   f"notes/{p.name}: depends_on references {d!r} but no such fact id"))
            # L-6 (#532): a note carrying fact-shaped semantics is a carrier
            # mix-up. Warning only — the shape is suspicious, not provably
            # wrong. The trigger keys are the fact VERDICT vocabulary
            # (credibility / verify_status / verified_by_run); a note with
            # plain id+status frontmatter (the legal convergence-note shape,
            # e.g. test_icd203's 01-sample-identity) does not trip.
            mixed = {k for k in ("credibility", "verify_status",
                                 "verifier_sign_off", "verified_by_run")
                     if k in (fm or {})}
            if len(mixed) >= 2:
                warnings.append(("warn", "NOTE_SEMANTIC_MIX",
                                 f"notes/{p.name}: carries fact-shaped keys "
                                 f"{sorted(mixed)} — notes are prose, facts are "
                                 f"facts/ (L-6)"))
    return errors, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(description="lint kunglao facts against the aligned schema")
    ap.add_argument("ws", type=Path, help="workspace root (contains facts/)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    errors, warnings = lint_workspace(args.ws)
    if args.json:
        # #536: active_schema_rev rides the machine output for drift detection
        print(json.dumps({"active_schema_rev": ACTIVE_SCHEMA_REV,
                          "errors": errors, "warnings": warnings},
                         ensure_ascii=False, indent=2))
    else:
        for sev, code, msg in errors:
            print(f"  ERR   [{code}]  {msg}")
        for sev, code, msg in warnings:
            print(f"  warn  [{code}]  {msg}")
        print()
        # #536: schema pin line — human output carries it too
        print(f"active_schema_rev: {ACTIVE_SCHEMA_REV}")
        print(f"Summary: {len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
