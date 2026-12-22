#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""oracle_runner.py — the oracle's mechanical face (issue #108, design card #97 part 3).

Runs the workspace's oracle case set (`<ws>/oracle/cases/*.yaml`) against a
client implementation (a Python module exposing ``compute(params: dict) ->
dict``), and writes the verdict file the convergence DRAIN probes consume:

    <ws>/runs/oracle-status.json
      {"schema": "oracle-status/1",
       "cases": {"<case_id>": {"status": "pass|fail|pending",
                               "pending_entries": N, "instrumented": bool}},
       "low_discriminativity": [...], "counts": {"red": N, "green": N, "pending": N}}

Half B — mutation must fail (the oracle's own red-team, no LLM). The oracle
is LLM-built: it catches a wrong client (wrong values -> red) but not its
own design errors (a mis-pinned case passes a wrong implementation too).
What is mechanical: a deliberately-mutated client — ONE declared field
swapped / omitted / changed per the case's ``mutations:`` block — MUST turn
the case red. A case that stays green under all its declared mutations
observes nothing its author claims distinguishes it: flagged
``low_discriminativity`` (the strengthening to-do; the convergence gate
blocks on red/pending — the flag is reported, not a verdict branch).

Half C — byte anchors, made mechanical (the doubao convention): every
expected entry carries ``evidence_refs`` to the fact that pins it, or an
explicit ``pending-observation: true`` marker. An entry with neither is
REFUSED with a lint-style OracleCaseError — no silent invented values. On
refusal the runner exits 2 and writes NO status file (a refusal must never
degenerate into a green status).

No client runnable -> every case reports ``pending`` with
``instrumented=false`` — pending is the honest unknown; it is never green.
A client that CRASHES is recorded as pending too, but with
``instrumented=true``: the wiring exists, the observation is still owed
(the DRAIN probe blocks pendings on live instrumentation — "unknown" is
not "pass", #108 A).

#106 reuse: a REAL verdict (pass/fail) is a Bernoulli observation — each run
updates the case's CasePosterior in the ``runs/posteriors.yaml`` ledger via
record_posteriors() ("runner red/green is the only reward signal"). Pending
is not an observation and never touches the posterior.

Case YAML shape::

    id: auth-fields            # required (file stem as fallback)
    channel: device-trace      # required (#126): declared observation channel
    hypothesis_ref: H-001      # required (#126): the live bet this case realizes
    update_map:                # required (#126): cross-candidate separation —
      green_up: [H-001]        #   who RISES on green / on red; ids must be
      red_up: [H-002]          #   OPEN hypotheses in hypothesis_ref's group
    params: {user: alice, nonce: 10}
    expected:                  # required, non-empty
      - field: auth_algo       # required per entry
        value: hmac-sha256     # required per entry
        evidence_refs: [F001]  # byte anchor — must RESOLVE (#126) …
        pending-observation: true   # …or this marker: scaffold entry, owed
    mutations:                 # REQUIRED non-empty (#126; was optional):
      - field: auth_algo       #   what distinguishes this case from
        kind: swap             #   near-miss implementations (half B)

#126 — admission-time integrity beyond the #108 half C presence lint (the
case set is blessed as a whole or not at all, before any IO):
  - every non-pending evidence_ref RESOLVES to an existing fact-pipeline
    artifact under the workspace — facts/F*.md or an evidence/ file
    (an invented fact id is refused: refs are declarations, not
    resolutions);
  - refs into the oracle's own output (runs/ | oracle/ — the status file,
    the case file itself) are refused: self-anchoring is circular
    verification, the machine channel for a 100% pass rate;
  - hypothesis_ref must name an existing <ws>/hypotheses/H*.md — a case
    that discriminates nothing in the live competitor field is
    indistinguishable from a real experiment at load time (the
    trivial-oracle class);
  - the action signature (declared channel, competitor_group of the linked
    hypothesis) is the dedup axis: a second case with an identical
    signature in one load is refused — marginal discriminative power, not
    text. A different channel (emulator vs device) is a different
    signature: cross-channel divergence is itself an observation;
  - mutations non-empty at load: the --mutation flag becomes an admission
    requirement — a case that cannot go red under a deliberately wrong
    implementation is a rubber stamp;
  - update_map is required and non-vacuous (cross-candidate separation):
    green_up non-empty, at least one direction populated, every id an OPEN
    hypothesis in the linked hypothesis's competitor_group. A case whose
    outcome is invariant across the hypothesis space cannot write a valid
    update_map — the HTTP-200 specimen: "HTTP 200 + body non-empty" is a
    property of the ENVIRONMENT (server liveness), not of the unknown
    being reversed; every candidate client greens it and
    mutation-can-redden does not catch it (a mutation perturbing that
    client reddens it too). Refused at admission;
  - the linked hypothesis's competitor_group must hold >=2 OPEN members —
    a live competition to discriminate; a self-filed singleton vacuous
    hypothesis fails admission.

Exit codes: 0 = no red case; 1 = at least one red case; 2 = lint refusal
(also the --retire refusal exit).
Usage:
  python scripts/oracle_runner.py <ws> [--client <path>] [--mutation] [--json]

#146 — outcome forensics (settlements record HOW they were won/lost):

Every case row in the report gains an ADDITIVE ``forensics`` block (all
pre-existing report/status fields keep their shape — the status file stays
narrowed to the three convergence-convention fields):

  forensics:
    params_used       the params handed to compute() (derivation input
                      record; {} before compute was invoked)
    meta              the client's OPTIONAL ``meta`` return key, verbatim
                      (optional client contract; absent/not-a-dict -> {})
    mismatches        RED only: the per-field mismatch vector — every
                      non-matching expected entry as
                      {field, expected, actual}
    stages            the client's OPTIONAL ``stages`` return dict
                      (intermediate derivation steps), verbatim
    divergence_point  first stage whose output differs from the case's
                      expected-stage value (``stages:`` case key) — or an
                      expected stage the client never produced; None when
                      nothing differs or no expected stages are pinned

settlement writes the situational PQ categorical (ΔH goes live):

At settlement (a REAL verdict — pass/fail — the same gate as the
Bernoulli face), the case's optional `target_pq` + `pq_update:`
declaration select the situational PQCategorical and the update_* events
to apply: `green_up`/`red_up` (candidate -> strength, update_evidence on
pass/fail respectively) then `eliminate_on_pass`/`eliminate_on_fail`
(update_eliminate). Per event: entropy snapshot BEFORE (update_* mutate
in place, return None), apply, record SIGNED
`delta_h_bits = h_before − h_after` (negative = softening, EXP-3b) plus
`h_standing_bits` as a separate field (the priority_ratio `dh` quantity
— same function, different quantity; never share a field). `ledger.pqs`
is keyed by the `answers_question`/`target_pq` string priority_ratio
keys on; an absent categorical is seeded uniform from the task_spec
`primary_questions[]` entry with that id (idempotent get-or-seed — the
plan_epistemics mint-time writer may have landed it first). Unmatched candidate
names and eliminating the last survivor are FAIL-OPEN with an emitted
annotation (never a crash into the reward path); each event emits one
`pq_posterior_update` event (registered word). The fixture with the
expected 6dp numbers lives at tests/fixtures/exp3_delta_h.json (EXP-3).

#146 — case-abandonment protocol (retirement lives HERE, with the case
files and OracleCaseError): a case transitions to ``status: retired`` ONLY
with the structured justification {attribution_class in the closed taxonomy
{implementation-wrong, case-wrong, client-wrong, channel-wrong,
capture-obsolete}, disconfirmation, replacement} — anything less is a loud
OracleCaseError refusal. The transition is append-only (the case file keeps
its expected entries; status + retirement are ADDED). Retired cases leave
the acceptance net: load_cases skips them (a retired case must never refuse
the set because its hypothesis went terminal), run() reports them, and
retiring emits the coverage-drop WARN event
(``acceptance_coverage_decreased`` — a registered event word) because the
armed-case count shrank.
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace (kunglao_log.warn)
from kunglao_log import warn  # ONE implementation (dedupe + ledger face)
import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Callable

import yaml

from _common import atomic_write_text
from harness_common import utc_now_iso  # #863 Family F: single source

SCHEMA_ID = "oracle-status/1"
STATUS_REL = ("runs", "oracle-status.json")
CASES_REL = ("oracle", "cases")
DEFAULT_CLIENT_REL = ("oracle", "client.py")
MUTATION_KINDS = ("swap", "omit", "change")

# ---- issue 303 D2: probe liveness markers (fail-loud instrumentation) -----------
# The issue-127 detector-liveness doctrine externalized to runtime probes: a
# probe that cannot prove it was alive has produced NO evidence at all
# ("register silent" is not "server cooldown"). A probe client opts into the
# strict era by declaring ``LIVENESS_CONTRACT = 2`` at module level; its
# compute() results must then carry ``LIVENESS_MARKER: LIVENESS_ALIVE``.
# VERSIONED SEMANTICS (era stamp = the row-level ``liveness`` FIELD's
# presence): records without the field (all pre-issue 303 ledgers, and rows of
# legacy clients that never declared the contract) route marker-absence as
# business — legacy tolerance, existing ledgers are never retro-invalidated;
# records WITH the field route absence to INFRA (classify_row / the
# _settled_rows guard). ``liveness_marker`` is a RESERVED client-output key.
LIVENESS_MARKER = "liveness_marker"
LIVENESS_ALIVE = "alive"
# Trust residual (issue 237 class, named): an unconditional liveness_marker
# self-attests — the marker proves the probe RAN, not that its evidence is
# honest; a forged-liveness client is the same trust class as forged
# verification and is handled by blind red-team, not this gate.
LIVENESS_CONTRACT_NAME = "LIVENESS_CONTRACT"
LIVENESS_CONTRACT_V2 = 2

# #146 case-abandonment protocol: the closed attribution taxonomy a
# retirement justification must draw from, and the retired marker.
RETIRED_CASE_STATUS = "retired"
RETIREMENT_ATTRIBUTION_CLASSES = ("implementation-wrong", "case-wrong",
                                  "client-wrong", "channel-wrong",
                                  "capture-obsolete")

Compute = Callable[[dict], dict]


class OracleCaseError(ValueError):
    """Case-set lint refusal (#108 half C) — loud, never silently blessed.

    ``field`` names the case-document key the refusal is about (``expected``,
    ``mutations``, ``update_map``, ...); None when no single key is at fault.
    The structured name is what ``case_errors`` reports — it is never parsed
    back out of the message."""

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


# ------------------------------------------------- #126 admission lints

# E3 (issue #126 pre-experiment): the observation channel is DECLARED, not
# inferred from tool names — priority_ratio.py's tool-family vocabulary is
# per-TOOL (frida != ida) and carries no emulator tokens, so it cannot
# produce the canonical verdict table ("frida stalker trace" == "ida server
# trace" -> SAME device-trace channel; "unidbg codehook trace" != "frida
# hook trace"). The case doc therefore declares `channel:` outright. The
# case bank's entries carry only a free-text `method`, so the bank face
# reads the channel through this DECLARED token vocabulary (word-bounded,
# mechanical — the tool_families_from_text posture, channel semantics).
# An unrecognized method maps to `adhoc:<normalized text>`: unknown actions
# keep per-method keys and can never falsely dedup.
_ACTION_CHANNEL_BY_TOKEN: dict[str, str] = {
    "frida": "device-trace", "ida": "device-trace",
    "x64dbg": "device-trace", "gdb": "device-trace",
    "unidbg": "emulator-trace", "qiling": "emulator-trace",
    "ghidra": "static",
}


def action_channel(method: str) -> str:
    """Declared observation channel of an action's method text (pure).

    Word-bounded, case-insensitive token match ('ida-server' -> ida; a
    token inside a longer word never matches). Unrecognized text maps to
    an ``adhoc:`` per-method channel so unknown actions stay distinct."""
    text = str(method or "").lower()
    for token, channel in _ACTION_CHANNEL_BY_TOKEN.items():
        if re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])",
                     text):
            return channel
    return "adhoc:" + " ".join(text.split())


def action_signature(channel: str, competitor_group: str) -> tuple[str, str]:
    """The #126 dedup axis: (declared observation channel, competitor
    group served). Pure — same inputs, same signature, no hidden state."""
    return (str(channel or "").strip(), str(competitor_group or "").strip())


_EVIDENCE_ROOTS = ("facts", "evidence")


def _resolve_evidence_ref(ws: Path, case_path: Path, cid: str,
                          field: str, ref: str) -> Path:
    """#126: an evidence ref RESOLVES or the case is refused.

    Valid targets are fact-pipeline artifacts under the workspace:
    ``facts/F*.md`` or any file under ``evidence/``. Refs pointing into
    the oracle's own output (``runs/`` | ``oracle/`` — the status file,
    the case file itself) are refused outright: self-anchoring is
    circular verification. Path escapes are neutralized by containment —
    a ref that resolves outside facts/ | evidence/ is refused, never
    followed."""
    text = str(ref).strip()
    if not text:
        raise OracleCaseError(
            f"{case_path.name}: case {cid!r}: expected entry {field!r} "
            f"carries an empty evidence_ref", field="expected")
    norm = text.replace("\\", "/").lower()
    if norm.startswith(("runs/", "oracle/")) or "oracle-status" in norm:
        raise OracleCaseError(
            f"{case_path.name}: case {cid!r}: expected entry {field!r}: "
            f"evidence ref {text!r} points into the oracle's own output "
            f"(runs/ | oracle/) — self-anchor refused (#126: circular "
            f"verification is the machine channel for a 100% pass rate)",
            field="expected")
    if "/" in text:
        candidates = [ws / Path(text)]
    else:
        candidates = [ws / "facts" / f"{text}.md", ws / "facts" / text,
                      ws / "evidence" / text]
    for cand in candidates:
        if not cand.is_file():
            continue
        resolved = cand.resolve()
        for root in _EVIDENCE_ROOTS:
            try:
                resolved.relative_to((ws / root).resolve())
            except ValueError:
                continue
            if root == "evidence" or (resolved.suffix == ".md"
                                      and resolved.stem.startswith("F")):
                return resolved
            break  # under facts/ but not an F*.md — refused below
        break  # exists, but outside facts/ | evidence/ — refused below
    raise OracleCaseError(
        f"{case_path.name}: case {cid!r}: expected entry {field!r}: evidence "
        f"ref {text!r} does not resolve to an existing fact-pipeline "
        f"artifact (facts/F*.md or an evidence/ file) under the workspace — "
        f"refs are declarations, not resolutions (#126)", field="expected")


# ------------------------------------------------------------ case loading

EXPECTED_TOP_LEVEL_FAULT = "needs a non-empty `expected` list"


def expected_shape_error(raw) -> str | None:
    """The canonical `expected` shape law — ONE definition for every
    consumer of oracle case docs.

    The shape is the runner's (the executor owns the contract): a
    non-empty list of mappings, each carrying a non-empty string
    `field` and a `value`, where every entry is either an explicit
    `pending-observation` or anchors its expectation with at least one
    `evidence_refs` entry. Returns the first shape fault as a message,
    or None when well-formed.

    The posterior legs' arming gate reads this same law. History: it
    used to accept a DIFFERENT shape here (a mapping with
    `evidence_refs`), so a doc could be armed-but-not-loadable or
    loadable-but-not-armed — two definitions of "a real case" is the
    drift this one-law extraction exists to kill.

    Raise-formatting contract (kept byte-identical to the
    pre-extraction parse): the top-level fault (the module constant)
    raises as `{case}: case {cid!r} {fault}`; every entry-level fault
    raises as `{case}: {fault}`."""
    if not isinstance(raw, list) or not raw:
        return EXPECTED_TOP_LEVEL_FAULT
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            return (f"expected entry #{i} is {type(e).__name__}; "
                    f"expected a mapping")
        field = e.get("field")
        if not isinstance(field, str) or not field:
            return f"expected entry #{i} lacks a `field` name"
        if "value" not in e:
            return f"expected entry {field!r} lacks a `value`"
        refs = e.get("evidence_refs")
        if bool(e.get("pending-observation")):
            continue
        if not isinstance(refs, list) or not refs:
            return (f"expected entry {field!r} lacks evidence_refs and a "
                    f"pending-observation marker — refusing to bless an "
                    f"invented value (#108 half C: every expected entry "
                    f"carries a byte-anchored fact reference or an "
                    f"explicit pending-observation marker)")
    return None


def _parse_expected(ws: Path, case_path: Path, cid: str, raw) -> list[dict]:
    fault = expected_shape_error(raw)
    if fault is not None:
        if fault == EXPECTED_TOP_LEVEL_FAULT:
            raise OracleCaseError(
                f"{case_path.name}: case {cid!r} {fault}", field="expected")
        raise OracleCaseError(f"{case_path.name}: {fault}", field="expected")
    out: list[dict] = []
    for e in raw:
        field = e["field"]
        refs = e.get("evidence_refs")
        pending = bool(e.get("pending-observation"))
        if pending:
            out.append({"field": field, "value": e["value"],
                        "evidence_refs": [str(r) for r in (refs or [])],
                        "pending": True})
            continue
        str_refs = [str(r) for r in refs]
        # #126: presence is not resolution — every non-pending ref must
        # name an existing fact-pipeline artifact, or the case is refused.
        for r in str_refs:
            _resolve_evidence_ref(ws, case_path, cid, field, r)
        out.append({"field": field, "value": e["value"],
                    "evidence_refs": str_refs, "pending": False})
    return out


def _parse_mutations(case_path: Path, cid: str, raw) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise OracleCaseError(
            f"{case_path.name}: case {cid!r}: `mutations` must be a list",
            field="mutations")
    out: list[dict] = []
    for i, m in enumerate(raw):
        if isinstance(m, str):  # shorthand: - auth_algo  (kind defaults change)
            m = {"field": m}
        if not isinstance(m, dict) or not isinstance(m.get("field"), str) \
                or not m["field"]:
            raise OracleCaseError(
                f"{case_path.name}: case {cid!r}: mutation #{i} needs a "
                f"`field` name", field="mutations")
        kind = m.get("kind") or "change"
        if kind not in MUTATION_KINDS:
            raise OracleCaseError(
                f"{case_path.name}: case {cid!r}: mutation {m['field']!r} has "
                f"unknown kind {kind!r} (have {MUTATION_KINDS})",
                field="mutations")
        out.append({"field": m["field"], "kind": kind})
    return out


def _parse_update_map(case_path: Path, cid: str, group: str, raw,
                      open_groups: dict[str, str]) -> dict:
    """#126 amendment: cross-candidate separation, mechanical, fail-closed.

    A valid case's outcome must functionally depend on the referenced
    hypothesis's model: ``green_up`` names the OPEN hypotheses (same
    competitor group) whose probability RISES if the case greens, ``red_up``
    the ones that rise on red. ``green_up`` empty — or both directions
    empty — means nothing rises if green: the case discriminates nothing
    upward (the HTTP-200 class, refused at admission). Ids must be OPEN
    hypotheses inside ``hypothesis_ref``'s own competitor group — an update
    outside the discriminated competition moves nobody's posterior."""
    if not isinstance(raw, dict):
        raise OracleCaseError(
            f"{case_path.name}: case {cid!r}: `update_map` is required — a "
            f"mapping {repr({'green_up': ['H-xxx'], 'red_up': ['H-yyy']})} "
            f"of hypothesis ids (#126: cross-candidate separation — the "
            f"case's outcome must functionally depend on the referenced "
            f"hypothesis's model)", field="update_map")
    green = raw.get("green_up")
    red = raw.get("red_up") or []
    if not isinstance(green, list) or not green:
        raise OracleCaseError(
            f"{case_path.name}: case {cid!r}: update_map.green_up must be a "
            f"non-empty list of hypothesis ids — nothing rises if green "
            f"(#126: an outcome invariant across the hypothesis space — "
            f"the HTTP-200 'environment predicate' class — discriminates "
            f"nothing upward)", field="update_map")
    if not isinstance(red, list):
        raise OracleCaseError(
            f"{case_path.name}: case {cid!r}: update_map.red_up must be a "
            f"list of hypothesis ids", field="update_map")
    for direction, ids in (("green_up", green), ("red_up", red)):
        for h in ids:
            hid = str(h).strip()
            if hid not in open_groups:
                raise OracleCaseError(
                    f"{case_path.name}: case {cid!r}: update_map."
                    f"{direction}: {hid!r} is not an OPEN hypothesis in the "
                    f"store (missing, terminal, or malformed) — update_map "
                    f"moves live candidates only (#126)", field="update_map")
            if open_groups[hid] != group:
                raise OracleCaseError(
                    f"{case_path.name}: case {cid!r}: update_map."
                    f"{direction}: {hid!r} competes in "
                    f"{open_groups[hid]!r}, not the linked competitor group "
                    f"{group!r} — update_map ids must sit inside "
                    f"hypothesis_ref's own competitor group (#126)",
                    field="update_map")
    return {"green_up": [str(h).strip() for h in green],
            "red_up": [str(h).strip() for h in red]}


def _retired_or_stages(p: Path, cid: str, doc: dict) -> tuple[bool, dict]:
    """#146 pre-admission doc face: (skip_retired, expected_stages).

    A retired case has left the acceptance net — it is skipped BEFORE the
    admission lints (a retired case must never refuse the set because its
    linked hypothesis went terminal or its competitor group thinned).
    ``stages`` is the optional case key pinning expected stage values; a
    non-mapping is a loud refusal."""
    if str(doc.get("status") or "").strip() == RETIRED_CASE_STATUS:
        return True, {}
    stages = doc.get("stages")
    if stages is not None and not isinstance(stages, dict):
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: `stages` must be a mapping of stage "
            f"name -> expected value (the runner diffs the client's stages "
            f"dict stage-wise, #146)", field="stages")
    return False, dict(stages or {})


def _require_hypothesis_ref(p: Path, cid: str, raw) -> str:
    """#126: case -> hypothesis linkage. A case that discriminates
    nothing in the live competitor field is indistinguishable from a real
    experiment at load time (the trivial-oracle class)."""
    hyp_ref = str(raw or "").strip()
    if not hyp_ref or "/" in hyp_ref or "\\" in hyp_ref \
            or hyp_ref in (".", ".."):
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: `hypothesis_ref` is required and "
            f"must name a hypothesis id in the store (#126: without the "
            f"linkage a case that discriminates nothing in the live "
            f"competitor field passes for a real experiment)",
            field="hypothesis_ref")
    return hyp_ref


def _get_linked_hypothesis(hypotheses, p: Path, cid: str,
                           hyp_ref: str):
    """#126: the linked hypothesis must RESOLVE in the store — a link to
    nothing links nothing. The store's fail-open parse never invents a
    hypothesis, so ANY read failure is a refused link."""
    try:
        return hypotheses.get(hyp_ref)
    except (KeyError, OSError, ValueError) as exc:  # InvalidTransition
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: hypothesis_ref {hyp_ref!r} does "
            f"not resolve to a readable hypothesis in "
            f"{hypotheses.root} ({exc}) — a link to nothing links "
            f"nothing (#126)", field="hypothesis_ref") from None


def _require_fresh_signature(p: Path, cid: str,
                             sig: tuple[str, str],
                             seen_signatures: dict) -> None:
    """#126: action-signature dedup. Same signature = one case; a second
    case with an identical signature adds no marginal discriminative
    power and is refused. Different channel or different competitor_group
    = different signature (cross-channel divergence is itself an
    observation)."""
    if sig in seen_signatures:
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: duplicate action signature "
            f"{sig} — already covered by case "
            f"{seen_signatures[sig]!r} (same declared channel + same "
            f"competitor_group); the dedup axis is marginal "
            f"discriminative power, not text (#126)")
    seen_signatures[sig] = cid


class _CaseSet:
    """The set-level context one case file is admitted against: the
    hypothesis-store faces the update_map and live-group lints read, and
    the action signatures earlier files of the set already claimed."""

    def __init__(self, cases_dir: Path) -> None:
        self.cases_dir = cases_dir
        self.ws = cases_dir.parent.parent  # <ws>/oracle/cases -> ws root (#126)
        from hypothesis_store import HypothesisStore
        self.hypotheses = HypothesisStore(self.ws / "hypotheses")
        # #126 amendment: OPEN-hypothesis faces for the update_map + live-group
        # lints (id -> competitor_group, and the per-group OPEN census).
        self.open_groups: dict[str, str] = {
            h.id: h.competitor_group for h in self.hypotheses.list_open()}
        self.open_in_group: dict[str, int] = {}
        for g in self.open_groups.values():
            self.open_in_group[g] = self.open_in_group.get(g, 0) + 1
        self.seen_signatures: dict[tuple[str, str], str] = {}


def _read_case(p: Path) -> tuple[dict, str]:
    """Parse one case file: (document, case id). The id falls back to the
    file stem."""
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise OracleCaseError(f"{p.name}: case file is not a mapping")
    cid = str(doc.get("id") or p.stem).strip()
    if not cid:
        raise OracleCaseError(f"{p.name}: case id is empty", field="id")
    return doc, cid


def _admit_case(ctx: _CaseSet, p: Path, doc: dict, cid: str) -> dict | None:
    """Lint one parsed case against the set context and return its runnable
    form; None when the case leaves the acceptance net (retired, or a valid
    vague root). Raises OracleCaseError on the first refusal. Claims the
    case's action signature in ``ctx`` — the one set-level check."""
    # #146: retired skips BEFORE the lints; stages pins expected
    # stage values for the stage-diff forensics.
    skip_retired, stages_expected = _retired_or_stages(p, cid, doc)
    if skip_retired:
        return None
    # #301: the semantic admission gate — a valid root face
    # (decomposition/bounce) skips the case before the structural
    # lints the way a #146 retirement does; a counterfeit-coin clause
    # or an invalid tree is refused with the rejection class NAMED.
    import oracle_case_admission as oca
    skip, refusal = oca.pre_gate(doc, ctx.cases_dir)
    if refusal:
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: {refusal}")
    if skip:
        return None
    expected = _parse_expected(ctx.ws, p, cid, doc.get("expected"))
    mutations = _parse_mutations(p, cid, doc.get("mutations"))
    # #126: mutations are an admission requirement now — a case that
    # cannot go red under a deliberately wrong implementation is a
    # rubber stamp (the --mutation flag made mandatory at load).
    if not mutations:
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: `mutations` is required non-empty "
            f"at admission (#126) — a case that cannot go red under a "
            f"deliberately wrong implementation is a rubber stamp",
            field="mutations")
    # #126: case -> hypothesis linkage (trivial-oracle class refused).
    hyp_ref = _require_hypothesis_ref(p, cid, doc.get("hypothesis_ref"))
    hyp = _get_linked_hypothesis(ctx.hypotheses, p, cid, hyp_ref)
    # #126 amendment: cross-candidate separation. The HTTP-200 specimen
    # ("success" = server liveness — a property of the ENVIRONMENT,
    # invariant across the hypothesis space) cannot write a valid
    # update_map and is refused here.
    update_map = _parse_update_map(p, cid, hyp.competitor_group,
                                   doc.get("update_map"), ctx.open_groups)
    # #126 amendment: a live competition to discriminate. A group with
    # <2 OPEN members is a self-filed singleton — vacuous by width.
    n_live = ctx.open_in_group.get(hyp.competitor_group, 0)
    if n_live < 2:
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: competitor group "
            f"{hyp.competitor_group!r} holds {n_live} OPEN "
            f"hypotheses — a live competition needs >=2 candidates to "
            f"discriminate; a self-filed singleton vacuous hypothesis "
            f"is refused (#126)", field="hypothesis_ref")
    # #126 (E3): the observation channel is declared, never inferred
    # from tool names — the tool-family vocabulary cannot classify
    # "frida stalker trace" and "ida server trace" as one channel.
    channel = str(doc.get("channel") or "").strip()
    if not channel:
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: `channel` is required (#126: the "
            f"observation channel is declared, not inferred)",
            field="channel")
    # #126: action-signature dedup. Same signature = one case; a second
    # case with an identical signature adds no marginal discriminative
    # power and is refused. Different channel or different
    # competitor_group = different signature (cross-channel divergence
    # is itself an observation).
    sig = action_signature(channel, hyp.competitor_group)
    _require_fresh_signature(p, cid, sig, ctx.seen_signatures)
    # #301: the semantic admission lint — the quantified verification
    # contract (artifact, artifact_kind, criterion, threshold,
    # feeds_decision); the three counterfeit-coin classes
    # (category-existence / comprehension-claim / activity-claim) are
    # refused with the class named. Runs LAST: the #108/#126
    # structural refusals keep their priority.
    violations = oca.lint_case(doc)
    if violations:
        raise OracleCaseError(
            f"{p.name}: case {cid!r}: " + " | ".join(violations),
            field="verification")
    return {
        "id": cid,
        "channel": channel,
        "hypothesis_ref": hyp_ref,
        "competitor_group": hyp.competitor_group,
        "update_map": update_map,
        "params": doc.get("params") or {},
        "expected_stages": dict(stages_expected or {}),
        "expected": expected,
        "mutations": mutations,
        "verification": dict(doc.get("verification") or {}),
    }


def load_cases(cases_dir) -> list[dict]:
    """Load + lint every ``*.yaml`` case. Raises OracleCaseError on the
    first refusal (#108 half C presence lint + #126 admission integrity:
    refs resolve, hypothesis_ref linked and existing, action-signature
    dedup, mutations required, cross-candidate separation — a non-vacuous
    update_map over OPEN hypotheses inside a live >=2-OPEN competitor
    group) — the case set is blessed as a whole or not at all."""
    ctx = _CaseSet(Path(cases_dir))
    cases: list[dict] = []
    for p in sorted(ctx.cases_dir.glob("*.yaml")):
        doc, cid = _read_case(p)
        case = _admit_case(ctx, p, doc, cid)
        if case is not None:
            cases.append(case)
    return cases


# one-line corrective hint per offending case-document key
_CASE_FIX_BY_FIELD = {
    "expected": "write `expected` as a non-empty list of entries "
                "{field, value, evidence_refs: [<fact ids>]} (or "
                "{field, value, pending-observation: true})",
    "mutations": "write `mutations` as a non-empty list of {field, kind} "
                 "entries, kind one of " + "|".join(MUTATION_KINDS),
    "update_map": "write `update_map` as {green_up: [<open hypothesis ids>], "
                  "red_up: [...]} inside hypothesis_ref's competitor group",
    "hypothesis_ref": "set `hypothesis_ref` to an existing hypothesis id "
                      "whose competitor group holds at least two open "
                      "hypotheses",
    "channel": "declare `channel`, the observation channel the case "
               "realizes",
    "stages": "write `stages` as a mapping of stage name to expected value",
    "id": "give the case a non-empty `id`, or drop the key to use the "
          "file name",
    "verification": "add a `verification` block: artifact, artifact_kind, "
                    "criterion, threshold, feeds_decision",
}
_CASE_FIX_DEFAULT = ("correct the case file as the error names, or retire "
                     "the case (status: retired)")
_CASE_FIX_UNREADABLE = "repair the case file so it parses as a YAML mapping"


def case_errors(cases_dir) -> list[dict]:
    """Every problem in the case set, each ``*.yaml`` file checked on its
    own — the per-file view ``load_cases`` cannot give, since it refuses
    the whole set at the first bad file. One dict per problem: ``file``,
    ``case`` (the case id, None when the file yields none), ``error`` (the
    refusal message as ``load_cases`` would raise it), ``field`` (the
    offending case-document key, None when no single key is at fault) and
    ``fix`` (a one-line corrective hint).

    The per-file admission and the set-level checks are ``load_cases``'s
    own, in the same file order. A pure read: a missing directory or a
    clean set returns []."""
    cases_dir = Path(cases_dir)
    if not cases_dir.is_dir():
        return []
    ctx = _CaseSet(cases_dir)
    problems: list[dict] = []
    for p in sorted(cases_dir.glob("*.yaml")):
        cid = None
        try:
            doc, cid = _read_case(p)
            _admit_case(ctx, p, doc, cid)
        except OracleCaseError as exc:
            problems.append({
                "file": p.name, "case": cid, "error": str(exc),
                "field": exc.field,
                "fix": _CASE_FIX_BY_FIELD.get(exc.field, _CASE_FIX_DEFAULT)})
        except (yaml.YAMLError, UnicodeDecodeError, OSError) as exc:
            detail = " ".join(str(exc).split())
            problems.append({
                "file": p.name, "case": None,
                "error": (f"{p.name}: case file unreadable "
                          f"({type(exc).__name__}: {detail})"),
                "field": None, "fix": _CASE_FIX_UNREADABLE})
    return problems


# case-document keys that make a file an attempt at a runnable case (the
# arming fields). A file declaring none of them is a link stub — id plus
# target_pq, read by the posterior legs and the failure gate, never run.
CASE_RUNNER_KEYS = ("channel", "hypothesis_ref", "update_map", "expected",
                    "mutations")


def holds_runner_cases(cases_dir) -> bool:
    """True when the directory holds at least one ``*.yaml`` file that is
    not a link stub: a document declaring a runner case key, or a file that
    does not even read as a mapping. A directory of link stubs only, or no
    files at all, is False — nothing in it is an attempt at a runnable
    case. A pure read."""
    for p in sorted(Path(cases_dir).glob("*.yaml")):
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError, OSError):
            return True
        if not isinstance(doc, dict) or any(
                key in doc for key in CASE_RUNNER_KEYS):
            return True
    return False


def retired_case_ids(cases_dir) -> list[str]:
    """#146: ids of cases whose file marks ``status: retired`` — they left
    the acceptance net and are skipped by load_cases/run. Tolerant per
    file (an unreadable case doc is not a retirement signal)."""
    cases_dir = Path(cases_dir)
    out: list[str] = []
    for p in sorted(cases_dir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError, OSError,
                RecursionError) as exc:
            warn("retired_case_ids",
                 f"{p.name}: {type(exc).__name__}: {exc}")
            continue
        if not isinstance(doc, dict):
            continue
        cid = str(doc.get("id") or p.stem).strip()
        if cid and str(doc.get("status") or "").strip() == \
                RETIRED_CASE_STATUS:
            out.append(cid)
    return out


# ------------------------------------------------------------ client loader

def load_client(client_path) -> Compute | None:
    """Load a client module (``compute(params) -> dict``). Missing path ->
    None (all cases pending, never green). A PRESENT but broken client is a
    hard error: silently treating broken instrumentation as "no client"
    would dress a red face in pending clothes.

    Imported through a content-hashed snapshot copy under a digest-bearing
    module name, NOT the file itself: the source-file bytecode cache
    validates on (mtime_seconds, size), so a rewritten SAME-LENGTH client
    re-served the stale module (observed: equal-length good/bad clients ->
    the bad run silently judged the good one). Different bytes -> different
    snapshot name -> different cache file; identical bytes reuse the
    identical module (same behavior). #863 Family B: the by-path load
    itself delegates to hooks/_path_hygiene.load_module_by_path (the ONE
    importlib by-path load site in the repo)."""
    if client_path is None or not Path(client_path).exists():
        return None
    path = Path(client_path)
    source = path.read_text(encoding="utf-8")
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
    snap_dir = Path(tempfile.gettempdir()) / "kunglao-oracle-clients"
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap = snap_dir / f"{path.stem}-{digest}.py"
    if not snap.exists():
        snap.write_text(source, encoding="utf-8")
    from _hooks_path import load_module_by_path  # (#863 Family B delegation)
    mod = load_module_by_path(
        "kunglao_oracle_client_" + snap.stem.replace("-", "_"), snap)
    compute = getattr(mod, "compute", None)
    if not callable(compute):
        raise OracleCaseError(
            f"client {path} exposes no callable compute(params) -> dict")
    # issue 303 D2: stamp the probe's declared liveness-contract era on the
    # callable (the client module snapshot is digest-named, so the stamp
    # cannot leak across distinct clients). Undeclared -> legacy era (1).
    try:
        compute._liveness_contract = int(
            getattr(mod, LIVENESS_CONTRACT_NAME, 1) or 1)
    except (TypeError, ValueError):
        compute._liveness_contract = 1
    return compute


# ------------------------------------------------------- issue 303 D2 liveness

def classify_row(row: dict) -> str:
    """The versioned-semantics classification point (issue 303 D2). Pure.

    The row-level ``liveness`` FIELD's presence is the era stamp:
      "legacy"    record without the field (pre-issue 303 ledger rows, rows of
                  clients that never declared the strict contract) —
                  marker-absence routes as business (legacy tolerance;
                  existing ledgers are never retro-invalidated);
      "infra"     field-carrying row whose probe did not prove liveness —
                  routes to infra repair, NEVER a business observation;
      "business"  field-carrying row with liveness proven (or any legacy
                  record) — classifies exactly as before."""
    marker = (row or {}).get("liveness")
    if marker is None:
        return "legacy"
    if marker == "absent":
        return "infra"
    return "business"


def _settled_rows(report: dict) -> dict[str, bool]:
    """The ONE settle-filter feeding BOTH posterior faces (issue 303 D2):
    Bernoulli observations come from marker-proven (or legacy-era) pass/fail
    rows only. An infra row can never settle — a dead instrument must not
    feed Beta(alpha, beta), even if a business status somehow rides the row
    (defense in depth). Routes through classify_row: the era semantics have
    exactly one authority."""
    return {cid: row.get("status") == "pass"
            for cid, row in (report.get("cases") or {}).items()
            if row.get("status") in ("pass", "fail")
            and classify_row(row) != "infra"}


def _emit_infra_dead(ws, case_id: str, reason: str, row: dict | None = None,
                     claim: str | None = None) -> None:
    """issue 303 D2: the infra-repair emission — ``probe_infra_dead`` (a
    registered EMIT_ACTION). Routing ONLY: the item surfaces the dead
    instrument on the unified log (the repair queue env_repair_l1 /
    kunglao-monitor read); auto-repair is out of scope. Silent fail-open:
    observability never disturbs the run."""
    try:
        from kunglao_log import emit
        payload = {"case_id": case_id, "reason": reason,
                   "status": (row or {}).get("status")}
        emit(ws, actor="oracle_runner", action="probe_infra_dead",
             claim=claim,
             detail=json.dumps(payload, sort_keys=True, ensure_ascii=False))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("_emit_infra_dead", f"{type(exc).__name__}: {exc}")


def probe_quality_gate(client_path) -> list[str]:
    """issue 303 D2 tool quality gate over probe clients (STATIC source check,
    no execution): a strict-era probe (``LIVENESS_CONTRACT = 2`` declared)
    that never emits the liveness marker FAILS the gate — by construction
    every one of its results would route infra-dead, so it must not burn a
    cadence round pretending to measure. Legacy clients (no declaration)
    are tolerated: their records keep the legacy era (versioned migration).

    Returns the violation list ([] = pass). Missing client -> [] (nothing
    registered to judge — the cadence's own client_not_registered face
    owns that signal)."""
    path = Path(client_path) if client_path is not None else None
    if path is None or not path.exists():
        return []
    source = path.read_text(encoding="utf-8", errors="replace")
    if not re.search(rf"^\s*{LIVENESS_CONTRACT_NAME}\s*=\s*"
                     rf"{LIVENESS_CONTRACT_V2}\b", source, re.MULTILINE):
        return []  # legacy era — tolerated, records stay legacy-shaped
    if LIVENESS_MARKER not in source:
        return [f"strict-era probe declares {LIVENESS_CONTRACT_NAME}="
                f"{LIVENESS_CONTRACT_V2} but never emits the liveness marker "
                f"key {LIVENESS_MARKER!r} — every result would route "
                f"infra-dead (issue 303 D2); emit "
                f"{LIVENESS_MARKER}: '{LIVENESS_ALIVE}' in compute() "
                f"results or drop the declaration"]
    return []


# ---------------------------------------------------------------- checking

def _stage_divergence(observed: dict, expected_stages: dict) -> str | None:
    """#146: first stage whose output differs from the case's expected
    stage value — or an expected stage the client never produced (a
    missing stage output differs from its expected value). Pure."""
    for stage, value in observed.items():
        if stage in expected_stages and value != expected_stages[stage]:
            return str(stage)
    for stage in expected_stages:
        if stage not in observed:
            return str(stage)
    return None


def _finalize_row(row: dict, observed: list, pending_entries: int,
                  strict: bool, proved_alive: bool | None) -> dict:
    """issue 303 D2 single classification exit (module-level pure-over-fresh-row
    so check_case keeps its branch budget). ``proved_alive`` None = the
    probe produced no result dict at all (crash / bad params / non-dict).

    Strict era: a probe that did not prove liveness routes INFRA — pending,
    never business pass/fail; the forensic record of what the dead
    instrument OUTPUT is kept (repair-relevant), only the verdict is
    voided. Legacy era and marker-present rows classify exactly as before
    (the pre-issue 303 byte-equivalent path); a no-result row keeps the pending
    early-return shape it always had."""
    if strict:
        row["liveness"] = "present" if proved_alive else "absent"
        if not proved_alive:
            row["status"] = "pending"  # infra: no evidence, never pass/fail
            return row
    if proved_alive is not None:
        if row["failures"]:
            row["status"] = "fail"
        elif not observed or pending_entries:
            row["status"] = "pending"  # observations still owed — not pass
        else:
            row["status"] = "pass"
    return row


def check_case(case: dict, compute: Compute | None) -> dict:
    """One case -> {"status", "pending_entries", "instrumented", "failures",
    "error", "forensics"} (+ ``liveness`` on strict-era rows, issue 303 D2).

    status: fail (observed entry mismatched) > pending (no client / client
    crash / nothing observed / scaffold entries owed) > pass (every observed
    entry matches and nothing is owed). "Unknown" is never "pass" (#108 A).

    issue 303 D2 — strict-era routing: a probe that declared
    ``LIVENESS_CONTRACT = 2`` must prove liveness by carrying
    ``liveness_marker: "alive"`` in its result dict. Marker-absent routes
    INFRA, never business: the row stamps ``liveness: "absent"``, the
    status is pending (NO evidence — not pass, not fail), and run() emits
    the ``probe_infra_dead`` repair item. Marker-present classifies exactly
    as before. Legacy-era probes (no declaration) produce rows WITHOUT the
    field — the era stamp; their records classify exactly as pre-issue 303.

    #146 forensics (additive): params_used / meta / mismatches / stages /
    divergence_point — the settlement records HOW it was won or lost; see
    the module docstring for the full contract."""
    expected = case["expected"]
    pending_entries = sum(1 for e in expected if e["pending"])
    observed = [e for e in expected if not e["pending"]]
    forensics: dict = {"params_used": {}, "meta": {}, "mismatches": [],
                       "stages": {}, "divergence_point": None}
    row = {"status": "pending", "pending_entries": pending_entries,
           "instrumented": False, "failures": [], "error": None,
           "forensics": forensics}
    if compute is None:
        return row  # no probe injected — honest unknown, NOT a dead probe
    row["instrumented"] = True
    strict = getattr(compute, "_liveness_contract", 1) >= LIVENESS_CONTRACT_V2

    def _finish(proved_alive: bool | None) -> dict:
        return _finalize_row(row, observed, pending_entries, strict,
                             proved_alive)

    # crash containment (base behavior, #146 review r1-2): a non-mapping
    # params is a per-case error, never a whole-run crash
    try:
        params = dict(case["params"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"
        return _finish(None)
    # #146 snapshot BEFORE the call (review r1-3): the forensic record holds
    # the derivation INPUT — a client that mutates its argument cannot
    # corrupt params_used
    forensics["params_used"] = dict(params)
    try:
        out = compute(params)
    except Exception as exc:  # noqa: BLE001 — a crash is a verdict of "unknown"
        row["error"] = f"{type(exc).__name__}: {exc}"
        return _finish(None)
    if not isinstance(out, dict):
        row["error"] = f"client returned {type(out).__name__}, expected dict"
        return _finish(None)
    meta = out.get("meta")
    if isinstance(meta, dict):
        forensics["meta"] = meta
    stages = out.get("stages")
    if isinstance(stages, dict):
        forensics["stages"] = stages
        forensics["divergence_point"] = _stage_divergence(
            stages, case.get("expected_stages")
            if isinstance(case.get("expected_stages"), dict) else {})
    for e in observed:
        if out.get(e["field"]) != e["value"]:
            row["failures"].append(
                f"{e['field']}: expected {e['value']!r}, got "
                f"{out.get(e['field'])!r}")
            forensics["mismatches"].append(
                {"field": e["field"], "expected": e["value"],
                 "actual": out.get(e["field"])})
    return _finish(out.get(LIVENESS_MARKER) == LIVENESS_ALIVE)


# ---------------------------------------------------------------- mutation

def _perturb(value):
    """A value GUARANTEED different from the input (deterministic)."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    if isinstance(value, float):
        return value + 1.0
    if isinstance(value, str):
        return value + "#mutated"
    if isinstance(value, list):
        return list(reversed(value))
    if isinstance(value, dict):
        return dict(value, mutated=True)
    if value is None:
        return "mutated"
    return f"{value!r}#mutated"


def _mutated_client(compute: Compute, mut: dict,
                    swap_partner: str | None) -> Compute:
    """A reference-BAD client: compute(), then perturb ONE declared field of
    its output (swap = transpose with the partner field, falling back to a
    changed value when no partner is available; omit = drop the field;
    change = _perturb). Output-only mutation, fixed case params: any verdict
    change is attributable to the declared field (#108 half B)."""
    field, kind = mut["field"], mut["kind"]

    def bad(params: dict) -> dict:
        out = dict(compute(params))
        if field not in out:
            return out  # nothing to mutate -> the case judges as-is
        if kind == "omit":
            out.pop(field)
        elif kind == "swap" and swap_partner and swap_partner in out \
                and out[swap_partner] != out[field]:
            out[field], out[swap_partner] = out[swap_partner], out[field]
        else:
            out[field] = _perturb(out[field])
        return out
    # issue 303 D2: the mutation wrapper inherits the probe's liveness-contract
    # era, so a strict probe's mutation self-test routes the same way its
    # real results would (marker propagates through the dict() copy).
    bad._liveness_contract = getattr(compute, "_liveness_contract", 1)
    return bad


def mutation_pass(cases: list[dict], compute: Compute | None) -> dict:
    """--mutation: every declared mutation MUST turn its case red. A case
    that stays green under ALL its declared mutations observes nothing its
    author claims distinguishes it -> ``low_discriminativity`` (#108 B)."""
    result: dict = {"mutations": {}, "low_discriminativity": []}
    if compute is None:
        return result  # no live instrumentation -> nothing to discriminate
    for case in cases:
        decls = case["mutations"]
        if not decls:
            continue
        observed = [e["field"] for e in case["expected"] if not e["pending"]]
        rows = []
        for m in decls:
            partner = next((f for f in observed if f != m["field"]), None)
            row = check_case(case, _mutated_client(compute, m, partner))
            rows.append({"field": m["field"], "kind": m["kind"],
                         "red": row["status"] == "fail"})
        result["mutations"][case["id"]] = rows
        if rows and all(not r["red"] for r in rows) \
                and check_case(case, compute)["status"] == "pass":
            result["low_discriminativity"].append(case["id"])
    return result


# ------------------------------------------------------------------ report

def run(cases_dir, client_path, *, mutation: bool = False) -> dict:
    """Run the whole case set. No client -> ALL pending (never green).

    #146: retired cases are reported, not run — they left the acceptance
    net (load_cases skips them), so counts cover ACTIVE cases only."""
    cases_dir = Path(cases_dir)
    cases = load_cases(cases_dir)
    compute = load_client(client_path)
    rows = {c["id"]: check_case(c, compute) for c in cases}
    counts = {"red": 0, "green": 0, "pending": 0}
    for row in rows.values():
        counts[{"fail": "red", "pass": "green",
                "pending": "pending"}[row["status"]]] += 1
    # #157: one observation event per case result row (post-verdict, silent
    # fail-open) — <ws> is the load_cases root (<ws>/oracle/cases).
    # issue 303 D2: an infra row additionally emits its probe_infra_dead repair
    # item (routing only — auto-repair is out of scope).
    ws = cases_dir.parent.parent
    for cid, row in rows.items():
        _emit_observation(ws, cid, row)
        if row.get("liveness") == "absent":
            _emit_infra_dead(ws, cid, "marker_absent", row)
    return {
        "schema": SCHEMA_ID,
        "cases_dir": str(cases_dir),
        "client": str(client_path) if compute is not None else None,
        "cases": rows,
        "counts": counts,
        "retired": retired_case_ids(cases_dir),
        "mutation": mutation_pass(cases, compute)
        if (compute is not None and mutation) else None,
    }


def write_status(ws, report: dict) -> Path:
    """Atomic write of the convergence-convention verdict file. `cases` rows
    are narrowed to the three fields the DRAIN probe reads. The doc is
    sealed at write (the learning-channel seal, additive ``seal`` key
    only): armed, the learning faces refuse an unsealed status file, so
    the canonical writer is the only shape the Φ oracle dim accepts.
    Unarmed the doc lands byte-identical to the legacy shape."""
    from rlvr.learning_seal import sign_row  # noqa: PLC0415 — lazy sibling
    path = Path(ws).joinpath(*STATUS_REL)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = sign_row({
        "schema": SCHEMA_ID,
        "cases": {cid: {"status": r["status"],
                        "pending_entries": r["pending_entries"],
                        "instrumented": r["instrumented"]}
                  for cid, r in report["cases"].items()},
        "low_discriminativity": list(
            (report.get("mutation") or {}).get("low_discriminativity") or []),
        "counts": report["counts"],
    })
    return atomic_write_text(
        path, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


# -------------------------- #157 algorithm event log -----------------------

def _report_fingerprint(report: dict) -> str:
    """#157 posterior_update trigger fingerprint: the hash of the report
    that produced the observation — WHICH run moved the belief.

    Client ``meta``/``stages`` ride the report verbatim (review r1-157
    HIGH), so sort_keys can hit mixed-type mapping keys — degrade to
    insertion-order serialization (still deterministic for a given report
    object) instead of raising into the caller."""
    try:
        payload = json.dumps(report, sort_keys=True, ensure_ascii=False,
                             default=repr)
    except (TypeError, ValueError):
        payload = json.dumps(report, ensure_ascii=False, default=repr)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _emit_posterior_update(ws, case_id: str, before: tuple,
                           after: tuple, report: dict) -> None:
    """#157: one ``posterior_update`` event per REAL verdict — alpha/beta
    BEFORE -> AFTER plus the trigger fingerprint (the report hash), so
    belief evolution is replayable from the event tail. SILENT FAIL-OPEN:
    the fingerprint build AND the emit both live inside the try — a crash
    here never touches the state write (record_posteriors's contract is
    unchanged — the emit is additive)."""
    try:
        from kunglao_log import emit
        trigger = _report_fingerprint(report)
        emit(ws, actor="oracle_runner", action="posterior_update",
             detail=json.dumps(
                 {"case_id": case_id,
                  "alpha_before": before[0], "beta_before": before[1],
                  "alpha_after": after[0], "beta_after": after[1],
                  "trigger_fingerprint": trigger},
                 sort_keys=True, ensure_ascii=False))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("_emit_posterior_update", f"{type(exc).__name__}: {exc}")


def _emit_observation(ws, case_id: str, row: dict) -> None:
    """#157: one ``observation`` event per case result row — case_id/status
    + the #146 forensics summary class (mismatch field names for fail,
    derivation presence for pass). The reward signal's event face: whether
    the observation layer fired AT ALL is auditable. SILENT FAIL-OPEN."""
    try:
        from kunglao_log import emit
        fore = row.get("forensics") or {}
        mismatches = fore.get("mismatches") or []
        payload = {
            "case_id": case_id,
            "status": row.get("status"),
            "forensics": {
                "mismatch_fields": [m.get("field") for m in mismatches
                                    if isinstance(m, dict)],
                "has_derivation": bool(fore.get("stages")),
                "divergence_point": fore.get("divergence_point"),
            },
        }
        # issue 303 D2: strict-era rows carry the liveness stamp on the event
        # face too. Legacy rows (no field) keep their byte-shape — the
        # field's ABSENCE on old event rows is the era mark, never re-read
        # as infra.
        if row.get("liveness"):
            payload["liveness"] = row["liveness"]
        emit(ws, actor="oracle_runner", action="observation",
             detail=json.dumps(payload, sort_keys=True, ensure_ascii=False,
                               default=repr))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("_emit_observation", f"{type(exc).__name__}: {exc}")


# ------------------- settlement -> PQ categorical face ---------------------

_PQ_UPDATE_KEY = "pq_update"      # optional case-YAML declaration block
_TASK_SPEC_FILE = "task_spec.yaml"


def _parse_pq_update(decl) -> tuple[dict, str | None]:
    """Validate a `pq_update:` declaration. Returns (faces, error):
    faces = {"green_up": [(name, strength)], "red_up": [...],
    "eliminate_on_pass": [name], "eliminate_on_fail": [name]} in
    declaration order (design D4: declarations, never inference)."""
    if not isinstance(decl, dict):
        return {}, "pq_update must be a mapping"
    faces: dict[str, list] = {"green_up": [], "red_up": [],
                              "eliminate_on_pass": [], "eliminate_on_fail": []}
    for face, kind in (("green_up", "evidence"), ("red_up", "evidence")):
        block = decl.get(face) or {}
        if not isinstance(block, dict):
            return {}, f"pq_update.{face} must be a candidate -> strength mapping"
        for name, strength in block.items():
            try:
                fs = float(strength)
            except (TypeError, ValueError):
                return {}, (f"pq_update.{face}[{name!r}]: strength is "
                            f"not a number")
            if fs != fs or fs in (float("inf"), float("-inf")) or fs < 0.0:
                return {}, (f"pq_update.{face}[{name!r}]: strength must "
                            f"be finite and >= 0")
            faces[face].append((str(name), fs))
    for face in ("eliminate_on_pass", "eliminate_on_fail"):
        block = decl.get(face) or []
        if not isinstance(block, list):
            return {}, f"pq_update.{face} must be a list of candidate names"
        faces[face].extend(str(n) for n in block)
    return faces, None


def _load_pq_declarations(ws) -> dict[str, dict]:
    """Settlement-side read: case_id -> {target_pq, pq_update} from the
    case YAMLs —
    tolerant per file (the priority_ratio._load_oracle_cases read shape):
    an unreadable/wrong-shaped doc is no declaration, never a refusal
    into the settlement path (design D4 — admission lints are
    load_cases' business; this is the settlement-side reader)."""
    cases_dir = Path(ws).joinpath(*CASES_REL)
    out: dict[str, dict] = {}
    if not cases_dir.is_dir():
        return out
    for p in sorted(cases_dir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except (yaml.YAMLError, UnicodeDecodeError, OSError,
                RecursionError) as exc:
            warn("_load_pq_declarations",
                 f"{p.name}: {type(exc).__name__}: {exc}")
            continue
        if not isinstance(doc, dict):
            continue
        cid = str(doc.get("id") or p.stem).strip()
        if not cid:
            continue
        out[cid] = {
            "target_pq": str(doc.get("target_pq") or "").strip(),
            "pq_update": doc.get(_PQ_UPDATE_KEY),
        }
    return out


def ensure_pq(led, ws, pq_id: str):
    """Get-or-seed the situational categorical for pq_id (design
    D5). An existing categorical is returned as-is — NEVER reseeded
    (idempotent; the plan_epistemics mint-time writer may have
    landed it first). Absent -> seeded uniform over the task_spec
    `primary_questions[]` entry whose id == pq_id with a non-empty
    candidates list, and stored into led.pqs. No task_spec entry ->
    None (the caller annotates the skip)."""
    import posteriors_case as po
    pq = led.pqs.get(pq_id)
    if pq is not None:
        return pq
    spec_path = Path(ws) / _TASK_SPEC_FILE
    if not pq_id or not spec_path.exists():
        return None
    try:
        doc = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(doc, dict) \
            or not isinstance(doc.get("primary_questions"), list):
        return None
    for item in doc["primary_questions"]:
        if not isinstance(item, dict) \
                or str(item.get("id") or "").strip() != pq_id:
            continue
        cands = item.get("candidates")
        if not isinstance(cands, list) or not cands:
            return None
        names = [str(c).strip() for c in cands if str(c).strip()]
        if not names:
            return None
        pq = po.PQCategorical(pq_id, {n: 1.0 for n in names})
        led.pqs[pq_id] = pq
        return pq
    return None


def apply_pq_event(pq, channel: str, name: str,
                   strength: float | None = None) -> dict:
    """Snapshot H, apply ONE update_* event, measure — the caller-
    owned measurement the spike pinned (update_* mutate in place, return
    None). delta_h_bits = h_before − h_after is SIGNED information gain
    (negative = softening, EXP-3b); h_standing_bits is the post-event
    standing entropy as a separate field (design D2 — priority_ratio's
    local `dh` is this same function's STANDING value, never share a
    field). Raises nothing (designs D1/D3): an unknown candidate or the
    settled-PQ guard is a {"status": "skipped", "reason": ...} record —
    bookkeeping never crashes the reward path."""
    h_before = pq.entropy()
    record = {"channel": channel, "name": name, "strength": strength,
              "h_before_bits": round(h_before, 6),
              "h_after_bits": round(h_before, 6), "delta_h_bits": 0.0,
              "h_standing_bits": round(h_before, 6),
              "status": "applied", "reason": None}
    try:
        if channel == "eliminate":
            if name not in pq.probs:
                record.update(status="skipped", reason=(
                    f"unknown candidate {name!r} for pq {pq.pq_id!r}"))
                return record
            nonzero = sum(1 for v in pq.probs.values() if v > 0.0)
            if nonzero <= 1:
                record.update(status="skipped", reason=(
                    "pq already settled — single surviving candidate "
                    "cannot be eliminated"))
                return record
            pq.update_eliminate(name)
        elif channel == "evidence":
            if name not in pq.probs:
                record.update(status="skipped", reason=(
                    f"unknown candidate {name!r} for pq {pq.pq_id!r}"))
                return record
            pq.update_evidence(name, float(strength))
        else:
            record.update(status="skipped",
                          reason=f"unknown pq event channel {channel!r}")
            return record
    except (KeyError, ValueError) as exc:  # library-side refusal, annotated
        record.update(status="skipped",
                      reason=f"{type(exc).__name__}: {exc}")
        return record
    h_after = pq.entropy()
    record["h_after_bits"] = round(h_after, 6)
    record["delta_h_bits"] = round(h_before - h_after, 6)
    record["h_standing_bits"] = round(h_after, 6)
    return record


def _emit_pq_update(ws, record: dict) -> None:
    """One ``pq_posterior_update`` event per applied/skipped PQ
    settlement event (registered EMIT_ACTIONS word) — the event tail
    makes every ΔH and every fail-open skip auditable. SILENT FAIL-OPEN:
    the emit lives inside the try — observability never disturbs reward
    (same posture as _emit_posterior_update)."""
    try:
        from kunglao_log import emit
        payload = {k: record[k] for k in
                   ("case_id", "pq_id", "channel", "name", "strength",
                    "h_before_bits", "h_after_bits", "delta_h_bits",
                    "h_standing_bits", "status", "reason") if k in record}
        emit(ws, actor="oracle_runner", action="pq_posterior_update",
             detail=json.dumps(payload, sort_keys=True,
                               ensure_ascii=False, default=repr))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("_emit_pq_update", f"{type(exc).__name__}: {exc}")


def record_pq_updates(ws, report: dict, led) -> list[dict]:
    """The settlement-side writer of ledger.pqs. For every settled
    case (verdict pass/fail) with a `target_pq` + `pq_update:`
    declaration: get-or-seed the categorical (ensure_pq), apply the
    declared events per the verdict face (evidence events first, then
    eliminations — pinned deterministic order, design D4), record the
    signed ΔH per event and emit one pq_posterior_update event per
    event. Mutates led.pqs IN PLACE; saving is the caller's business
    (record_posteriors batches both faces into one atomic save).
    Returns the per-event records (applied + skipped)."""

    def _stamped(record: dict, cid: str, pq_id: str) -> dict:
        record["case_id"] = cid
        record["pq_id"] = pq_id
        _emit_pq_update(ws, record)
        return record

    declarations = _load_pq_declarations(ws)
    if not declarations:
        return []
    records: list[dict] = []
    # issue 303 D2: same settle-filter as the Bernoulli face — infra rows are
    # not observations on ANY posterior surface.
    settled = _settled_rows(report)
    for cid in sorted(declarations):
        if cid not in settled:
            continue  # pending/unknown is not an observation (pending is
        # the honest unknown — it never touches a posterior)
        info = declarations[cid]
        pq_id = info["target_pq"]
        if not pq_id:
            continue  # no target face -> no PQ bookkeeping for this case
        decl = info["pq_update"]
        if decl is None:
            continue  # no pq_update declaration -> no PQ bookkeeping
        faces, error = _parse_pq_update(decl)
        if error is not None:
            records.append(_stamped(
                {"channel": "declaration", "name": None, "strength": None,
                 "h_before_bits": 0.0, "h_after_bits": 0.0,
                 "delta_h_bits": 0.0, "h_standing_bits": 0.0,
                 "status": "skipped", "reason": error}, cid, pq_id))
            continue
        # _settled_rows maps cid -> passed (bool); True == the pass face
        face = "green_up" if settled[cid] else "red_up"
        eliminations = ("eliminate_on_pass" if settled[cid]
                        else "eliminate_on_fail")
        events = ([("evidence", n, s) for n, s in faces[face]]
                  + [("eliminate", n, None)
                     for n in faces[eliminations]])
        if not events:
            continue  # declaration present, nothing armed for this verdict
        pq = ensure_pq(led, ws, pq_id)
        if pq is None:
            records.append(_stamped(
                {"channel": "seed", "name": None, "strength": None,
                 "h_before_bits": 0.0, "h_after_bits": 0.0,
                 "delta_h_bits": 0.0, "h_standing_bits": 0.0,
                 "status": "skipped", "reason": (
                     f"no categorical for pq {pq_id!r} and no task_spec "
                     f"candidates to seed it from")}, cid, pq_id))
            continue
        for channel, name, strength in events:
            record = apply_pq_event(pq, channel, name, strength)
            records.append(_stamped(record, cid, pq_id))
    return records


def record_posteriors(ws, report: dict) -> Path | None:
    """#106 reuse: a REAL verdict (pass/fail) is one Bernoulli observation on
    the case's CasePosterior (green -> alpha+1 / red -> beta+1). Pending is
    not an observation — no update, no ledger touch. A missing ledger
    starts empty; an unreadable or incomplete one REFUSES the update with
    a ValueError and nothing is applied. The read-modify-save interval
    holds the workspace's process lock (``PosteriorLedger.for_update``),
    so a verdict never replaces another writer's update with an older
    snapshot.

    #157: each update additionally emits one ``posterior_update`` event
    (alpha/beta before -> after + the trigger fingerprint). ADDITIVE ONLY —
    the ledger delta and the return value are exactly the pre-#157 ones.

    Settlement-PQ (the delta_h writer): the same load now ALSO drives the
    PQ-categorical settlement face (record_pq_updates); both faces land in
    one atomic ledger save, return value unchanged."""
    import posteriors_case as po
    # issue 303 D2: _settled_rows drops infra rows — a dead instrument never
    # feeds Beta(alpha, beta) as a red (or green) observation.
    updates = _settled_rows(report)
    if not updates:
        return None
    with po.PosteriorLedger.for_update(ws) as led:
        for cid, passed in updates.items():
            cp = led.cases.get(cid) or po.CasePosterior(cid)
            before = (cp.alpha, cp.beta)
            cp.update(passed)
            led.cases[cid] = cp
            _emit_posterior_update(ws, cid, before, (cp.alpha, cp.beta), report)
        record_pq_updates(ws, report, led)  # ΔH face, same save
        return led.save(ws)


# ------------------------------------------------- #146 case abandonment

def _armed_case_count(cases_dir: Path) -> int:
    """Cases still in the acceptance net (not retired)."""
    cases_dir = Path(cases_dir)
    if not cases_dir.is_dir():
        return 0
    total = 0
    for p in sorted(cases_dir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError, OSError,
                RecursionError) as exc:
            warn("_armed_case_count",
                 f"{p.name}: {type(exc).__name__}: {exc}")
            continue
        if isinstance(doc, dict) and str(doc.get("status") or "").strip() \
                != RETIRED_CASE_STATUS:
            total += 1
    return total


def _emit_coverage_decreased(ws, case_id: str, before: int, after: int) -> None:
    """#146 coverage-drop WARN: retiring shrank the acceptance net. The
    word is a registered EMIT_ACTIONS member (the #459 controlled
    vocabulary); fail-open — telemetry never breaks a retirement."""
    try:
        from kunglao_log import emit
        emit(ws, actor="oracle_runner",
             action="acceptance_coverage_decreased",
             detail=(f"case={case_id} armed_cases={after} (was {before}) — "
                     f"acceptance coverage decreased"))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("_emit_coverage_decreased", f"{type(exc).__name__}: {exc}")


def retire_case(ws, case_id: str, *, attribution_class: str,
                disconfirmation: str, replacement: str) -> dict:
    """#146 case-abandonment protocol: retire a case, append-only, with
    the structured justification — or loud refusal.

    REQUIRED justification (anything less -> OracleCaseError, nothing
    written):
      - attribution_class: one of RETIREMENT_ATTRIBUTION_CLASSES (closed
        taxonomy: implementation-wrong | case-wrong | client-wrong |
        channel-wrong | capture-obsolete);
      - disconfirmation: the alternatives were argued away (text);
      - replacement: re-capture / re-derive / successor plan (text).

    The case file keeps everything it had (append-only): ``status:
    retired`` and the ``retirement`` block are ADDED. Retiring an
    already-retired case is refused (one transition, append-only). The
    armed-case count drop fires the acceptance_coverage_decreased WARN.

    Returns the retirement record; raises OracleCaseError on refusal."""
    cases_dir = Path(ws).joinpath(*CASES_REL)
    if not cases_dir.is_dir():
        raise OracleCaseError(f"no case set under {cases_dir} — nothing to "
                              f"retire")
    wanted = str(case_id or "").strip()
    target: Path | None = None
    doc: dict | None = None
    for p in sorted(cases_dir.glob("*.yaml")):
        try:
            candidate = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError, OSError,
                RecursionError) as exc:
            warn("retire_case",
                 f"{p.name}: {type(exc).__name__}: {exc}")
            continue
        if not isinstance(candidate, dict):
            continue
        cid = str(candidate.get("id") or p.stem).strip()
        if cid == wanted:
            target, doc = p, candidate
            break
    if target is None or doc is None:
        raise OracleCaseError(f"no case {wanted!r} under {cases_dir} — "
                              f"nothing to retire")
    if str(doc.get("status") or "").strip() == RETIRED_CASE_STATUS:
        raise OracleCaseError(f"case {wanted!r} is already retired — "
                              f"retirement is a one-way append-only "
                              f"transition (#146)")
    attribution_class = str(attribution_class or "").strip()
    disconfirmation = str(disconfirmation or "").strip()
    replacement = str(replacement or "").strip()
    if attribution_class not in RETIREMENT_ATTRIBUTION_CLASSES:
        raise OracleCaseError(
            f"case {wanted!r}: attribution_class {attribution_class!r} is "
            f"not in the closed taxonomy "
            f"({', '.join(RETIREMENT_ATTRIBUTION_CLASSES)}) — a retirement "
            f"without attribution is a silent abandonment (#146)")
    if not disconfirmation:
        raise OracleCaseError(
            f"case {wanted!r}: retirement needs `disconfirmation` — the "
            f"alternatives must be argued away before the case is "
            f"abandoned (#146)")
    if not replacement:
        raise OracleCaseError(
            f"case {wanted!r}: retirement needs `replacement` — the "
            f"acceptance-net hole must have a re-capture / re-derive / "
            f"successor plan (#146)")
    armed_before = _armed_case_count(cases_dir)
    doc["status"] = RETIRED_CASE_STATUS
    doc["retirement"] = {
        "attribution_class": attribution_class,
        "disconfirmation": disconfirmation,
        "replacement": replacement,
        "retired_at": utc_now_iso(),
    }
    atomic_write_text(
        target, yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))
    armed_after = _armed_case_count(cases_dir)
    if armed_after < armed_before:
        _emit_coverage_decreased(ws, wanted, armed_before, armed_after)
    return {"case_id": wanted, "status": RETIRED_CASE_STATUS,
            "retirement": dict(doc["retirement"]),
            "armed_cases_before": armed_before,
            "armed_cases_after": armed_after}


# --------------------------------------------------------------------- CLI

def _human(report: dict) -> str:
    lines = [f"=== ORACLE RUN: {report['counts']['green']} green / "
             f"{report['counts']['red']} red / "
             f"{report['counts']['pending']} pending "
             f"(client: {report['client'] or 'NONE — all pending'}) ==="]
    for cid, row in report["cases"].items():
        mark = {"pass": "PASS", "fail": "FAIL",
                "pending": "PEND"}[row["status"]]
        lines.append(f"  [{mark}] {cid} "
                     f"(pending_entries={row['pending_entries']})")
        for f in row["failures"]:
            lines.append(f"         {f}")
        if row["error"]:
            lines.append(f"         error: {row['error']}")
        fore = row.get("forensics") or {}
        if fore.get("divergence_point"):
            lines.append(f"         divergence@{fore['divergence_point']} "
                         f"(stages: {fore.get('stages')})")
        if fore.get("meta"):
            lines.append(f"         meta: {fore['meta']}")
    if report.get("retired"):
        lines.append(f"  [RETIRED, not run] {', '.join(report['retired'])}")
    mut = report.get("mutation") or {}
    for cid, rows in (mut.get("mutations") or {}).items():
        for r in rows:
            lines.append(f"  [MUT] {cid}: {r['field']} {r['kind']} -> "
                         f"{'RED (discriminates)' if r['red'] else 'STAYED GREEN'}")
    for cid in (mut.get("low_discriminativity") or []):
        lines.append(f"  [LOW-DISCRIMINATIVITY] {cid}: green under every "
                     f"declared mutation — the case observes nothing its "
                     f"author claims distinguishes it; strengthen the case "
                     f"or revise its mutation set")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="oracle_runner.py",
        description="kunglao-agent oracle runner — red/green verdicts + "
                    "mutation-must-fail self-test (#108)")
    ap.add_argument("workspace", help="workspace root")
    ap.add_argument("--client", default=None,
                    help="client module path (default: <ws>/oracle/client.py "
                         "when present; without a client every case is pending)")
    ap.add_argument("--mutation", action="store_true",
                    help="run the mutation-must-fail pass over each case's "
                         "declared mutations (flag low_discriminativity)")
    ap.add_argument("--json", action="store_true",
                    help="machine-readable report on stdout")
    # #146 case-abandonment face
    ap.add_argument("--retire", metavar="CASE_ID", default=None,
                    help="#146: retire a case (append-only status: retired "
                         "in its case file) — requires the structured "
                         "justification flags below")
    ap.add_argument("--attribution-class", default=None,
                    help="#146 retirement taxonomy: implementation-wrong | "
                         "case-wrong | client-wrong | channel-wrong | "
                         "capture-obsolete")
    ap.add_argument("--disconfirmation", default=None,
                    help="#146 retirement: how the alternative attributions "
                         "were argued away")
    ap.add_argument("--replacement", default=None,
                    help="#146 retirement: re-capture / re-derive / "
                         "successor-case plan for the coverage hole")
    args = ap.parse_args(argv)

    ws = Path(args.workspace)
    cases_dir = ws.joinpath(*CASES_REL)

    # #146 case-abandonment face: retire before any run face (a refusal
    # never touches the status file or the posteriors). `is not None` — an
    # empty --retire value must refuse loudly, never fall through to a run
    # face (review r1-5).
    if args.retire is not None:
        try:
            rec = retire_case(
                ws, args.retire,
                attribution_class=args.attribution_class or "",
                disconfirmation=args.disconfirmation or "",
                replacement=args.replacement or "")
        except OracleCaseError as exc:
            print(f"oracle_runner: RETIRE REFUSED — {exc}", file=sys.stderr)
            return 2
        print(json.dumps(rec, ensure_ascii=False, indent=2, default=repr))
        return 0

    if not cases_dir.is_dir():
        print(f"oracle_runner: no {cases_dir} — nothing to bless "
              f"(no status written)", file=sys.stderr)
        return 0
    try:
        load_cases(cases_dir)  # lint refusal: loud, before any IO
    except OracleCaseError as exc:
        print(f"oracle_runner: REFUSED — {exc}", file=sys.stderr)
        return 2
    client = args.client
    if client is None:
        default_client = ws.joinpath(*DEFAULT_CLIENT_REL)
        client = str(default_client) if default_client.exists() else None
    report = run(cases_dir, client, mutation=args.mutation)
    write_status(ws, report)
    record_posteriors(ws, report)
    # default=repr (#146): forensics carry raw client values — a
    # non-JSON-serializable client output must never crash the report face
    print(json.dumps(report, ensure_ascii=False, indent=2, default=repr)
          if args.json else _human(report))
    return 1 if report["counts"]["red"] else 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
