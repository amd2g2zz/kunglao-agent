# -*- coding: utf-8 -*-
"""Shared harness for the RL end-to-end rounds (user requirement 2026-11-06).

Two flows ride the SAME production chain; only the DATA face is mocked:

    resume -> analysis rounds -> blind settlement -> round credit -> posterior
    init   -> analysis rounds -> blind settlement -> round credit -> posterior

Data is SEEDED-random: the method family, settler credit, artifact bytes,
oracle verdict and the fault schedule vary per seed but replay identically
for the same seed. Assertions are invariants (learning moved, settlement
landed, faults classified/refused), never fixed values.

The LLM faces are mocked: the harness writes the ``settlement-verdict/1``
doc the kunglao-settler agent would write and, at the mission terminal,
the anchored checker record the verifier agent would leave
(``terminalize_mission``); the claim statuses themselves are
transitioned by the REAL chain's own settlement mints. Every other step
(claims_store transaction, q-cell dispatch observation, round_closure
blind park, settlement wire/scorer/ledger, round credit, posterior,
production Stop settle) runs the REAL code.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "tests", ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _factories import (seed_bins, seed_oracle_anchors, stamp_current,
                        write_claims_register, write_worker_status,
                        write_certified_fact)

FAMILIES = ("static-triage", "dynamic-trace", "hypothesis-falsification",
            "red-team-verification", "obfuscation-peeling")
FAULT_KINDS = ("tampered-artifact", "missing-verdict", "orphan-launch")

# Deterministic settlement clock: the wire row's content-hash dedupe keys on
# the row (ts included), so a fixed per-round clock keeps replays byte-stable
# while the DATA itself stays seeded-random.
ROUND_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def round_now(round_no: int) -> datetime:
    return ROUND_T0 + timedelta(minutes=int(round_no))


def _utc(dt: datetime | None = None) -> str:
    dt = dt or datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class Scenario:
    """The seeded data face: same seed -> identical scenario."""

    def __init__(self, seed: int):
        self.seed = int(seed)
        self.rng = random.Random(self.seed)

    def family(self) -> str:
        return self.rng.choice(FAMILIES)

    def credit(self) -> float:
        # settler action credit — inside the [0,1] bounded rail
        return round(self.rng.uniform(0.05, 0.95), 6)

    def artifact_bytes(self) -> bytes:
        return self.rng.randbytes(self.rng.randrange(32, 192))

    def oracle(self) -> str:
        return "pass" if self.rng.random() < 0.75 else "fail"

    def plan(self, rounds: int = 7) -> list[dict]:
        """One entry per round: fault kind (or healthy), family, credit.

        The random draws are seeded; two coverage guarantees are pinned by
        construction so every seed exercises BOTH learning directions:
        round 1 is a pass (the loop opens on a success) and ONE seeded
        round is a measured fail (negative learning).
        """
        kinds = ["healthy"] * rounds
        slots = list(range(1, rounds))          # never fault the first round
        self.rng.shuffle(slots)
        for kind, slot in zip(FAULT_KINDS, slots):
            kinds[slot] = kind
        outcomes = ["pass" if self.rng.random() < 0.75 else "fail"
                    for _ in range(rounds)]
        outcomes[0] = "pass"
        fail_slot = self.rng.choice(list(range(1, rounds)))
        outcomes[fail_slot] = "fail"
        return [{"round": i + 1, "fault": kinds[i],
                 "family": self.family(), "credit": self.credit(),
                 "oracle": outcomes[i]} for i in range(rounds)]


# ---------------------------------------------------------------- fixtures

def _seed_task_spec(ws: Path) -> None:
    """Anchors (the intake contract) + one primary question (the state
    signature the dispatch observation folds in)."""
    seed_oracle_anchors(ws)
    p = ws / "task_spec.yaml"
    text = p.read_text(encoding="utf-8")
    if "primary_questions" not in text:
        p.write_text(text.rstrip() + "\n"
                     "primary_questions:\n"
                     "- id: pq1\n"
                     "  q: what is the sample's behaviour chain?\n",
                     encoding="utf-8")


def _claims(n: int) -> list[dict]:
    return [{"id": f"C-{i:03d}", "status": "OPEN",
             "answers_question": "pq1"}
            for i in range(1, n + 1)]


def build_workspace(tmp_path: Path, *, seed: int = 0,
                    n_claims: int = 7) -> Path:
    """A ready-to-dispatch workspace (no init run): stamped, anchored,
    claims OPEN, loop armed (a LIVE listener in this process)."""
    ws = tmp_path / f"ws-resume-{seed}"
    (ws / "runs").mkdir(parents=True)
    (ws / "evidence").mkdir()
    (ws / "facts").mkdir()
    seed_bins(ws)
    _seed_task_spec(ws)
    stamp_current(ws)
    write_claims_register(ws, _claims(n_claims))
    _arm_loop(ws)
    _write_activation(ws)
    return ws


def init_workspace(tmp_path: Path, *, seed: int = 0,
                   n_claims: int = 7) -> Path:
    """Run the REAL init CLI on a fresh directory (mocked anchor answers +
    skipped toolchain probe), then seed the analysis claims."""
    ws = tmp_path / f"ws-init-{seed}"
    (ws / "bins").mkdir(parents=True)
    seed_bins(ws)
    _seed_task_spec(ws)
    env = {k: v for k, v in os.environ.items()
           if k != "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "kunglao-init.py"), str(ws),
         "--type", "linux", "--lane", "algorithm", "--skip-toolchain",
         "--host-exec-protection", "enabled", "--assume-yes",
         "--profile-root", str(tmp_path / f"profile-{seed}")],
        capture_output=True, text=True, timeout=180, env=env, errors="replace")
    if proc.returncode != 0:
        raise AssertionError(
            f"init failed rc={proc.returncode}\n{proc.stdout[-2000:]}\n"
            f"{proc.stderr[-2000:]}")
    write_claims_register(ws, _claims(n_claims))
    _arm_loop(ws)
    _write_activation(ws)
    return ws


def _arm_loop(ws: Path) -> None:
    """The liveness face: a LIVE listener (this process) — process
    liveness, no cron. The dead-file heartbeat write died with the
    credential face."""
    import event_loop
    event_loop.register_listener(ws, session=f"rl-e2e-{ws.name}")


def _write_heartbeat(ws: Path, *, age_minutes: float = 0) -> None:
    """The stale shape (age_minutes > 0) = NOT armed: the aged heartbeat
    file is written for timeline fixtures, the listener is absent."""
    ts = _utc(datetime.now(timezone.utc) - timedelta(minutes=age_minutes))
    p = ws / "runs" / ".heartbeat.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "started_ts": ts, "interval_min": 5, "last_tick_ts": ts,
        "loop_registered": True}), encoding="utf-8")


def _write_activation(ws: Path, *, expires_minutes: float = 30) -> None:
    expires = _utc(datetime.now(timezone.utc)
                   + timedelta(minutes=expires_minutes))
    (ws / ".hook_state.json").write_text(json.dumps({
        "active_hooks": ["dispatch_gate", "worker_budget"],
        "paused_hooks": [], "expires_at": expires,
        "phase": "DISPATCH", "tier": "none"}), encoding="utf-8")


def resume_brief(ws: Path) -> dict:
    """The resume CLI face (read-only): rc 0 + the JSON brief."""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "kunglao_resume.py"),
         str(ws), "--json"],
        capture_output=True, text=True, timeout=120, errors="replace")
    if proc.returncode != 0:
        raise AssertionError(
            f"resume rc={proc.returncode}\n{proc.stdout[-2000:]}\n"
            f"{proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


# ------------------------------------------------------------- one round

def dispatch_round(ws: Path, claim: str, family: str, *,
                   tier: int = 1) -> dict:
    """The production dispatch transaction + the q-cell dispatch row."""
    import claims_store
    meta = {"method_family": family, "action_type": "dispatch", "tier": tier}
    prompt = ("# dispatch\n\n```json\n"
              + json.dumps({"kunglao_dispatch": meta}) + "\n```\n")
    intent = claims_store.begin_dispatch(
        ws, claim, actor="e2e-orchestrator", tier=tier, prompt=prompt,
        method_family=family, branch_budget={"wall_s": 600, "retries": 1})
    if not intent.ok:
        raise AssertionError(f"begin_dispatch refused: {intent.reason}")
    commit = claims_store.commit_dispatch(ws, claim)
    if not commit.ok:
        raise AssertionError(f"commit_dispatch refused: {commit.reason}")
    from rlvr import launch_stash as ir
    ir.record_launch(ws, claim, family,
                     branch_budget={"wall_s": 600, "retries": 1},
                     action_type="dispatch")
    from rlvr import q_cells
    obs = q_cells.record_dispatch_observation(
        ws, prompt, envelope_meta=meta, claim=claim,
        dispatch_id=commit.journal_id)
    if not obs.get("appended"):
        raise AssertionError(f"q-cell dispatch row not appended: {obs}")
    return {"journal_id": commit.journal_id, "observation": obs}


def complete_round(ws: Path, claim: str, *, artifact_rel: str,
                   payload: bytes, status: str = "PROVEN") -> Path:
    """The mocked worker completion: status line, artifact, fact.

    The fact carries ``creator=<claim>`` (the provenance key the round
    credit ladder attributes on) and ``claim_id`` (the citation relation
    via the claim's answers_question — a full-credit terminal fact).
    """
    write_worker_status(ws, claim, "DONE")
    art = ws / artifact_rel
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_bytes(payload)
    fact = write_certified_fact(ws, f"F-{claim}", claim, status=status)
    text = fact.read_text(encoding="utf-8")
    close = text.find("\n---\n", 4)
    if close != -1 and "creator:" not in text:
        fact.write_text(text[:close] + f"\ncreator: {claim}"
                        + text[close:], encoding="utf-8")
    return art


def close_round(ws: Path, claim: str, session: str) -> None:
    """SubagentStop face (pure state audit): the closure event row + the
    audit faces. The park leg rides the settle helpers now."""
    import round_closure
    from rlvr import step_ledger as sl
    for i in range(2):
        row = sl.build_step_row(
            session_id=session, tool="Bash",
            tool_input={"command": f"round-step-{i}"},
            tool_response={"stdout": "ok"},
            ts=_utc(datetime.now(timezone.utc)))
        sl.record_step(ws, row)
    rc = round_closure.main_with_payload(
        {"cwd": str(ws), "session_id": session,
         "transcript_path": str(ws / "runs" / f"transcript-{claim}.jsonl")})
    if rc != 0:
        raise AssertionError(f"round_closure rc={rc} for {claim}")


SETTLER_SESSION = "e2e-settler-session"


def rule_round(ws: Path, claim: str, *, credit: float,
               oracle_verdict: str) -> None:
    """The mocked settler ruling + the canonical redteam record the mint
    resolves. The ruling lands through the SANCTIONED verdict writer
    (armed, only a harness-sealed verdict settles); the launch record
    rides first (the gate verifies the identity against it)."""
    from rlvr import settlement_gate as gate
    parked = gate.load_input(ws, claim)
    if parked is None:
        # the worker's newest evidence artifact is the settle window
        evidence = sorted((ws / "evidence").glob("*.bin"))
        parked = gate.park_input(ws, claim, claim,
                                 [p.relative_to(ws).as_posix()
                                  for p in evidence] or
                                 [f"evidence/round-{claim}.bin"])
    step_id = str(parked.get("step_id") or claim)
    evidence = [a.get("path") for a in (parked.get("artifacts") or [])]
    verdict = {
        "schema": "settlement-verdict/1",
        "identity": f"settler:{SETTLER_SESSION}",
        "claim": claim,
        "step_id": step_id,
        "actions": [{"action_id": step_id, "credit": credit,
                     "evidence": evidence}],
        "trajectory_credit": credit,
    }
    gate.record_settler_launch(ws, claim, SETTLER_SESSION, step_id=step_id)
    gate.write_sealed_verdict(ws, step_id, verdict)
    word = "CONFIRMED" if oracle_verdict == "pass" else "REFUTED"
    (ws / "runs" / f"verify-redteam-{claim}.md").write_text(
        f"verdict: {word}\nclaim: {claim}\n", encoding="utf-8")


def settle_round(ws: Path, claim: str, *, oracle_verdict: str,
                 round_no: int = 0,
                 has_reproducible_evidence: bool = True) -> dict:
    """The single-claim settlement (the production entrance: the gate).
    Parks when no input is up yet (the stop no longer parks); a fixed
    per-round clock keeps the gate row's content-hash dedupe stable.
    The arm family rides the claim's dispatch observation row."""
    from rlvr import settlement_gate as gate
    parked = gate.load_input(ws, claim)
    if parked is None:
        evidence = sorted((ws / "evidence").glob("*.bin"))
        parked = gate.park_input(
            ws, claim, claim,
            [p.relative_to(ws).as_posix() for p in evidence]
            or [f"evidence/round-{claim}.bin"])
    step_id = str((parked or {}).get("step_id") or claim)
    family = ""
    try:
        from rlvr import q_cells as _qc
        rows = [r for r in _qc.dispatch_rows(ws)
                if str(r.get("claim") or "") == claim]
        family = str((rows[-1].get("arm_key") or "").split("|")[0]) \
            if rows else ""
    except (ImportError, OSError, ValueError, KeyError, IndexError):
        family = ""
    return gate.settle(
        ws, claim, step_id=step_id, oracle_verdict=oracle_verdict,
        has_reproducible_evidence=has_reproducible_evidence,
        family=family, now=round_now(round_no))


def credit_round(ws: Path) -> dict:
    """The settle pass retired with the ladder; the audit read is the
    honest empty pass (kept for the round drivers' call shape)."""
    return {"settled": 0, "reason": "no terminal claim has a committed "
                                    "dispatch - nothing to settle"}


def terminalize_mission(ws: Path, *, maker: str = "e2e-worker",
                        checker: str = "e2e-checker") -> Path:
    """Close the mission's evidence face (the mocked verifier surface):
    the production Stop admission (``production_terminal.evidence``)
    requires, per terminal claim, a maker identity in the register and
    an anchored checker record (identity != maker, digest-pinned in the
    verdict-anchor ledger). Rewriting the harness's own verification
    record and anchoring it is the verifier-agent face; the claim
    statuses were already transitioned by the REAL chain's mints.
    Idempotent: re-running keeps the same dict and record bytes."""
    import yaml
    import verifier_identity

    register = ws / "claim-register.yaml"
    doc = yaml.safe_load(register.read_text(encoding="utf-8"))
    changed = False
    for claim in doc.get("claims") or []:
        if not isinstance(claim, dict) or not str(claim.get("id") or "").strip():
            continue
        cid = str(claim["id"]).strip()
        status = str(claim.get("status") or "").strip().casefold()
        if status not in {"proven", "verified", "negative", "refuted"}:
            continue
        if not str(claim.get("maker_identity") or "").strip():
            claim["maker_identity"] = maker
            changed = True
        word = ("verified" if status in {"proven", "verified"}
                else "refuted")
        record = ws / "runs" / f"verify-redteam-{cid}.md"
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(
            f"verifier-identity: {checker}\nverdict: {word}\n"
            f"claim: {cid}\n", encoding="utf-8")
        verifier_identity.anchor(ws, cid, record.name, checker)
    if changed:
        register.write_text(yaml.safe_dump(doc, sort_keys=False),
                            encoding="utf-8")
    return register


def settle_mission(ws: Path) -> dict:
    """THE link end: the production Stop path — evidence-gated terminal
    settlement, durable intent checkpoint and the face spans. The span
    is never closure evidence; only the completed checkpoint/episode
    writes certify."""
    from rlvr import production_terminal as terminal
    return terminal.settle_stop(ws)


def pending_claims(ws: Path) -> list[dict]:
    from rlvr import settlement_gate as gate
    return gate.pending_rulings(ws)


def run_rounds(ws: Path, sc: "Scenario", plan: list[dict]) -> dict:
    """Drive the seeded round matrix over ONE workspace.

    Healthy rounds settle + bank credit. Fault rounds are contained (the
    pipeline refuses/marks them) and then REPAIRED so every claim reaches
    a terminal state for the mission-terminal settle. Every claim is
    settled through the real blind wire; the only mocked face is the
    settler verdict.
    """
    from rlvr import launch_stash as ir

    settled = refused = failed_oracle = 0
    for step in plan:
        r = step["round"]
        claim = f"C-{r:03d}"
        dispatch_round(ws, claim, step["family"])
        payload = sc.artifact_bytes()
        art_rel = f"evidence/round-{claim}.bin"
        complete_round(ws, claim, artifact_rel=art_rel, payload=payload,
                       status="PROVEN" if step["oracle"] == "pass"
                       else "REFUTED")
        close_round(ws, claim, f"sess-{claim}")
        # the park leg rides the round (the stop no longer parks): the
        # worker's raw artifact is the settle window
        from rlvr import settlement_gate as _gate
        _parked = _gate.park_input(ws, claim, claim, [art_rel])
        assert _parked.get("parked"), (claim, _parked)
        if step["oracle"] != "pass":
            failed_oracle += 1

        fault = step["fault"]
        if fault == "tampered-artifact":
            (ws / art_rel).write_bytes(b"tampered-after-the-blind-park")
            rule_round(ws, claim, credit=step["credit"],
                       oracle_verdict=step["oracle"])
            res = settle_round(ws, claim, oracle_verdict=step["oracle"],
                               round_no=r)
            assert res.get("settled") is False, (claim, res)
            assert any(not row.get("settled")
                       for row in wire_rows(ws, claim)), claim
            (ws / art_rel).write_bytes(payload)          # the repair
            refused += 1
        elif fault == "missing-verdict":
            assert any(p["claim"] == claim
                       for p in pending_claims(ws)), claim
            refused += 1
        elif fault == "orphan-launch":
            side = f"C-ORPHAN-{r}"
            ir.record_launch(ws, side, step["family"], action_type="dispatch")
            # the frozen-ledger orphan sweep retired; the launch
            # stash itself is still parked and cleaned up directly
            stash = Path(ws) / "runs" / f"dispatch-launch-{side}.json"
            assert stash.is_file(), stash
            stash.unlink()
            refused += 1

        rule_round(ws, claim, credit=step["credit"],
                   oracle_verdict=step["oracle"])
        res = settle_round(ws, claim, oracle_verdict=step["oracle"], round_no=r)
        assert res.get("settled") is True, (claim, res)
        # Consume the ruling: a later round's round_closure blind face would
        # otherwise re-settle this claim with the pass-through oracle verdict
        # (no runs/oracle-status.json in the fixture), changing the banked
        # reward behind the test's back.
        (ws / "runs" / f"settlement-verdict-{claim}.json").unlink(
            missing_ok=True)
        rows = wire_rows(ws, claim)
        assert any(row.get("settled") for row in rows), (claim, rows)
        assert task_settlement(ws, claim) is not None, claim
        credit_round(ws)
        settled += 1
    return {"settled": settled, "refused": refused,
            "failed_oracle": failed_oracle}


def expire_activation(ws: Path) -> None:
    _write_activation(ws, expires_minutes=-5)


def renew_activation(ws: Path) -> None:
    _write_activation(ws)


# ------------------------------------------------------------- assertions

def cell_totals(ws: Path) -> tuple[float, float]:
    """(success mass, failure mass) over the settled Q cells."""
    from rlvr import q_cells
    table = q_cells.cell_table(ws, gamma=1.0)
    success = sum(float(c.get("success") or 0.0)
                  for c in table.get("cells") or [])
    failure = sum(float(c.get("failure") or 0.0)
                  for c in table.get("cells") or [])
    return success, failure


def cell_mass(ws: Path) -> float:
    success, failure = cell_totals(ws)
    return success + failure


def wire_rows(ws: Path, claim: str) -> list[dict]:
    from rlvr import consolidated_ledger as cl
    return [r for r in cl.read(ws, "settlement")
            if str(r.get("schema") or "") == "settlement-gate/1"
            and str(r.get("claim") or "") == claim]


def task_settlement(ws: Path, claim: str) -> dict | None:
    from rlvr import ledger as rl
    row = rl.fold(ws, f"task/{claim}")
    return (row or {}).get("settlement")
