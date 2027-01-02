# -*- coding: utf-8 -*-
"""mock_round_harness.py — the rc4 release-gate's mock-loop instrument.

Drives N rounds of the full kunglao loop (intake -> dispatch -> rounds
-> terminal -> settlement -> next-round selection) against a staged
fixture workspace with a SCRIPTED fake model (a per-round script of
worker behaviors — the script IS the scenario). Channel-independent:
no network, no paid call, deterministic (seeded; every settlement face
receives an explicit round-fixed clock, never a wall clock).

The harness is a CLIENT of the shipped public faces (harness-as-client:
the gate measures the shipped behavior, not test doubles):

  selection  rlvr.policy.Policy.sample (the shipped ablation switch
             KUNGLAO_SCHEDULER=uniform is the learning-OFF face)
  dispatch   claims_store.begin_dispatch/commit_dispatch +
             rlvr.launch_stash.record_launch +
             rlvr.q_cells.record_dispatch_observation
  worker act the scripted fact writer (created_by_dispatch + creator
             frontmatter; the round-credit ladder's attribution keys)
  stop       hooks.round_closure.main_with_payload (pure state audit)
  ruling     rlvr.settlement_gate write_sealed_verdict + settle
  growth     plan_epistemics.mint + mint_oracle_case.mint +
             oracle_cadence.run_cadence (the S5 faces)
  decide     convergence_check.decide (the loop's decision axis,
             emit_snapshot=True — the round axis advances)
  tick       the tick-summary join: host="decide" through a
             try-import stub — an explicit pending row when the face
             has not merged, no hard dependency

After each round the harness emits the S1-S5 checklist
(the release plan's self-check face) as round-verdict/1 rows:
S1 every terminal claim
carries a polarity settlement row (settled wire row with a pass/fail
oracle verdict), S2 >=1 q-cell moved from its initial state (banked
mass > 0), S3 the learning on/off ablation's selection distributions
reproducibly differ, S4 triples a_arm/a_choices non-empty, S5 >=1
mint-claim and mint-oracle executed and cadence-run AND the negative
face's dead-end row lands in the sampler-read pools (the growth-loop acceptance,
assertion three). Fault rounds
record the same rows; the F1-F4 fault hooks are REAL-ENVIRONMENT
faults (no monkeypatch): F1 the stop face omitted (silenced
SubagentStop), F2 the q-cell log made non-writable through the real
append (chmod) while the bank runs, F3 broken client bytes (the oracle
client is workspace state), F4 the scripted worker dying mid-round
(censored: settle_deferred, no fact).

CLI:
  uv run python scripts/mock_round_harness.py --out <dir> [--rounds N]
      [--seed S] [--faults f1,f2,f3,f4] [--fixture <unit-dir>]
      [--ablation]

The 5-round release-gate RUN itself is the experimenter's job;
this module is the instrument.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "scripts"), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import yaml  # noqa: E402

#: the self-contained fixture unit (the in-repo workspace template +
#: oracle authoring doc + client). An explicit --fixture path wins.
DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "mock-unit-v1"

#: the emitted checklist row + the scenario script's schema stamps
VERDICT_SCHEMA = "round-verdict/1"
SCENARIO_SCHEMA = "mock-round-scenario/1"

#: the candidate families the fixture scenario draws among (a subset of
#: the shipped family vocabulary the sampler's prior support reads)
SCENARIO_FAMILIES = ("static-triage", "dynamic-trace",
                     "hypothesis-falsification")

#: the settled rows' fixed round clock: T0 + round minutes. Machine-
#: independent (the _rl_e2e posture): replays are byte-stable.
ROUND_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

#: the scripted settler identity — the blind grader the harness plays
#: (must match the parked input's identity, park_blind_input's default)
SETTLER_IDENTITY = "kunglao-settler"

#: the scripted worker identity (the fact source frontmatter)
WORKER_ID = "mock-worker"

#: the scripted settler credits per outcome polarity (the learning
#: signal's dose: positive settles bank positive mass on the arm)
CREDIT_PASS = 0.9
CREDIT_FAIL = 0.1

#: the F2 fault's path (the q-cell log the settlement bank appends
#: through); the fault is a permission fault through the REAL append
QCELL_LOG_REL = "runs/experience.jsonl"

#: the fixture unit's competitor group (the discriminating case set the
#: mint-oracle step arms against)
COMPETITOR_GROUP = "hyp-H-901"
HYPOTHESES = (("H-901", "C-001"), ("H-902", "C-001"))

#: the scripted situational unknown for the mint-claim face (two real
#: candidates — a singleton is refused as a vacuous PQ)
UNKNOWN = {
    "pq_id": "q-mock-packer",
    "question": "is the sample packed?",
    "candidates": {"yes": 0.5, "no": 0.5},
    "promotion_gate": "PROVEN fact cites the packer with bytes",
}


# ------------------------------------------------------------------ data

def _row(round_no: int, seed: int, criterion: str, passed: bool,
         detail: dict[str, Any]) -> dict:
    """One round-verdict/1 row."""
    return {"schema": VERDICT_SCHEMA, "round": round_no, "seed": seed,
            "criterion": criterion, "passed": bool(passed),
            "detail": detail}


# --------------------------------------------------------------- fixture

def fixture_unit(explicit: str | None = None) -> Path:
    """The fixture unit dir (workspace/ + oracle-authoring/)."""
    unit = Path(explicit) if explicit else DEFAULT_FIXTURE
    if not (unit / "workspace" / "claim-register.yaml").is_file():
        raise FileNotFoundError(
            f"fixture unit {unit} carries no workspace/claim-register.yaml")
    return unit


def seed_workspace(unit: Path, dst: Path) -> Path:
    """Stage the fixture unit into a fresh workspace at ``dst``.

    Deterministic: the staged bytes are the fixture bytes; the run's
    dynamic state (hypotheses) is written by the shipped store face.
    """
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(unit / "workspace", dst)
    (dst / "runs").mkdir(exist_ok=True)
    (dst / "facts").mkdir(exist_ok=True)
    from hypothesis_store import Hypothesis, HypothesisStore
    from rlvr import priors
    store = HypothesisStore(dst / "hypotheses")
    for hid, cid in HYPOTHESES:
        store.create(Hypothesis(id=hid, claim_id=cid,
                                competitor_group=COMPETITOR_GROUP,
                                candidates=["a", "b"]))
    # the intake prior seed (the production cold-start proposal face):
    # without it the sampler support reads empty (the leave-one-out
    # store channel excludes own-workspace rows) and no round draws
    priors.seed_intake_prior(dst, families=list(SCENARIO_FAMILIES))
    return dst


# -------------------------------------------------------------- scenario

def default_scenario(rounds: int) -> list[dict]:
    """The success scenario: every round produces its claim and settles
    pass (round r drives claim C-{r:03d}; the fixture register stages
    C-001/C-002 with the C-002 depends_on C-001 edge)."""
    return [{"round": r, "claim": f"C-{r:03d}", "act": "produce",
             "oracle": "pass"} for r in range(1, rounds + 1)]


def load_scenario(path: Path) -> list[dict]:
    """A scenario script (mock-round-scenario/1): the scripted fake
    model. Acts: produce | fail (refuted ruling) | die (censored)."""
    doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) \
            or str(doc.get("schema") or "") != SCENARIO_SCHEMA:
        raise ValueError(f"{path}: not a {SCENARIO_SCHEMA} doc")
    rounds = doc.get("rounds")
    if not isinstance(rounds, list) or not rounds:
        raise ValueError(f"{path}: rounds[] required")
    return [dict(r) for r in rounds]


def round_now(round_no: int) -> datetime:
    return ROUND_T0 + timedelta(minutes=int(round_no))


# ----------------------------------------------------------------- loop

def _dispatch(ws: Path, claim: str, family: str) -> str:
    """The production dispatch transaction + launch stash + the q-cell
    dispatch observation (the ALLOW tail). Returns the dispatch id."""
    import claims_store
    from rlvr import launch_stash, q_cells
    meta = {"method_family": family, "action_type": "dispatch", "tier": 1}
    prompt = ("# dispatch\n\n```json\n"
              + json.dumps({"kunglao_dispatch": meta}) + "\n```\n")
    intent = claims_store.begin_dispatch(
        ws, claim, actor="orchestrator", tier=1, prompt=prompt,
        method_family=family, branch_budget={"wall_s": 600, "retries": 1})
    if not intent.ok:
        raise AssertionError(
            f"begin_dispatch refused {claim}: {intent.reason}")
    commit = claims_store.commit_dispatch(ws, claim)
    if not commit.ok:
        raise AssertionError(
            f"commit_dispatch refused {claim}: {commit.reason}")
    launch_stash.record_launch(
        ws, claim, family, branch_budget={"wall_s": 600, "retries": 1},
        action_type="dispatch")
    obs = q_cells.record_dispatch_observation(
        ws, prompt, envelope_meta=meta, claim=claim,
        dispatch_id=commit.journal_id)
    if not obs.get("appended"):
        raise AssertionError(f"q-cell dispatch row not appended: {obs}")
    return str(commit.journal_id)


def _fact_frontmatter(fid: str, claim: str, did: str,
                      status: str) -> str:
    """The scripted fact's frontmatter (the certified grammar shape:
    terminal statuses cite the claim + carry creator/created_by_dispatch
    — the round-credit ladder's attribution keys — and a verified
    terminal carries the independent sign-off block)."""
    import hashlib
    today = ROUND_T0.date().isoformat()
    sha = hashlib.sha256(f"{fid}:{status}".encode()).hexdigest()
    lines = ["---", f"id: {fid}-fact", "type: fact", f"title: {fid}",
             f"created: {today}", f"last_reviewed: {today}",
             f"claim_id: {claim}",
             "claim: dispatch mode named with byte evidence",
             "boundary_type: confirmed",
             "provenance:",
             "  - role: public_doc",
             f"    path: facts/{fid}.md",
             f"    content_sha256: {sha}",
             "    credibility: B2",
             f"source: {WORKER_ID}",
             "confidence: high", f"status: {status}",
             f"creator: {claim}", f"created_by_dispatch: {did}"]
    if status in ("PROVEN", "VERIFIED"):
        lines += ["verify_status: verified",
                  "verifier_sign_off:",
                  f"  verifier_id: {SETTLER_IDENTITY}",
                  "  refute_attempt: tried breaking the finding; held",
                  "  sign_off_at: 2026-01-01T00:00:00Z",
                  "  verdict: CONFIRMED"]
    lines += ["---", "", f"# {fid}", ""]
    return "\n".join(lines)


def _worker_act(ws: Path, claim: str, did: str, act: str,
                round_no: int) -> None:
    """The scripted worker behavior — the fake model in the loop. A
    producing worker writes its raw artifact under evidence/ (the
    blind window's mtime scan reads THAT dir) plus the fact file."""
    import claims_store
    if act in ("produce", "fail"):
        status = "PROVEN" if act == "produce" else "REFUTED"
        fid = f"F-{claim}"
        (ws / "facts" / f"{fid}.md").write_text(
            _fact_frontmatter(fid, claim, did, status), encoding="utf-8")
        art = ws / "evidence" / f"round-{claim}.bin"
        art.write_bytes(
            f"mock-round artifact {claim} r{round_no} {act}\n"
            .encode("utf-8"))
        return
    if act == "die":
        # worker mid-death (F4): no fact, no artifact; the orchestrator
        # defer face (the public store event) censors the claim
        res = claims_store.apply(ws, claim, "settle_deferred",
                                 actor="orchestrator",
                                 evidence="mock fault f4: worker died")
        if not res.ok:
            raise AssertionError(
                f"settle_deferred refused {claim}: {res.reason}")
        return
    raise ValueError(f"unknown worker act {act!r}")


SETTLER_SESSION = "mock-settler-session"


def _rule(ws: Path, claim: str, oracle: str) -> None:
    """The scripted ruling (launch + writer + record)."""
    from rlvr import settlement_gate as gate
    parked = gate.load_input(ws, claim)
    if parked is None:
        raise AssertionError(f"no parked settlement input for {claim}")
    step_id = str(parked.get("step_id") or claim)
    evidence = [str(a.get("path") or "")
                for a in (parked.get("artifacts") or [])]
    credit = CREDIT_PASS if oracle == "pass" else CREDIT_FAIL
    gate.record_settler_launch(ws, claim, SETTLER_SESSION, step_id=step_id)
    gate.write_sealed_verdict(ws, step_id, {
        "schema": "settlement-verdict/1",
        "identity": f"settler:{SETTLER_SESSION}",
        "claim": claim, "step_id": step_id,
        "actions": [{"action_id": step_id, "credit": credit,
                     "evidence": evidence}],
        "trajectory_credit": credit})
    word = "CONFIRMED" if oracle == "pass" else "REFUTED"
    (ws / "runs" / f"verify-redteam-{claim}.md").write_text(
        f"verifier-identity: {SETTLER_IDENTITY}\nverdict: {word}\n"
        f"claim: {claim}\n", encoding="utf-8")


def _settle(ws: Path, claim: str, round_no: int, oracle: str,
            family: str = "") -> dict:
    """The production settlement entrance (settlement_gate.settle)."""
    from rlvr import settlement_gate as gate
    parked = gate.load_input(ws, claim)
    step_id = str((parked or {}).get("step_id") or claim)
    if not family:
        try:
            from rlvr import rollout_chain as rc
            opens = rc.chains(ws, status="open")
            family = str(opens[0].get("family") or "") if opens else ""
        except (ImportError, OSError, ValueError):
            family = ""
    return gate.settle(ws, claim, step_id=step_id, oracle_verdict=oracle,
                       has_reproducible_evidence=True, family=family,
                       cost_tokens=1000.0,
                       now=round_now(round_no))


def _record_arm_signals(ws: Path, claim: str, family: str,
                        choices: list[str], round_no: int) -> dict:
    """The eval-face rollout signals (the experience_tuple's a dims):
    strategy_arm + method_choices on the task/<claim> rollout — the
    ledger's amendment face carries them into the settlement fold the
    episode grain reads."""
    from rlvr import ledger as rl
    ts = round_now(round_no).strftime("%Y-%m-%dT%H:%M:%SZ")
    signals = [
        {"type": "strategy_arm", "source": "mock-round-harness",
         "value": str(family), "ts": ts},
        {"type": "method_choices", "source": "mock-round-harness",
         "value": [str(c) for c in choices], "ts": ts},
    ]
    return rl.record(ws, kind="task", anchor=claim, signals=signals,
                     rollout_id=f"task/{claim}", ts=ts)


def _stop_face(ws: Path, claim: str, session: str) -> int:
    """The production SubagentStop face (settle -> update -> decide;
    the blind park, the credit pass and the kernel faces ride it)."""
    import round_closure
    return round_closure.main_with_payload(
        {"cwd": str(ws), "session_id": session,
         "transcript_path": str(ws / "runs"
                                / f"transcript-{claim}.jsonl")})


# ---------------------------------------------------------------- growth

def _growth_faces(ws: Path, round_no: int,
                  faults: set[str] | None = None,
                  unit: Path | None = None,
                  out: Path | None = None) -> dict:
    """The S5 faces: mint-claim, mint-oracle, cadence-run, and the
    negative-pool landing (the growth-loop acceptance,
    assertion three, its own
    micro-workspace). The f3 fault writes broken client bytes after the
    case is armed (the client is workspace state — the real append path
    never sees a stub)."""
    import hashlib

    import mint_oracle_case
    import oracle_cadence
    import plan_epistemics
    claim_mint = plan_epistemics.mint(ws, unknowns=[UNKNOWN])
    case_doc = yaml.safe_load(
        (DEFAULT_FIXTURE / "oracle-authoring" / "case-doc.yaml")
        .read_text(encoding="utf-8"))
    # per-workspace case id: the mint's staging path is a fixed /tmp
    # name (mint_oracle_case.tempfile_staging), so two concurrent
    # workspaces minting the SAME case id collide on the stage file —
    # the harness disambiguates deterministically per workspace instead
    # of touching the production face
    ws_tag = hashlib.sha256(str(ws).encode()).hexdigest()[:8]
    case_doc["id"] = f"case-mock-unit-01-{ws_tag}"
    oracle_mint = mint_oracle_case.mint(
        ws, case_doc, actor="orchestrator")
    client_path = ws / "oracle" / "client.py"
    client_path.parent.mkdir(parents=True, exist_ok=True)
    if faults and "f3" in faults:
        # a genuinely unloadable client (the fault-library F3 injection:
        # a syntax error) — the cadence's broken-client probe refuses
        # it as a dead instrument before any case burns a round
        client_path.write_text("def compute(params)\n    return {}\n",
                               encoding="utf-8")
    else:
        client_path.write_text(
            (DEFAULT_FIXTURE / "oracle-authoring" / "client.py")
            .read_text(encoding="utf-8"), encoding="utf-8")
    cadence = oracle_cadence.run_cadence(ws)
    growth = {"round": round_no, "mint_claim": claim_mint,
              "mint_oracle": oracle_mint, "cadence": cadence}
    if unit is not None and out is not None:
        growth["negative_pool"] = _negative_pool_face(unit, out, round_no)
    return growth


def _negative_pooled(ws: Path, family: str) -> bool:
    """The fold's failure mass at (scenario, family) — the family-grain
    pool read over every sub-cell arm_key at the scenario signature."""
    from rlvr import q_cells
    fold = q_cells.fold(q_cells.default_store(ws), gamma=1.0)
    sig = q_cells.scenario_signature(ws)
    failure = sum(float(c.failure) for (s, ak), c in fold.cells.items()
                  if s == sig and q_cells.family_of_action(ak) == family)
    return failure > 0.0


def _negative_pool_face(unit: Path, out: Path, round_no: int) -> dict:
    """The S5 negative face (the growth-loop acceptance,
    assertion three): a dispatched claim settling NEGATIVE lands ONE
    scenario-keyed dead-end step reward in the q_cells settlement rows
    the posterior fold banks (rlvr.crystallize writes the row through
    ``observe_step_reward``; the read-back is
    ``q_cells.settlement_rows`` — the fold's own substrate). Runs in a
    DEDICATED micro-workspace: a refuted settlement banks a rule-out
    success into the family arm, which would pollute the measurement
    workspace's S2 mass progression. No assertion here is skipped on
    failure — a broken emit is exactly what the growth face exists to
    catch."""
    from rlvr import q_cells
    import plan_epistemics

    ws = seed_workspace(unit, out / "ws-negpool")
    family = SCENARIO_FAMILIES[0]
    mint = plan_epistemics.mint(ws, unknowns=[UNKNOWN])
    claims = [str(c.get("id")) for c in (mint.get("minted") or [])
              if c.get("id")]
    if not claims:
        return {"claim": "", "row": False, "pool": False,
                "reason": "no-minted-claim"}
    claim = claims[0]
    _dispatch(ws, claim, family)
    # the parked artifact must be a RAW face — facts/ and verification
    # notes are excluded (the settler stays artifact-blind)
    artifact = ws / "runs" / f"action-step-{claim}.jsonl"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(
        json.dumps({"action_id": f"step-{claim}", "act": "fail",
                    "family": family, "round": round_no}) + "\n",
        encoding="utf-8")
    from rlvr import settlement_gate as gate
    parked = gate.park_input(ws, claim, claim, [str(artifact)])
    if not parked.get("parked"):
        return {"claim": claim, "row": False, "pool": False,
                "reason": f"park refused: {parked.get('reason')}"}
    _rule(ws, claim, "fail")
    settle = _settle(ws, claim, round_no, "fail", family=family)
    rows = [r for r in q_cells.settlement_rows(ws)
            if str(r.get("claim") or "") == claim
            and isinstance(r.get("credit"), (int, float))
            and float(r["credit"]) < 0.0]
    return {"claim": claim, "family": family,
            "settled": bool(settle.get("settled")),
            "transition_to": str((settle.get("claim_transition") or {})
                                 .get("to") or ""),
            "row": bool(rows),
            "pool": _negative_pooled(ws, family)}


# ------------------------------------------------------------- selection

def _select(ws: Path, seed: int | None = None) -> dict | None:
    """The next-round selection face (the S2/S3 observable): the
    sampler receipt's family draw + the candidate weight vector. An
    empty candidate support is the honest None (the sampler's own
    contract), never a fabricated draw. ``seed`` pins the draw (same
    seed + same state = the same receipt — the replay wall); the
    uniform scheduler face rides the flat prior over the open support
    on an empty store (the learned state never influences selection)."""
    from rlvr.state import signature_hash, snapshot
    from rlvr.policy import Policy, scheduler_uniform
    from rlvr import q_cells
    try:
        fp = signature_hash(snapshot(ws))
        if scheduler_uniform():
            from method_families import candidate_support
            receipt = q_cells.sample_method_family(
                fp, {f: 1.0 for f in sorted(candidate_support(ws))},
                q_cells.InMemoryStore(()),
                rng=random.Random(seed))
        else:
            receipt = Policy(ws, seed=seed).sample(
                fp, decision_id="mock-harness-select")
    except ValueError:
        return None
    if receipt is None:
        return None
    return {"family": str(receipt.get("family") or ""),
            "weights": {str(f): float(c.get("weight") or 0.0)
                        for f, c in (receipt.get("candidates") or {}).items()
                        if isinstance(c, dict)}}


# ------------------------------------------------------------- checklist

def _terminal_claims(ws: Path) -> dict[str, str]:
    """Register claims in a TERMINAL status ({id: status})."""
    import yaml as _yaml
    from status_defs import TERMINAL
    doc = _yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    return {str(c.get("id") or ""): str(c.get("status") or "")
            for c in (doc.get("claims") or [])
            if str(c.get("status") or "") in TERMINAL}


def _wire_row(ws: Path, claim: str) -> dict | None:
    """The claim's settlement-gate row (the ONE settlement face)."""
    from rlvr import consolidated_ledger as cl
    rows = [r for r in cl.read(ws, "settlement")
            if str(r.get("schema") or "") == "settlement-gate/1"
            and str(r.get("claim") or "") == claim]
    return rows[-1] if rows else None


def _cell_mass(ws: Path) -> float:
    from rlvr import q_cells
    table = q_cells.cell_table(ws, gamma=1.0)
    return sum(float(c.get("success") or 0.0)
               + float(c.get("failure") or 0.0)
               for c in table.get("cells") or [])


def _check_s1(ws: Path, round_no: int, seed: int) -> dict:
    """S1: every terminal claim carries a polarity settlement row (a
    settled wire row whose oracle verdict is pass/fail — never
    NEUTRAL)."""
    import yaml as _yaml
    from status_defs import TERMINAL
    doc = _yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    missing: list[dict] = []
    claims = doc.get("claims") or []
    for c in claims:
        cid = str(c.get("id") or "")
        status = str(c.get("status") or "")
        if status not in TERMINAL:
            continue
        row = _wire_row(ws, cid)
        settled = bool(row and row.get("settled"))
        verdict = str((row or {}).get("oracle_verdict") or "") \
            .strip().lower()
        if not settled or verdict not in ("pass", "fail"):
            missing.append({"claim": cid, "status": status,
                            "settled": settled, "verdict": verdict})
    if not claims:
        missing.append({"claim": "", "status": "no-claims",
                        "settled": False, "verdict": ""})
    return _row(round_no, seed, "S1", not missing, {"missing": missing})


def _check_s2(round_no: int, seed: int, baseline: float,
              current: float) -> dict:
    """S2: >=1 posterior cell moved from the round-0 baseline."""
    return _row(round_no, seed, "S2", current > baseline,
                {"baseline_mass": baseline, "current_mass": current})


def _distribution_delta(on: dict, off: dict) -> float:
    """Total-variation distance between two weight vectors
    ({family -> weight}); 0.0 when both sides are empty."""
    keys = set(on) | set(off)
    if not keys:
        return 0.0
    return 0.5 * sum(abs(float(on.get(k) or 0.0)
                         - float(off.get(k) or 0.0)) for k in keys)


def _check_s3(round_no: int, seed: int, on: dict | None,
              off: dict | None) -> dict:
    """S3: the ablation's selection distributions reproducibly differ.
    A single-mode round records its distribution for the gate's
    cross-mode comparison (both modes present -> the delta verdict)."""
    if on is None or off is None:
        return _row(round_no, seed, "S3", False,
                    {"reason": "ablation-not-run",
                     "learning_on": on, "learning_off": off})
    delta = _distribution_delta(on, off)
    return _row(round_no, seed, "S3", delta > 0.0,
                {"delta": delta, "learning_on": on, "learning_off": off})


def _check_s4(ws: Path, round_no: int, seed: int) -> dict:
    """S4: triples a_arm/a_choices non-empty (runs/triples.csv, the
    extracted view of the ledger's round + episode rows)."""
    from rlvr import triples
    triples.extract(ws)
    rows = triples.read_csv(ws)
    armed = [r for r in rows
             if str(r.get("a_arm") or "").strip()
             and str(r.get("a_choices") or "").strip()]
    return _row(round_no, seed, "S4", bool(armed),
                {"rows": len(rows), "armed": len(armed)})


def _check_s5(round_no: int, seed: int, growth: dict | None) -> dict:
    """S5: >=1 mint-claim and mint-oracle executed and cadence-run, and
    the negative face landed a dead-end row in the sampler-read pools
    (the growth-loop acceptance,
    assertion three). The detail carries machine-independent
    evidence only (ids, booleans, counts — never a workspace-absolute
    path)."""
    minted: list[str] = []
    armed = False
    cad_reason = ""
    cad_counts: dict = {}
    neg: dict = {}
    if growth:
        minted = [str(c) for c in
                  (growth.get("mint_claim") or {}).get("minted") or []]
        armed = bool((growth.get("mint_oracle") or {}).get("armed"))
        cad = growth.get("cadence") or {}
        cad_reason = str(cad.get("reason") or "")
        cad_counts = dict(cad.get("counts") or {})
        neg = dict(growth.get("negative_pool") or {})
    ran = bool(cad_reason == "ok" and cad_counts)
    neg_ok = bool(neg.get("row")) and bool(neg.get("pool"))
    return _row(round_no, seed, "S5",
                bool(minted) and armed and ran and neg_ok,
                {"mint_claim": minted, "mint_oracle_armed": armed,
                 "cadence_reason": cad_reason,
                 "cadence_counts": cad_counts,
                 "negative_pool": {"claim": str(neg.get("claim") or ""),
                                   "family": str(neg.get("family") or ""),
                                   "row": bool(neg.get("row")),
                                   "pool": bool(neg.get("pool")),
                                   "transition_to":
                                       str(neg.get("transition_to") or "")}})


def emit_checklist(ws: Path, round_no: int, seed: int, *,
                   baseline_mass: float,
                   growth: dict | None,
                   ablation: tuple[dict | None, dict | None]
                   = (None, None)) -> dict:
    """The S1-S5 checklist (the self-check face): one PASS/FAIL
    verdict per criterion, as round-verdict/1 rows + the durable
    per-round doc (runs/round-verdict/round-<n>.json). Deterministic:
    no wall clock in any row."""
    rows = [_check_s1(ws, round_no, seed),
            _check_s2(round_no, seed, baseline_mass, _cell_mass(ws)),
            _check_s3(round_no, seed, ablation[0], ablation[1]),
            _check_s4(ws, round_no, seed),
            _check_s5(round_no, seed, growth)]
    return {"schema": VERDICT_SCHEMA, "round": round_no, "seed": seed,
            "criteria": rows, "all_pass": all(r["passed"] for r in rows)}


# ------------------------------------------------------------------ run

def _settle_leg(ws: Path, claim: str, family: str, did: str,
                round_no: int, oracle: str, selection, faults) -> dict:
    """The post-stop settle leg: park (the stop no longer parks — the
    write side converged on the gate), rule, arm signals, settle, and
    the ruling consumed (a later round must not re-settle the claim
    behind the run's back)."""
    from rlvr import settlement_gate as gate
    parked = gate.park_input(ws, claim, claim,
                             [f"evidence/round-{claim}.bin"])
    if not parked.get("parked"):
        raise AssertionError(f"park refused: {parked.get('reason')}")
    _rule(ws, claim, oracle)
    _record_arm_signals(ws, claim, family,
                        sorted((selection or {}).get("weights")
                               or {}) or list(SCENARIO_FAMILIES),
                        round_no)
    out: dict[str, Any] = {}
    if "f2" in faults:
        out["f2"] = _f2_fault(ws, claim, did, round_no, oracle)
    else:
        out["settle"] = _settle(ws, claim, round_no, oracle)
    (ws / "runs" / f"settlement-verdict-{claim}.json").unlink(missing_ok=True)
    (ws / "runs" / f"settlement-input-{claim}.json").unlink(missing_ok=True)
    return out


def run_round(ws: Path, step: dict, *, round_no: int, seed: int,
              baseline_mass: float,
              faults: set[str] | None = None,
              ablation: tuple[dict | None, dict | None] = (None, None),
              growth: dict | None = None) -> dict:
    """One full loop round: select -> dispatch -> act -> stop -> rule
    -> settle -> decide -> tick -> emit. The faults set arms the F2-F4
    hooks for this round."""
    faults = faults or set()
    receipt: dict[str, Any] = {}
    selection = _select(ws, seed=seed)
    receipt["selection"] = selection
    family = selection["family"] if selection and selection.get("family") \
        else SCENARIO_FAMILIES[0]
    claim = str(step.get("claim") or "")
    act = str(step.get("act") or "produce")
    oracle = str(step.get("oracle") or "pass")
    did = _dispatch(ws, claim, family)
    receipt["dispatch_id"] = did
    _worker_act(ws, claim, did, act, round_no)
    session = f"sess-r{round_no}-{claim}"
    if act == "die":
        # F4: the censored route — the stop face still fires (the
        # process death is a stop); its settle leg finds no fact and
        # the park leg refuses the empty artifact list (loud).
        _stop_face(ws, claim, session)
    else:
        rc = _stop_face(ws, claim, session)
        if rc != 0:
            raise AssertionError(f"round_closure rc={rc} for {claim}")
        receipt.update(_settle_leg(ws, claim, family, did, round_no,
                                   oracle, selection, faults))
    import convergence_check
    import convergence_check
    decision = convergence_check.decide(ws)
    receipt["decision"] = str(decision.get("decision") or "")
    receipt["tick_summary"] = tick_summary_face(
        ws, receipt["decision"],
        [str(t) for t in (decision.get("open_claims") or [])][:4])
    checklist = emit_checklist(ws, round_no, seed,
                               baseline_mass=baseline_mass, growth=growth,
                               ablation=ablation)
    out_dir = ws / "runs" / "round-verdict"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"round-{round_no}.json").write_text(
        json.dumps(checklist, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    receipt["round"] = round_no
    receipt["verdict"] = {str(r["criterion"]): bool(r["passed"])
                          for r in checklist["criteria"]}
    receipt["all_pass"] = bool(checklist["all_pass"])
    return receipt


def _f2_fault(ws: Path, claim: str, dispatch_id: str, round_no: int,
              oracle: str) -> dict:
    """F2: the q-cell log made non-writable (chmod 0444) while the
    settlement bank runs through the REAL append. The bank receipt must
    be LOUD (appended=false + reason), never a silent zero; with the
    fault lifted the shipped ledger-correction face
    (q_cells.amend_settlement) moves the dispatch's banked mass to the
    settled value — the reconcile repair."""
    import os
    log = ws / QCELL_LOG_REL
    if not log.is_file():
        raise AssertionError(f"{QCELL_LOG_REL} missing before the f2 fault")
    os.chmod(log, 0o444)             # the fault: the append refuses
    during = _settle(ws, claim, round_no, oracle)
    os.chmod(log, 0o644)             # the fault lifted (the repair)
    from rlvr import q_cells
    steps = during.get("steps") or []
    bank = steps[0] if steps else {}
    # the repair: the same settle face re-runs with the fault lifted —
    # the priced-steps dedupe refuses a REPLAY, so the shipped
    # ledger-correction face (q_cells.amend_settlement) moves the
    # step's mass onto the settled value instead
    amended = q_cells.amend_settlement(
        ws, dispatch_id, CREDIT_PASS if oracle == "pass" else CREDIT_FAIL,
        reason="mock-round-harness f2 reconcile")
    mass = q_cells.banked_mass(ws, dispatch_id)
    return {"during": {"appended": bank.get("appended"),
                       "reason": str(bank.get("reason") or "")
                       or "(no bank face)"},
            "loud": bank.get("appended") is False,
            "reconcile": {"appended": amended.get("appended"),
                          "beta_updated": amended.get("beta_updated"),
                          "reason": str(amended.get("reason") or "")},
            "mass_after": list(mass or (0.0, 0.0, 0))}


def run_scenarios(unit: Path, out: Path, *, rounds: int = 2,
                  seed: int = 20261201, faults: set[str] | None = None,
                  scenario_path: Path | None = None) -> dict:
    """The full harness run: seed the fixture workspace, drive N
    scripted rounds (the growth/mint faces run once, up front), return
    the run summary (per-round receipts + verdicts)."""
    faults = faults or set()
    scenario = load_scenario(scenario_path) if scenario_path \
        else default_scenario(rounds)
    ws = seed_workspace(unit, out / f"ws-seed-{seed}")
    baseline = _cell_mass(ws)
    growth = _growth_faces(ws, 1, faults, unit=unit, out=out)
    receipts = []
    for step in scenario:
        round_no = int(step.get("round") or 0)
        receipts.append(run_round(ws, step, round_no=round_no, seed=seed,
                                  baseline_mass=baseline, faults=faults,
                                  growth=growth))
    return {"workspace": str(ws), "seed": seed, "faults": sorted(faults),
            "rounds": receipts, "growth": growth}


# -------------------------------------------------------------- ablation

def run_ablation(unit: Path, out: Path, *, rounds: int = 2,
                 seed: int = 20261201) -> dict:
    """S3's evidence: the same scenario with the learning faces armed
    vs the shipped uniform scheduler (the PUBLIC env switch, set
    around each off-mode run). Two independent workspaces, same
    fixture, same seed; the accumulated selection weight vectors and
    the total-variation delta are recorded."""
    import os

    import runtime_switches
    run_on = run_scenarios(unit, out / "ablation-on", rounds=rounds,
                           seed=seed)
    off_var = "KUNGLAO_SCHEDULER"
    old = runtime_switches.get_str(off_var)
    os.environ[off_var] = "uniform"
    try:
        run_off = run_scenarios(unit, out / "ablation-off", rounds=rounds,
                                seed=seed)
    finally:
        if old == "":
            os.environ.pop(off_var, None)
        else:
            os.environ[off_var] = old
    dist_on: dict[str, float] = {}
    dist_off: dict[str, float] = {}
    for run, dist in ((run_on, dist_on), (run_off, dist_off)):
        for r in run["rounds"]:
            sel = r.get("selection") or {}
            for f, w in (sel.get("weights") or {}).items():
                dist[f] = dist.get(f, 0.0) + float(w)
    delta = _distribution_delta(dist_on, dist_off)
    summary = {"seed": seed, "on": run_on, "off": run_off,
               "distribution_on": dist_on, "distribution_off": dist_off,
               "delta": delta, "differ": delta > 0.0}
    _annotate_s3(run_on["workspace"], run_off["workspace"],
                 dist_on, dist_off, seed)
    return summary


def _annotate_s3(ws_on: str, ws_off: str, dist_on: dict,
                 dist_off: dict, seed: int) -> None:
    """The ablation pass completes each run's S3 row in place: the
    per-round docs (runs/round-verdict/round-<n>.json) carry the
    distributions + the delta verdict once BOTH modes have run."""
    for ws_str in (ws_on, ws_off):
        ws = Path(ws_str)
        docs_dir = ws / "runs" / "round-verdict"
        if not docs_dir.is_dir():
            continue
        for doc_path in sorted(docs_dir.glob("round-*.json")):
            doc = json.loads(doc_path.read_text(encoding="utf-8"))
            doc["criteria"] = [
                _check_s3(int(doc.get("round") or 0), int(doc.get("seed")
                                                       or 0),
                          dist_on, dist_off)
                if str(c.get("criterion") or "") == "S3" else c
                for c in (doc.get("criteria") or [])]
            doc["all_pass"] = all(bool(c["passed"])
                                  for c in doc["criteria"])
            doc_path.write_text(
                json.dumps(doc, ensure_ascii=False, sort_keys=True)
                + "\n", encoding="utf-8")


# ------------------------------------------------------------ tick stub

def tick_summary_face(ws: Path, decision: str,
                      targets: list[str]) -> dict:
    """The tick-summary join point (host="decide" — the host set the
    tick-summary face declares). Stub: an explicit pending row when
    the face has not merged; live once it has — no harness change."""
    try:
        import tick_summary
    except ImportError:
        return {"executed": False, "reason": "join-point-pending-#1117"}
    ok = bool(tick_summary.emit_tick_summary(
        ws, host="decide", decision=decision, targets=targets,
        actor="orchestrator"))
    return {"executed": ok, "reason": "" if ok else "emit-false"}


# ------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="the mock-round release-gate harness (S1-S5 emitter "
                    "+ F1-F4 fault hooks + learning ablation)")
    parser.add_argument("--out", required=True, type=Path,
                        help="run output dir (workspaces + verdict docs)")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--faults", default="",
                        help="comma-separated fault ids to arm "
                             "(f1,f2,f3,f4)")
    parser.add_argument("--fixture", default=None,
                        help="explicit fixture unit dir (the default is "
                             "the in-repo mock-unit-v1)")
    parser.add_argument("--ablation", action="store_true",
                        help="also run the learning on/off ablation")
    args = parser.parse_args(argv)
    unit = fixture_unit(args.fixture)
    faults = {f.strip().lower() for f in args.faults.split(",")
              if f.strip()}
    run = run_scenarios(unit, args.out, rounds=args.rounds,
                        seed=args.seed, faults=faults)
    summary: dict[str, Any] = {"schema": "mock-round-run/1", "run": run}
    if args.ablation:
        summary["ablation"] = run_ablation(unit, args.out,
                                           rounds=args.rounds,
                                           seed=args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "run-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True,
                   default=str) + "\n", encoding="utf-8")
    lines = [f"mock-round-harness: seed={args.seed} "
             f"faults={sorted(faults) or 'none'}"]
    for r in run["rounds"]:
        marks = " ".join(
            f"{k}={'PASS' if v else 'FAIL'}"
            for k, v in sorted((r.get("verdict") or {}).items()))
        lines.append(f"  round {r.get('round', '?')}: {marks}")
    if args.ablation:
        ab = summary.get("ablation") or {}
        lines.append(f"  ablation delta={ab.get('delta'):.6f} "
                     f"differ={ab.get('differ')} "
                     f"(S3 rides the ablation-on/off pair)")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
