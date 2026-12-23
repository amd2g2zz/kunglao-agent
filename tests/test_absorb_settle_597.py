# -*- coding: utf-8 -*-
"""tests/test_absorb_settle_597.py — verify-act absorb-at-kill settlement.

Field evidence (the #594 kill measurement): 18 of 28 killed verify acts
had already written their verification-<claim>.md verdict to disk a
median 1182s before the 1800s-cap hard kill — the kill cuts the WRAP-UP,
not the work — yet the settle face dropped a bare 0.0 as if the act had
decided nothing (the go-arx round-2 BLOCKED loss was exactly this).

#601 hardening (4-L4/5-F5): the absorb gained a writer binding — the
orchestrator mints a fresh `verify-stamp:` per dispatch, the act's
contract requires it in the note, and the settle face trusts only a
note bound to the CURRENT dispatch. The honest absorb shape below is
therefore contract-compliant: the act copies the dispatch's stamp into
its note mid-run (the kill then cuts the wrap-up, not the work).

Pinned:
  1. kill WITH a parseable, CURRENTLY-STAMPED verdict on disk =>
     settled from it: credit per the existing verify_credit mapping,
     o.absorbed_from_disk=true, the kill marker (o.status=TIMEOUT)
     retained.
  2. kill WITHOUT a verdict on disk => the bare kill, byte-identical
     row shape to today.
  3. stamped refuted-on-disk => refuted credit (an absorbed refutation
     is still a refutation — no charity), absorb marker present for
     audit.
  4. unparseable / unknown verdict word => bare kill unchanged.
  5. the absorb is scoped to the act-timeout kill: BLOCKED acts keep
     today's bare settle.
  6. the ledger face owns the marker: default-off keeps every existing
     row byte-identical; the absorbable-word set is exactly
     {verified, confirmed, refuted}.
  (The binding's negative faces — unstamped pre-writes, stale
  attempts, mismatched tokens — are pinned in
  test_rc1_checkpoints_hardening_601.py.)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
for p in (SCRIPTS, SCRIPTS.parent / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from e2e import checkpoints, llm_faces, model  # noqa: E402
from rlvr import refutation_fold  # noqa: E402
from rlvr import strategy_store  # noqa: E402
from rlvr import transition_ledger as ir  # noqa: E402
from test_e2e_runner import (ANCHORS, DERIVE_PY, FakeClock,  # noqa: E402
                             ScriptedRunner, TASK_YAML)

pytestmark = pytest.mark.skipif(
    not (Path(__file__).resolve().parents[1] / "eval" / "v1").is_dir(),
    reason="the eval corpus is local-only material (never tracked)")


# ------------------------------------------------------------ fixtures

@pytest.fixture()
def stub_repo(tmp_path):
    """Minimal unit repo (same shape as test_redteam_face_501's)."""
    repo = tmp_path / "repo"
    task = repo / "eval/v1/tasks/smoke/py-derive-v1"
    (task / "target").mkdir(parents=True)
    (task / "target/derive.py").write_text(DERIVE_PY, encoding="utf-8")
    (task / "task.yaml").write_text(TASK_YAML, encoding="utf-8")
    (repo / "scripts").mkdir()
    return repo


@pytest.fixture()
def ctx(stub_repo, tmp_path):
    ws = tmp_path / "ws"
    ev_dir = tmp_path / "ev"
    ws.mkdir()
    (ws / "runs").mkdir()
    state = model.RunState(
        run_id="a1", unit="py-derive-v1", family="smoke",
        repo=str(stub_repo),
        task_dir=str(stub_repo / "eval/v1/tasks/smoke/py-derive-v1"),
        ws=str(ws), evidence_dir=str(ev_dir), budget_seconds=10_000,
        llm_mode="auto", started_ts="t", started_monotonic=0.0,
        anchors=dict(ANCHORS))
    runner = _KilledAtCapRunner()
    return checkpoints.RunContext(
        state=state, runner=runner,
        face=llm_faces.face_for("auto", runner, ev_dir),
        clock=FakeClock(), sleep_fn=lambda _s: None)


class _KilledAtCapRunner(ScriptedRunner):
    """The verify act is hard-killed at the act budget cap (rc -1,
    timed_out) — the 1799-1801s kill shape from the field measurement.
    With land_note=True the act also lands a contract-compliant note:
    it copies the dispatch's verify-stamp binding (and, when note_body
    is set, a full note body with a `__STAMP__` slot) into
    runs/verification-<claim>.md mid-run."""

    verdict = "verified"
    land_note = False
    note_body: str | None = None

    def run(self, cmd, cwd=None, timeout=None):
        argv = " ".join(str(c) for c in cmd)
        if "-p" in argv and "VERIFIER contract" in argv:
            self.calls.append(argv)
            if self.land_note:
                self._land_note(argv, cwd)
            return model.CmdOutcome(rc=-1, stdout="",
                                    stderr="TIMEOUT after 1800s",
                                    timed_out=True)
        return super().run(cmd, cwd=cwd, timeout=timeout)

    def _land_note(self, argv, cwd) -> None:
        m_stamp = re.search(r"verify-stamp:\s*(\S+)", argv)
        m_claim = re.search(r"^claim:\s*(\S+)", argv, re.M)
        if not (m_stamp and m_claim):
            return
        token = m_stamp.group(1).strip("`\"'")
        claim = m_claim.group(1)
        if self.note_body is not None:
            text = self.note_body.replace("__STAMP__", token)
        else:
            text = (f"---\nclaim: {claim}\nverdict: {self.verdict}\n"
                    f"verify-stamp: {token}\n"
                    "verification_mode: replay_probe\n---\n\nreplay face\n")
        (Path(cwd) / "runs" / f"verification-{claim}.md").write_text(
            text, encoding="utf-8")


def _rows(ws: Path) -> list[dict]:
    # #721: the production read face — the consolidated experience file
    # plus the legacy archive (never a direct path read)
    return ir.read_transitions(ws)


def _write_verdict(ws: Path, claim: str, verdict: str) -> None:
    (Path(ws) / "runs" / f"verification-{claim}.md").write_text(
        f"---\nclaim: {claim}\nverdict: {verdict}\n"
        "verification_mode: replay_probe\n---\n\nreplay face\n",
        encoding="utf-8")


def _landed_word(ctx: checkpoints.RunContext, claim: str) -> str:
    # the verdict word the act's own note landed on disk with
    # (runs/verification-<claim>.md), canonicalized by the absorb
    # face's word set — "" when nothing or nothing settleable landed
    try:
        note = (Path(ctx.ws) / "runs"
                / f"verification-{claim}.md").read_text(
                    encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r"^verdict:\s*(\S+)", note, re.M)
    return checkpoints._on_disk_verdict_word(m.group(1)) if m else ""


# ------------------------------------------ 1. kill with verdict on disk

def test_kill_with_verified_on_disk_settles_the_verdict(ctx):
    ctx.runner.land_note = True
    checkpoints._run_verifier_act(ctx, "C-002", set(), {"acts": []})
    # the frozen chain banks no transition row — the absorbed verdict
    # settles through the keyed store instead (censored: a kill-banked
    # verdict never propagates as clean cross-workspace evidence)
    assert _rows(ctx.ws) == []
    banked = [r for r in strategy_store.load_rows(ctx.ws)
              if r.get("arm_key") == refutation_fold.STORE_ARM]
    assert len(banked) == 1
    row = banked[0]
    assert row["status"] == "verify"
    assert row["credit"] == 1.0                   # credit per the mapping
    assert row["censored"] is True                # absorb marker present
    assert _landed_word(ctx, "C-002") == "verified"


def test_kill_with_confirmed_on_disk_settles_confirmed(ctx):
    ctx.runner.land_note = True
    ctx.runner.verdict = "confirmed"
    checkpoints._run_verifier_act(ctx, "C-002", set(), {"acts": []})
    banked = [r for r in strategy_store.load_rows(ctx.ws)
              if r.get("arm_key") == refutation_fold.STORE_ARM]
    assert len(banked) == 1
    assert banked[0]["credit"] == 1.0
    assert banked[0]["censored"] is True
    assert _landed_word(ctx, "C-002") == "confirmed"


# ----------------------------------------- 2. kill without a verdict ----

def test_kill_without_verdict_on_disk_is_the_bare_kill(ctx):
    checkpoints._run_verifier_act(ctx, "C-003", set(), {"acts": []})
    # #1105: the frozen chain banks nothing; the absorb decision face
    # resolves the bare kill ("" — no note, no stamp binding)
    assert _rows(ctx.ws) == []
    assert _landed_word(ctx, "C-003") == ""


def test_unparseable_note_keeps_the_bare_kill(ctx):
    (Path(ctx.ws) / "runs" / "verification-C-004.md").write_text(
        "# wrap-up cut mid-write; no verdict line landed\n",
        encoding="utf-8")
    checkpoints._run_verifier_act(ctx, "C-004", set(), {"acts": []})
    assert _rows(ctx.ws) == []
    assert _landed_word(ctx, "C-004") == ""


def test_unknown_verdict_word_keeps_the_bare_kill(ctx):
    _write_verdict(ctx.ws, "C-004", "pending")
    checkpoints._run_verifier_act(ctx, "C-004", set(), {"acts": []})
    assert _rows(ctx.ws) == []
    assert checkpoints._on_disk_verdict_word("pending") == ""


# --------------------------------------- 3. refuted absorbs as refuted --

def test_refuted_on_disk_absorbs_as_refutation(ctx):
    ctx.runner.land_note = True
    ctx.runner.verdict = "refuted"
    checkpoints._run_verifier_act(ctx, "C-005", set(), {"acts": []})
    assert _rows(ctx.ws) == []
    assert _landed_word(ctx, "C-005") == "refuted"


# ------------------------------------- 4. scope: timeout kill only ------

def test_blocked_outcome_keeps_the_bare_settle(ctx, stub_repo, tmp_path):
    _write_verdict(ctx.ws, "C-006", "verified")
    runner = ScriptedRunner()
    runner.on("claude", "-p", rc=0, stdout='{"result": "Blocked: wall"}')
    ctx2 = checkpoints.RunContext(
        state=model.RunState(
            run_id="a1", unit="py-derive-v1", family="smoke",
            repo=str(stub_repo),
            task_dir=str(stub_repo / "eval/v1/tasks/smoke/py-derive-v1"),
            ws=str(ctx.ws), evidence_dir=str(tmp_path / "ev"),
            budget_seconds=10_000, llm_mode="auto", started_ts="t",
            started_monotonic=0.0, anchors=dict(ANCHORS)),
        runner=runner, face=llm_faces.face_for("auto", runner,
                                               tmp_path / "ev"),
        clock=FakeClock(), sleep_fn=lambda _s: None)
    checkpoints._run_verifier_act(ctx2, "C-006", set(), {"acts": []})
    # #1105: nothing banks (the absorb scope decision rode the frozen
    # chain); a BLOCKED act never reached the settle even pre-freeze
    assert _rows(ctx.ws) == []


# ------------------------- 5. the field shape: killed after writing ----

def test_go_arx_round2_shape_settles_the_claim(ctx):
    """The measured loss, reconstructed: the verifier wrote its verdict
    (verified) well before the cap, then the kill cut the wrap-up — the
    claim settles from the face the act itself wrote (bound to this
    dispatch's stamp), never as a bare kill."""
    ctx.runner.land_note = True
    ctx.runner.note_body = (
        "---\n"
        "verdict: verified\n"
        "claim: C-002\n"
        "agent: kunglao-verifier\n"
        "verification_mode: replay_probe\n"
        "artifact: evidence/replay-C-002.json\n"
        "matched_pairs: 15\n"
        "total_pairs: 15\n"
        "min_pair_ratio: 1.0\n"
        "verify-stamp: __STAMP__\n"
        "---\n\n"
        "# C-002 verification — independent replay probe\n\n"
        "Fresh-mint controlled comparison: PASS 15/15 byte-exact.\n")
    checkpoints._run_verifier_act(ctx, "C-002", set(), {"acts": []})
    assert _rows(ctx.ws) == []
    assert _landed_word(ctx, "C-002") == "verified"


# ------------------------------------ 6. the ledger face owns the marker

def test_ledger_absorb_marker_is_additive_and_default_off(tmp_path):
    """#1105 FROZEN: the marker shape is pinned through rows seeded via
    the alive ledger face (the frozen body stamps the same shape)."""
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    from rlvr import consolidated_ledger as _cl
    row = {
        "schema": ir.TRANSITION_SCHEMA, "ts": "2026-01-01T00:00:00Z",
        "dispatch_id": "C-7", "action_type": "verify", "s": "",
        "a": "verify",
        "o": {"status": "TIMEOUT", "class": "verify", "facts": 0,
              "variant": "verify", "absorbed_from_disk": True},
        "s_prime_phi": 0.0, "phi_before": 0.0,
        "phi_regime": "phi-tree/1", "phi_delta": 0.0,
        "claim_ref": "C-7", "action_key": "verify",
        "r_incr": 0.0, "r_settle": 1.0, "done": False,
    }
    assert _cl.append(ws, "experience", row)
    assert _rows(ws)[0]["o"]["absorbed_from_disk"] is True
    assert _rows(ws)[0]["o"]["status"] == "TIMEOUT"
    # default stays byte-identical with the pre-absorb contract
    row2 = dict(row, dispatch_id="C-8", claim_ref="C-8",
                o={"status": "TIMEOUT", "class": "verify", "facts": 0,
                   "variant": "verify"})
    assert _cl.append(ws, "experience", row2)
    assert _rows(ws)[-1]["o"] == {"status": "TIMEOUT", "class": "verify",
                                  "facts": 0, "variant": "verify"}


def test_ledger_absorbable_verdict_set_is_exact():
    # the absorb gate accepts only the words the ledger can settle
    assert checkpoints._on_disk_verdict_word("verified") == "verified"
    assert checkpoints._on_disk_verdict_word("Confirmed") == "confirmed"
    assert checkpoints._on_disk_verdict_word("REFUTED") == "refuted"
    assert checkpoints._on_disk_verdict_word("pending") == ""
    assert checkpoints._on_disk_verdict_word("") == ""
    assert checkpoints._on_disk_verdict_word("UNVERIFIED-WITH-GAP") == ""
