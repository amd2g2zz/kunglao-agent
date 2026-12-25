#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""difficulty_calibration.py — #15 sample difficulty calibration (easy/medium/hard/max).

Calibrates sample difficulty from SAMPLE-INTRINSIC observable factors only
(owner ruling on #15): features are composed from scanner outputs that already
exist at prescan time — NO new scanning, NO external labels:

  evidence/die.json   (tools/static/die_probe.py): derived.detected_packer,
                      derived.section_table[].entropy, derived.high_entropy_sections,
                      derived.language / compiler_version / compiler_string,
                      resources (VERSION_INFO / ICON / MANIFEST)
  evidence/apkid.json (scripts/apkid_scanner.py): summary.packer / obfuscator /
                      anti_debug / anti_vm, findings[].matched_files (native libs)

Difficulty is an OPEN-LOOP INPUT for #16: the tier must be machine-readable and
the schema stable. #16 consumes evidence/difficulty.json or the ``difficulty:``
key mounted in task_spec.yaml; this module never acts on the tier itself.

Evidence-gap contract: missing/unusable scanner evidence defaults to tier
``easy`` + an explicit ``evidence_gap`` factor. Absence is NEVER scored as
difficulty — a source that did not report contributes 0 and the gap is
documented in ``notes`` (conservatism by construction: with die-only evidence
the achievable ceiling is the die weight mass, 0.62, so a die-only sample can
reach ``hard`` but never ``max``).

Experiment first (plan PASS bar, issue #15): the feature set + weights below
were validated for tier separation over a synthetic 9-profile corpus
(tests/fixtures/difficulty_15/, harness tests/experiment_difficulty_15.py)
BEFORE locking the implementation. Measured result (weights v1, locked):

    profile                       intended  achieved  score
    c_tool_unpacked               easy      easy      0.0000
    go_cli_plain                  easy      easy      0.1000
    android_proguard_basic        medium    medium    0.1956
    go_stripped_medium            medium    medium    0.2150
    android_proguard_anti_medium  medium    medium    0.2872
    upx_windows_tool              hard      hard      0.4787
    android_obfuscator_anti       hard      hard      0.4978
    die_only_themida              hard      hard      0.5667
    android_max_hardened          max       max       0.8120

    -> 4-way separation clean (bands: easy <=0.10 | medium 0.1956-0.2872 |
       hard 0.4787-0.5667 | max 0.8120; thresholds 0.15/0.40/0.65 sit in the
       gaps). No 2-tier fallback needed; data maturity can open wider tiers
       without a schema change (tier is the only enum surface).

Weight rationale (derived from what separates, not hand-waved):
  packer_present 0.22 — strongest single predictor of analysis resistance
  (severity: vmprotect/themida-class 1.0, weak/unpackable packers 0.6);
  obfuscator_count 0.16 / anti_analysis 0.16 — each obfuscator/anti rule is an
  independent tool-family wall; entropy_max 0.14 + entropy_high_frac 0.10 —
  packed/encrypted payload visibility; resources_stripped 0.10 — surface
  reduction; native_libs 0.08 — second instruction set + ABI surface;
  compiler_unknown 0.04 — tie-breaker only (weak, kept out of MAX decisions).

MAX discovery rule (heuristic-first, ruling #3): MAX fires on MULTI-FRONT
resistance — (packer AND (anti-analysis OR obfuscator)) OR >=3 active factor
families — not on raw score alone, and never on attrition/mechanical loops.
Simple samples are never complexified: all-zero features stay easy regardless
of thresholds.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from kunglao_log import warn  # canonical fail-open tracer

try:  # single time source (#863 Family F) when scripts/ is on sys.path
    from harness_common import utc_now_z as _utc_now
except ImportError:  # CLI run outside the repo layout — keep the module usable
    def _utc_now() -> str:
        from datetime import datetime, timezone
        return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA = "difficulty-calibration/1"
EVIDENCE_FILES = ("die", "apkid")

# Tier thresholds — sit in the measured corpus gaps (see module docstring).
TIER_MEDIUM = 0.15
TIER_HARD = 0.40
TIER_MAX = 0.65

# Feature weights (sum 1.00) — locked by the #15 experiment (docstring).
WEIGHTS: dict[str, float] = {
    "packer_present": 0.22,
    "entropy_max": 0.14,
    "entropy_high_frac": 0.10,
    "resources_stripped": 0.10,
    "obfuscator_count": 0.16,
    "anti_analysis": 0.16,
    "native_libs": 0.08,
    "compiler_unknown": 0.04,
}

# Packer severity from the NAME the scanner reported (sample-intrinsic).
SEVERE_PACKERS = ("vmprotect", "themida")

# Factor families for the multi-front MAX discovery rule.
FAMILIES: dict[str, tuple[str, ...]] = {
    "packing": ("packer_present",),
    "obfuscation": ("obfuscator_count",),
    "anti_analysis": ("anti_analysis",),
    "surface_reduction": ("resources_stripped",),
}

# Per-lane factor maps: difficulty is lane-shaped, and a web
# task under the binary map is a dead all-zero "easy" forever (the 51job
# live evidence). The web map names the web resistance axes (captcha /
# anti-bot dynamics, auth/session complexity, pagination integrity,
# rate-limit pressure); its WEIGHTS are NOT locked — until a validated
# web corpus exists (the locked-weights experiment
# discipline), a web-lane factor
# report scores as unknown, never as an easy/hard tier (honest-null:
# absent or unvalidated extractors are never scored as difficulty).
WEB_FAMILIES: dict[str, tuple[str, ...]] = {
    "captcha_anti_bot": ("captcha_signal",),
    "auth_session": ("auth_complexity",),
    "pagination_integrity": ("pagination_gaps",),
    "rate_limit": ("rate_limit_pressure",),
}

# factor_set key -> the family map; selection is registry-sourced
# (lane_profile.factor_set) at the workspace face, unknown lane -> binary
# (today's behavior — fail-open).
FACTOR_SETS: dict[str, dict[str, tuple[str, ...]]] = {
    "binary": FAMILIES,
    "web": WEB_FAMILIES,
}
DEFAULT_FACTOR_SET = "binary"


class CalibrationMountError(Exception):
    """task_spec.yaml exists but is unparseable / not a mapping — fail-closed."""


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _die_usable(die: object) -> bool:
    """die.json counts as present only when at least one data block survived."""
    return (isinstance(die, dict)
            and bool(die.get("derived") or die.get("detects")
                     or die.get("records") or die.get("section_table")))


def _apkid_usable(apkid: object) -> bool:
    """apkid.json is present only on status ok (unavailable/error = absent)."""
    return isinstance(apkid, dict) and apkid.get("status") == "ok"


def _packer_severity(name: str) -> float:
    return 1.0 if any(sev in name.lower() for sev in SEVERE_PACKERS) else 0.6


def _die_entropy_max(die: dict) -> float:
    """Max section entropy; total_entropy fallback when no section table."""
    table = die.get("derived", {}).get("section_table") or die.get("section_table") or []
    entropies = [float(r.get("entropy") or 0.0) for r in table if isinstance(r, dict)]
    if not entropies and die.get("total_entropy") is not None:
        entropies = [float(die["total_entropy"] or 0.0)]
    return max(entropies) if entropies else 0.0


def _die_high_frac(die: dict) -> float:
    derived = die.get("derived", {})
    high = derived.get("high_entropy_sections") or die.get("high_entropy_sections") or []
    table = derived.get("section_table") or die.get("section_table") or []
    if table:
        return _clamp01(len(high) / max(1, len(table)))
    if high:
        return _clamp01(len(high) / 3.0)
    return 0.0


def _die_resources_stripped(die: dict) -> float:
    """0.0 when the binary still carries informative resources, else 1.0."""
    res = die.get("resources")
    if not isinstance(res, dict):
        return 1.0
    informative = (res.get("VERSION_INFO") or res.get("ICON")
                   or res.get("MANIFEST") or die.get("manifest"))
    return 0.0 if informative else 1.0


def _die_compiler_unknown(die: dict) -> float:
    derived = die.get("derived", {}) or {}
    if not derived.get("language"):
        return 1.0
    if not (derived.get("compiler_version") or derived.get("compiler_string")):
        return 0.5
    return 0.0


def _apkid_native_libs(apkid: dict) -> float:
    for finding in apkid.get("findings") or []:
        for path in finding.get("matched_files") or []:
            text = str(path)
            if text.endswith(".so") or text.startswith("lib/"):
                return 1.0
    return 0.0


def _summary_count(apkid: dict, *keys: str) -> int:
    summary = apkid.get("summary") or {}
    return sum(len(summary.get(k) or []) for k in keys)


def features_from_evidence(evidence: dict) -> dict:
    """Compose scanner outputs into normalized 0..1 difficulty factors.

    evidence: {"die": <die.json doc>|None, "apkid": <apkid.json doc>|None}.
    Returns {"coverage": {...}, "factors": {name: {score, source}}, "gaps": [...]}
    — only sources that actually reported contribute factors (pure function).
    """
    evidence = evidence if isinstance(evidence, dict) else {}
    die = evidence.get("die")
    apkid = evidence.get("apkid")
    die_ok, apkid_ok = _die_usable(die), _apkid_usable(apkid)

    factors: dict[str, dict] = {}
    gaps: list[str] = []

    if die_ok:
        derived = die.get("derived", {}) or {}
        die_packers = [str(derived.get("detected_packer") or "")]
        factors["packer_present"] = {
            "score": max((_packer_severity(p) for p in die_packers if p), default=0.0),
            "source": "die"}
        factors["entropy_max"] = {
            "score": _clamp01((_die_entropy_max(die) - 6.0) / 1.8), "source": "die"}
        factors["entropy_high_frac"] = {
            "score": _die_high_frac(die), "source": "die"}
        factors["resources_stripped"] = {
            "score": _die_resources_stripped(die), "source": "die"}
        factors["compiler_unknown"] = {
            "score": _die_compiler_unknown(die), "source": "die"}
    else:
        gaps.append("evidence/die.json absent or unusable — "
                    "entropy/resources/compiler factors not scored (stay 0)")

    if apkid_ok:
        apkid_factors: dict[str, tuple[float, str]] = {
            "obfuscator_count": (
                _clamp01(_summary_count(apkid, "obfuscator") / 2.0), "apkid"),
            "anti_analysis": (
                _clamp01(_summary_count(apkid, "anti_debug", "anti_vm") / 2.0),
                "apkid"),
            "native_libs": (_apkid_native_libs(apkid), "apkid"),
        }
        apkid_packers = (apkid.get("summary") or {}).get("packer") or []
        if apkid_packers:
            sev = max(_packer_severity(str(p)) for p in apkid_packers)
            if "packer_present" in factors:
                factors["packer_present"] = {
                    "score": max(factors["packer_present"]["score"], sev),
                    "source": "die+apkid"}
            else:
                factors["packer_present"] = {"score": sev, "source": "apkid"}
        for name, (score, source) in apkid_factors.items():
            factors[name] = {"score": score, "source": source}
    else:
        gaps.append("evidence/apkid.json absent or unusable (status not ok) — "
                    "obfuscator/anti-analysis/native factors not scored (stay 0)")

    return {"coverage": {"die": die_ok, "apkid": apkid_ok},
            "factors": factors, "gaps": gaps}


def _tier_from_score(score: float, multi_front: bool,
                     active_families: int, notes: list[str]) -> str:
    """Score-band tier with the multi-front discovery rule first
    (heuristic-first problem discovery, not score attrition)."""
    if multi_front or active_families >= 3:
        notes.append(
            f"MAX via multi-front discovery rule (packer+anti/obfuscator="
            f"{multi_front}, active families={active_families}) — "
            "heuristic-first problem discovery, not score attrition")
        return "max"
    if score >= TIER_MAX:
        return "max"
    if score >= TIER_HARD:
        return "hard"
    if score >= TIER_MEDIUM:
        return "medium"
    return "easy"


def calibrate(features: dict) -> dict:
    """features_from_evidence() output -> stable machine-readable verdict.

    Output schema (stable for the consumer): schema/tier/score/dominant_factor/
    factor_set/factors/families/coverage/notes. Pure + deterministic — no
    timestamps here (the CLI face adds generated_at at the file boundary
    only).
    """
    factors_in = features.get("factors") or {}
    coverage = features.get("coverage") or {"die": False, "apkid": False}
    gaps = features.get("gaps") or []
    factor_set = str(features.get("factor_set") or DEFAULT_FACTOR_SET)
    if factor_set not in FACTOR_SETS:
        factor_set = DEFAULT_FACTOR_SET  # unknown set: today's binary map
    family_map = FACTOR_SETS[factor_set]

    factors_out: dict[str, dict] = {}
    score = 0.0
    for name in sorted(factors_in):
        payload = factors_in[name]
        weight = WEIGHTS.get(name, 0.0)
        contribution = round(weight * float(payload.get("score", 0.0)), 4)
        score += contribution
        factors_out[name] = {"score": round(float(payload.get("score", 0.0)), 4),
                             "weight": weight,
                             "contribution": contribution,
                             "source": payload.get("source", "")}
    score = round(score, 4)

    def _fscore(name: str) -> float:
        return float(factors_in.get(name, {}).get("score", 0.0))

    families_out = {}
    for family in sorted(family_map):
        members = family_map[family]
        active = any(_fscore(member) >= 0.5 for member in members)
        top = max((_fscore(m) for m in members), default=0.0)
        families_out[family] = {"active": active, "score": round(top, 4)}
    active_families = sum(1 for f in families_out.values() if f["active"])

    notes: list[str] = list(gaps)
    packer = _fscore("packer_present")
    multi_front = packer >= 0.5 and (_fscore("anti_analysis") >= 0.5
                                     or _fscore("obfuscator_count") >= 0.5)

    if not factors_out and factor_set != "binary":
        # the design's panel amendment 2: a non-binary lane whose extractors
        # reported NOTHING calibrates as UNKNOWN — never easy (the dead
        # all-zero "easy" web task is exactly the defect this closes).
        tier = "unknown"
        notes.append(f"factor_set={factor_set} extractors reported nothing "
                     "— tier unknown (honest-null: absent extractors are "
                     "never scored as difficulty)")
        dominant = "evidence_gap"
        factors_out["evidence_gap"] = {
            "detail": "; ".join(notes), "score": 0.0, "weight": 0.0,
            "contribution": 0.0, "source": "none"}
    elif not factors_out:
        # matrix4c parity: the absence-gap rule's dark side — an
        # UNCHARACTERIZED sample defaulted to easy. Difficulty is an
        # open-loop INPUT: when the entry is a native binary but
        # no scanner produced evidence, the honest tier is unknown —
        # refusing to claim beats defaulting low. Non-native entries
        # keep the historic easy default (string/web material).
        native_entry = bool(features.get("native_entry"))
        if native_entry:
            tier = "unknown"
            notes.append("native entry with NO scanner evidence — tier "
                         "unknown (refusing to claim; the absence-gap "
                         "rule dark side, matrix4c field finding)")
        else:
            tier = "easy"
            notes.append("no scanner evidence reported — default tier easy; "
                         "absence is never scored as difficulty (the "
                         "historic gap rule)")
        dominant = "evidence_gap"
        factors_out["evidence_gap"] = {
            "detail": "; ".join(notes), "score": 0.0, "weight": 0.0,
            "contribution": 0.0, "source": "none"}
    else:
        tier = _tier_from_score(score, multi_front, active_families, notes)
        dominant = max(sorted(factors_out),
                       key=lambda k: factors_out[k]["contribution"])
        if factor_set != "binary":
            # no validated weight table exists for this factor set yet (the
            # locked-weights experiment discipline) — refusing to score
            # beats an easy-by-default fabrication under the binary weights
            tier = "unknown"
            notes.append(f"factor_set={factor_set} has no validated weight "
                         "table — refusing to score (tier unknown; lock the "
                         "weights by experiment first)")
        elif not (coverage.get("die") and coverage.get("apkid")):
            missing = [s for s in EVIDENCE_FILES if not coverage.get(s)]
            notes.append(f"partial evidence — scored from present sources only, "
                         f"missing: {', '.join(missing)} (ceiling capped by "
                         "absent weight mass; tier is conservative)")

    return {"schema": SCHEMA,
            "tier": tier,
            "score": score,
            "dominant_factor": dominant,
            "factor_set": factor_set,
            "factors": factors_out,
            "families": families_out,
            "coverage": {"die": bool(coverage.get("die")),
                         "apkid": bool(coverage.get("apkid"))},
            "thresholds": {"medium": TIER_MEDIUM, "hard": TIER_HARD,
                           "max": TIER_MAX},
            "notes": notes}


# ---------- workspace faces ----------

def _load_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def resolve_evidence_dir(path: Path) -> Path | None:
    """<ws>/evidence, an evidence dir itself, or None."""
    if (path / "evidence").is_dir():
        return path / "evidence"
    if path.is_dir() and any((path / f"{n}.json").is_file() for n in EVIDENCE_FILES):
        return path
    return None


def calibrate_workspace(ws: Path | str) -> dict:
    """Read <ws>/evidence/*.json (tolerant) -> calibrate() result. Never raises."""
    ev_dir = resolve_evidence_dir(Path(ws))
    evidence = {name: None for name in EVIDENCE_FILES}
    if ev_dir is not None:
        for name in EVIDENCE_FILES:
            evidence[name] = _load_json(ev_dir / f"{name}.json")
    features = features_from_evidence(evidence)
    # parity: the entry itself is evidence — a native sample (ELF magic
    # or an APK central directory listing lib/*.so) with NO scanner
    # output calibrates as unknown, never easy
    features["native_entry"] = _entry_looks_native(Path(ws))
    features["factor_set"] = _workspace_factor_set(Path(ws))
    return calibrate(features)


def _workspace_factor_set(ws: Path) -> str:
    """The lane profile's factor-set key for the workspace's declared
    lane; undeclared (bare/intake workspace) degrades quietly to the
    default set — the LOUD lane refusal belongs to the faces that own
    the lane contract (init intake, dispatch gate); a declared-but-
    unknown value is a contract problem and stays loud."""
    lane = None
    try:
        spec_path = Path(ws) / "task_spec.yaml"
        if spec_path.is_file():
            spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
            if isinstance(spec, dict):
                lane = spec.get("lane")
        if not (isinstance(lane, str) and lane.strip()):
            import lane_spec
            declared = lane_spec.declared(Path(ws))
            lane = declared if isinstance(declared, str) else None
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError, RecursionError) as exc:
        # unreadable contract: legacy default (narrowed: the yaml spec read
        # + the lane_spec import/read faces)
        warn("workspace_factor_set", f"{type(exc).__name__}: {exc}")
        lane = None
    if lane is None:
        # undeclared: quiet default — no WARN (the token-zero read face;
        # an unknown DECLARED value takes the loud path below)
        return DEFAULT_FACTOR_SET
    try:
        import lane_profile
        return lane_profile.factor_set(lane)
    except (ImportError, KeyError, ValueError) as exc:
        # registry unreadable OR the declared lane refused (rc7 s0c: an
        # unknown DECLARED lane value is a loud ValueError, never a
        # silent binary map)
        warn("workspace_factor_set", f"{type(exc).__name__}: {exc}")
        return DEFAULT_FACTOR_SET


def _entry_looks_native(ws: Path) -> bool:
    """True when any sample under bins/ is an ELF or an APK carrying
    native libs (the same central-directory read _probe_native_so
    uses, kept local to avoid a toolchain import cycle)."""
    import zipfile
    bins = ws / "bins"
    if not bins.is_dir():
        return False
    for p in sorted(bins.iterdir()):
        if not p.is_file():
            continue
        try:
            head = p.open("rb").read(4)
        except OSError:
            continue
        if head == b"\x7fELF":
            return True
        if head[:2] == b"PK" and p.suffix.lower() in (".apk", ".zip", ""):
            try:
                with zipfile.ZipFile(p) as z:
                    if any(n.startswith("lib/") and n.endswith(".so")
                           for n in z.namelist()):
                        return True
            except (OSError, zipfile.BadZipFile):
                continue
    return False


def mount(ws: Path | str, result: dict, *, mount_spec: bool = True) -> Path:
    """Write evidence/difficulty.json (+ merge ``difficulty:`` into
    task_spec.yaml when present and ``mount_spec``, preserving user keys —
    intake_promise shape).

    #104: the CLI merge is opt-in (--mount); a bare invocation writes only
    evidence/difficulty.json. Callers that own the mount decision (init)
    keep the default mount_spec=True.

    task_spec absent -> evidence/difficulty.json is the only surface (rc ok);
    task_spec unparseable -> CalibrationMountError (fail-closed, no silent drop).
    """
    ws = Path(ws)
    ev_dir = ws / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    doc = _boundary_doc(result)
    out = ev_dir / "difficulty.json"
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")

    spec_path = ws / "task_spec.yaml"
    if mount_spec and spec_path.exists():
        try:
            spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise CalibrationMountError(
                f"task_spec.yaml unparseable: {exc}") from exc
        if not isinstance(spec, dict):
            raise CalibrationMountError(
                f"task_spec.yaml must be a YAML mapping, got {type(spec).__name__}")
        spec["difficulty"] = doc
        spec_path.write_text(
            yaml.safe_dump(spec, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="#15: calibrate sample difficulty from scanner evidence "
                    "(writes evidence/difficulty.json)")
    ap.add_argument("path", type=Path,
                    help="workspace root or evidence directory")
    ap.add_argument("--json", action="store_true", help="print the result JSON")
    ap.add_argument("--mount", action="store_true",
                    help="also merge the difficulty block into task_spec.yaml")
    args = ap.parse_args(argv)

    ws = args.path
    result = calibrate_workspace(ws)
    try:
        # #104: the task_spec merge is gated behind --mount — a bare run
        # writes evidence/difficulty.json only and says so.
        out_path = mount(ws, result, mount_spec=args.mount)
    except CalibrationMountError as exc:
        print(f"difficulty-calibration: ERROR {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(_boundary_doc(result), ensure_ascii=False, indent=2))
    else:
        print(f"difficulty-calibration: tier={result['tier']} "
              f"score={result['score']} dominant={result['dominant_factor']} "
              f"wrote {out_path}"
              + (" + task_spec.yaml difficulty key" if args.mount else
                 " (task_spec.yaml NOT merged — pass --mount)"))
    return 0


def _boundary_doc(result: dict) -> dict:
    """CLI/file payload = pure result + generated_at (boundary only, never in
    the pure core — keeps calibrate() deterministic byte-for-byte)."""
    doc = dict(result)
    doc["generated_at"] = _utc_now()
    return doc


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
