#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""method_families.py — the #432 method-family vocabulary owner.

Loads scripts/method_families.yaml (the CLOSED registry), validates
dispatch envelope declarations against it (fail-closed), quarantines
other(<one-line>) escapes, re-indexes usage into (family, cell) counts
for Q(state signature, method family), and computes the vocabulary
health signals rendered at the existing Q/report face
(experience_triples.q_report).

## Faces

  registry      load_registry() / registered_tokens() — the closed set
  overlay       load_discovered() / the ws-aware registered_tokens() —
                a workspace's runs/discovered-families.yaml merges into
                the CANDIDATE ENUMERATION set only (the discovery layer's
                admitted arms ride it); the repo registry bytes are never
                touched, and without a workspace the set is exactly the
                closed one
  validation    declared_value() + validate_method_family() — the ONE
                gate chokepoint (hooks/worker_budget_sinks.pre_check)
                imports these; dispatch_gate.py stays family-free
  health        the vocabulary health signals (never_fills / dominance)
                triage() reports frequencies + promotion candidates and
                NEVER auto-promotes (promotion is a reviewed registry
                diff with a new derivation-doc row)
  usage         the dispatch observation row IS the usage record (the
                #804 usage merge closed the side-ledger write)
                (rlvr.q_cells — the #804 usage merge: the former
                method-family usage side-ledger is retired into the
                consolidated experience family, a projection read only,
                never a scan target); the
                unified-log dispatch row carries method_family=<token>
                so legacy logs replay-re-index
  re-index      reindex(root) — scan a campaign/workspaces root for
                consolidated experience dispatch rows + unified-log
                dispatch rows; rows without a family count as
                unattributed (honest gap, never fabricated)
  health        family_health(ws) — never-fills / dominates-all /
                other>20%-persistent from (family, cell) usage

## Q-key policy (registry header, repeated here for importers)

A method family names the APPROACH, never the tool chain; it is the Q
key's action half, the tool chain is a rider. Cell keys are claim ids
today; W2 re-keys cells to state_signature hashes (state_signature.py
stays untouched by #432 — this module never imports it, keeping the
issue-396 freeze direction clean).

## CLI

  python scripts/method_families.py --validate <token>
  python scripts/method_families.py --triage <workspace>
  python scripts/method_families.py --reindex <root>
  python scripts/method_families.py --health <workspace>
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from kunglao_log import warn
from collections import Counter
from pathlib import Path

import yaml

SCHEMA = "method-families/1"
REGISTRY_PATH = Path(__file__).resolve().parent / "method_families.yaml"

QUARANTINE_SCHEMA = "method-family-quarantine/1"
QUARANTINE_REL = "runs/method-family-quarantine.jsonl"

# the workspace-local discovery overlay (producer: rlvr/expansion.py —
# this module only READS it; the repo registry stays closed)
DISCOVERED_SCHEMA = "discovered-families/1"
DISCOVERED_REL = "runs/discovered-families.yaml"

TOKEN_RE = re.compile(r"^[a-z][a-z0-9-]{2,39}$")

# health policy constants (documented, not fitted)
DOMINANCE_THRESHOLD = 0.8  # one family's share of attributed rows
DOMINANCE_MIN_ROWS = 5     # below this the share is noise, not monoculture


class RegistryError(Exception):
    """The registry is missing/malformed — the validator cannot see."""


_REGISTRY_CACHE: dict | None = None


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------

def load_registry() -> dict:
    """Parse the closed registry (cached). Raises RegistryError on a
    missing/malformed file — callers translate that into fail-closed
    behavior, never a silent open."""
    global _REGISTRY_CACHE
    if _REGISTRY_CACHE is not None:
        return _REGISTRY_CACHE
    if not REGISTRY_PATH.is_file():
        raise RegistryError(f"registry missing: {REGISTRY_PATH}")
    try:
        data = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"registry unreadable: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise RegistryError(f"registry schema != {SCHEMA}")
    fams = data.get("families")
    if not isinstance(fams, list) or not fams:
        raise RegistryError("registry has no families")
    for f in fams:
        if not isinstance(f, dict) or not isinstance(f.get("token"), str) \
                or not TOKEN_RE.fullmatch(f["token"]):
            raise RegistryError(f"malformed family entry: {f!r:.120}")
    tokens = [f["token"] for f in fams]
    if len(tokens) != len(set(tokens)):
        raise RegistryError("duplicate token in registry")
    _REGISTRY_CACHE = data
    return data


def registered_tokens(ws=None) -> frozenset[str]:
    """The candidate-enumeration vocabulary. No workspace (or a corrupt
    overlay) => exactly the closed repo registry; with one, the
    workspace's admitted discovery arms merge in (repo tokens win — the
    union cannot shadow a mined token)."""
    tokens = {f["token"] for f in load_registry()["families"]}
    if ws is not None:
        tokens.update(str(r["token"]) for r in load_discovered(ws))
    return frozenset(tokens)


def load_discovered(ws) -> list[dict]:
    """Tolerant read of the workspace's discovery overlay. Returns only
    well-formed rows ({token, receipt} with a grammar-valid token);
    absence, corruption, or a schema mismatch read as EMPTY — the set
    behind it stays closed, never half-open."""
    if ws is None:
        return []
    path = Path(ws) / DISCOVERED_REL
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        warn("method_family_overlay",
             f"unreadable ({type(exc).__name__}: {exc}) — vocabulary "
             "stays closed")
        return []
    if not isinstance(data, dict) or data.get("schema") != DISCOVERED_SCHEMA:
        warn("method_family_overlay",
             f"schema mismatch — expected {DISCOVERED_SCHEMA}; vocabulary "
             "stays closed")
        return []
    rows: list[dict] = []
    for f in data.get("families") or []:
        if not isinstance(f, dict) or not isinstance(f.get("token"), str) \
                or not TOKEN_RE.fullmatch(f["token"]) \
                or not str(f.get("receipt") or "").strip():
            continue
        rows.append(f)
    return rows


# ---------------------------------------------------------------------------
# validation (the ONE gate chokepoint imports these)
# ---------------------------------------------------------------------------

def declared_value(envelope_meta: dict | None,
                   prompt_text: str = "") -> str | None:
    """The declared method family: the v1 envelope field is the ONE
    declaration face. #804 de-compat (R3, with the usage-write closure):
    the v0 prose-marker fallback (``method-family:`` in the prompt text
    — a replay-only marker, retired in the recording face in wave-1) is
    RETIRED here too; keeping it would let a prose-declared ALLOW lose
    its family record (the observation row is envelope-only). An
    envelope without the field is the undeclared honest gap."""
    del prompt_text  # the retired prose face's parameter slot
    if isinstance(envelope_meta, dict):
        v = envelope_meta.get("method_family")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def validate_method_family(value: str | None,
                           ws=None) -> tuple[bool, str]:
    """The OPEN vocabulary check: (True, '') iff the value is a
    TOKEN_RE-valid token — registered families, workspace-admitted
    discovery arms and any well-formed new token all pass, because a
    rollout must be able to introduce a new strategy arm (the candidate
    support below is the enumeration face, not a gate). A value that
    fails the grammar refuses with the grammar + the registered set."""
    if value is None or not str(value).strip():
        return (False,
                "dispatch declares no method_family (protocol v1 envelope "
                "field — the ONE declaration face) — the approach must be "
                "countable for Q(state signature, method family).")
    v = str(value).strip()
    if TOKEN_RE.fullmatch(v):
        return (True, "")
    try:
        pretty = ", ".join(sorted(registered_tokens(ws)))
    except RegistryError as exc:
        return (False, f"method-family registry unavailable ({exc}) — "
                       "fail-closed per the 2026-09-28 owner ruling")
    return (False,
            f"method_family {v!r} does not match the token grammar "
            f"^[a-z][a-z0-9-]{{2,39}}$ (lowercase letters, digits and "
            f"dashes, 3-40 chars). Registered tokens: {pretty}. Declare "
            "the approach as a token — a new approach is a new token, "
            "never a free-text escape.")


def candidate_support(ws=None) -> frozenset[str]:
    """THE OPEN candidate support: registered families ∪ arms observed
    in q_cells (the posterior's own rows) ∪ arms declared by the running
    rollout (pending decision records + open chains). Every member is a
    TOKEN_RE-valid token; the union cannot shadow the registry."""
    support = {f["token"] for f in load_registry()["families"]}
    support.update(str(r["token"]) for r in load_discovered(ws))
    if ws is not None:
        support.update(_observed_arms(ws))
        support.update(_declared_arms(ws))
    return frozenset(support)


def _observed_arms(ws) -> set[str]:
    """The families present in the workspace's q_cells observation rows
    (dispatch AND settled rows — both name arms)."""
    try:
        from rlvr import q_cells  # noqa: PLC0415 — the posterior store
        arms: set[str] = set()
        for row in q_cells.JSONLQStore(ws).observations():
            if not isinstance(row, dict):
                continue
            fam = str(row.get("method_family") or "").strip()
            if fam:
                arms.add(fam)
            key = str(row.get("arm_key") or "").strip()
            if key:
                arms.add(q_cells.family_of_action(key))
        return arms
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        warn("method_family_observed_arms",
             f"{type(exc).__name__}: {exc}")
        return set()


def _declared_arms(ws) -> set[str]:
    """The families the running rollout declared: pending decision
    records + open chains."""
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — the chain ledger
        arms: set[str] = set()
        pending_dir = Path(ws) / rollout_chain.PENDING_DIR_REL
        if pending_dir.is_dir():
            for path in pending_dir.glob("pending-*.json"):
                try:
                    doc = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(doc, dict) \
                        and doc.get("schema") == rollout_chain.PENDING_SCHEMA:
                    fam = str(doc.get("family") or "").strip()
                    if fam:
                        arms.add(fam)
        for chain in rollout_chain.chains(ws, status="open"):
            fam = str(chain.get("family") or "").strip()
            if fam:
                arms.add(fam)
        return arms
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        warn("method_family_declared_arms",
             f"{type(exc).__name__}: {exc}")
        return set()


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows: list[dict] = []
    for ln in path.read_text(encoding="utf-8",
                             errors="replace").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


_FAMILY_DETAIL_RE = re.compile(r"\bmethod_family=([A-Za-z0-9-]+)")


def reindex(root) -> dict:
    """Re-index dispatch actions into (family, cell) usage counts.
    Rows WITHOUT a family are counted once as unattributed — the
    honest gap, never a fabricated bucket.

    Face precedence (#804 usage merge): the consolidated
    runs/experience.jsonl dispatch rows are the authoritative face (the
    usage-ledger columns ride them since the merge); a workspace WITH
    an experience file skips the unified-log face (no double count).
    The unified-log face covers legacy/replay workspaces only.
    The retired usage side-ledger indexes NOTHING — it is never a scan
    target."""
    root = Path(root)
    from rlvr import consolidated_ledger as _cl  # noqa: PLC0415 — lazy
    cells: Counter = Counter()
    fams: Counter = Counter()
    pair: Counter = Counter()
    unattributed = 0
    total = 0
    obs_roots: set[Path] = set()
    for p in sorted(root.rglob(_cl.CONSOLIDATED["experience"])):
        obs_roots.add(p.parent.parent)
        for row in _read_jsonl(p):
            if not str(row.get("schema") or "").startswith("q-cell-obs"):
                continue  # the consolidated file is multi-schema
            if str(row.get("source") or "") != "dispatch":
                continue  # settlements bank through the fold, not here
            total += 1
            family = str(row.get("method_family") or "")
            cell = str(row.get("claim") or "")
            if not family:
                unattributed += 1
                continue
            fams[family] += 1
            cells[cell] += 1
            pair[(family, cell)] += 1
    for p in sorted(root.rglob("runs/logs/kunglao-*.jsonl")):
        if p.parent.parent in obs_roots:
            continue  # counted from its authoritative experience face already
        for row in _read_jsonl(p):
            if row.get("action") != "dispatch":
                continue
            total += 1
            m = _FAMILY_DETAIL_RE.search(str(row.get("detail") or ""))
            family = m.group(1) if m else ""
            cell = str(row.get("claim") or "")
            if not family:
                unattributed += 1
                continue
            fams[family] += 1
            cells[cell] += 1
            pair[(family, cell)] += 1
    return {
        "schema": "method-family-reindex/1",
        "root": str(root),
        "rows_scanned": total,
        "unattributed": unattributed,
        "families": [{"family": f, "count": c}
                     for f, c in fams.most_common()],
        "cells": [{"cell": cell, "n": n} for cell, n in cells.most_common()],
        "family_cells": [{"family": f, "cell": cell, "n": n}
                         for (f, cell), n in sorted(pair.items())],
    }


# ---------------------------------------------------------------------------
# health signals (rendered at the existing Q/report face)
# ---------------------------------------------------------------------------

def compute_family_health(usage: list[dict],
                          registered: frozenset[str] | None = None) -> dict:
    """Vocabulary health from (family, cell) usage rows:

    - never_fills           registered tokens with zero usage (dead vocab)
    - dominates_all         one family > DOMINANCE_THRESHOLD of attributed
                            rows (monoculture; None below DOMINANCE_MIN_ROWS)
    """
    if registered is None:
        registered = registered_tokens()
    fams: Counter = Counter()
    attributed = 0
    for row in usage:
        family = str(row.get("family") or "")
        if not family:
            continue
        attributed += 1
        fams[family] += 1
    used = set(fams)
    never_fills = sorted(registered - used)
    dominates = None
    if attributed >= DOMINANCE_MIN_ROWS:
        top, top_n = fams.most_common(1)[0]
        if top_n / attributed > DOMINANCE_THRESHOLD:
            dominates = {"family": top, "share": round(
                top_n / attributed, 4), "rows": top_n}
    return {"never_fills": never_fills,
            "dominates_all": dominates,
            "attributed_rows": attributed}


def family_health(ws) -> dict:
    """Vocabulary health over the dispatch observation projection (#804
    usage merge: the former usage-log read — the same substrate the
    fold and the settle-side family map consume)."""
    from rlvr import q_cells  # noqa: PLC0415 — lazy (the gate stays import-light)
    return compute_family_health(q_cells.usage_rows(ws))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="method_families.py",
        description="method-family vocabulary: validate, re-index, health")
    ap.add_argument("--validate", metavar="TOKEN",
                    help="validate one method_family declaration")
    ap.add_argument("--reindex", metavar="ROOT",
                    help="re-index a campaign/workspaces root into "
                         "(family, cell) usage")
    ap.add_argument("--health", metavar="WS",
                    help="vocabulary health signals for one workspace")
    args = ap.parse_args(argv)
    if args.validate is not None:
        ok, msg = validate_method_family(args.validate)
        print(json.dumps({"token": args.validate, "ok": ok, "msg": msg},
                         ensure_ascii=False))
        return 0 if ok else 2
    if args.reindex:
        print(json.dumps(reindex(args.reindex), ensure_ascii=False, indent=2))
        return 0
    if args.health:
        print(json.dumps(family_health(args.health),
                         ensure_ascii=False, indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
