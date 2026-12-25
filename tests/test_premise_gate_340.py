# -*- coding: utf-8 -*-
"""Issue 340 scope B+C — premise-probe reconciliation gate + premise expiry.

B (reconciliation, the main blade): a dispatch needing capability X
(`_env_caps_needed` vocabulary — single source) is reconciled against
blockers/*.md env premises and runs/env-state.json. Premise claims X
unavailable + env-state shows X PASS → premise marked SUSPECT (append-only),
one-shot capability re-probe scheduled (on-demand capability channel), event
`env_premise_contradiction` emitted — and the dispatch is NOT blocked.

C (expiry): a v2 env-class blocker whose probe evidence has not refreshed
within `expires` ticks is marked INVALIDATED(stale) by the tick-hosted
mechanism (append-only history line); convergence_check._active_blockers
then excludes it; file history is preserved.

Real synthetic workspaces on disk (tmp_path) throughout — no gate-mocks.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import premise_gate  # noqa: E402
from convergence_check import _active_blockers  # noqa: E402

ENV_STATE = Path("runs") / "env-state.json"
NOW = datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _mk_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "blockers").mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        "claims:\n- id: C-001\n  status: OPEN\n  evidence_tier_attempted: 1\n",
        encoding="utf-8")
    return ws


def _write_blocker(ws: Path, stem: str = "C-1", *, claim_id: str = "C-1",
                   attributed: str = "device has no root, frida unusable",
                   probe_evidence: str = "su -c id -> su: not found (rc 1)",
                   expires: str = "12") -> Path:
    p = ws / "blockers" / f"{stem}.md"
    p.write_text(
        "---\n"
        f"claim_id: {claim_id}\n"
        "blocker_type: B1b\n"
        'reason: "spawn fails with permission-flavored stderr"\n'
        "created: 2026-09-22\n"
        'observed: "adb shell su -c id -> su: not found"\n'
        f'attributed: "{attributed}"\n'
        f'probe_evidence: "{probe_evidence}"\n'
        f"expires: {expires}\n"
        "---\n"
        "\n# Blocker\n\n- missing: frida spawn\n",
        encoding="utf-8")
    return p


def _write_env_state(ws: Path, per_capability: dict,
                     age_min: float = 0.0) -> None:
    ts = _iso(NOW - timedelta(minutes=age_min))
    (ws / ENV_STATE).write_text(json.dumps({
        "per_capability": {k: {**v, "last_probe_ts": v.get("last_probe_ts", ts)}
                           for k, v in per_capability.items()},
        "written_by": "env_state_probe", "ts": ts,
    }, indent=2), encoding="utf-8")


def _paths(ws: Path) -> dict:
    import event_loop
    event_loop.register_listener(ws, session="integ")  # the gate face
    """Mirror of test_env_drift_475's paths dict (pre_check needs the
    register/state keys even though this seam check only reads workspace)."""
    return {
        "workspace": str(ws),
        "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }


# =====================================================================
# B: premise-probe reconciliation
# =====================================================================

class TestPremiseReconciliation:
    def test_contradiction_suspect_reprobe_event_and_not_blocked(
            self, tmp_path, capsys):
        """The issue's exact regression: env-state PASS vs blocker premise
        claiming the capability unavailable. The dispatch is NOT blocked on
        the premise; the premise is marked SUSPECT, a re-probe is scheduled
        and env_premise_contradiction is emitted."""
        from worker_budget import check_env_premise
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        _write_env_state(ws, {"vm_reachable": {"status": "pass",
                                               "detail": "VM reachable"}})
        ok, msg = check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        assert ok is True, "the dispatch must NOT be blocked on the stale premise"
        text = blocker.read_text(encoding="utf-8")
        assert "[SUSPECT]" in text and "vm_reachable" in text
        pending = ws / "runs" / ".env-reprobe-pending.json"
        assert pending.exists(), "one-shot capability re-probe must be scheduled"
        data = json.loads(pending.read_text(encoding="utf-8"))
        assert "vm_reachable" in (data.get("caps") or [])
        logs = sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl"))
        assert logs, "event ledger row expected"
        rows = [json.loads(ln) for ln in
                logs[-1].read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert any(r.get("action") == "env_premise_contradiction" for r in rows)

    def test_premise_contradiction_word_registered(self):
        from event_taxonomy import EMIT_ACTIONS
        assert "env_premise_contradiction" in EMIT_ACTIONS

    def test_suspect_marker_is_append_only(self, tmp_path):
        from worker_budget import check_env_premise
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        _write_env_state(ws, {"vm_reachable": {"status": "pass",
                                               "detail": "ok"}})
        before = blocker.read_bytes()
        check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        after = blocker.read_bytes()
        assert after.startswith(before), "history append-only: old bytes are a prefix"

    def test_suspect_deduped_per_probe_ts(self, tmp_path):
        from worker_budget import check_env_premise
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        _write_env_state(ws, {"vm_reachable": {"status": "pass",
                                               "detail": "ok"}})
        for _ in range(2):
            check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        text = blocker.read_text(encoding="utf-8")
        assert text.count("[SUSPECT]") == 1
        # a FRESH probe ts is new evidence → a new marker is honest
        _write_env_state(ws, {"vm_reachable": {"status": "pass", "detail": "ok",
                                               "last_probe_ts": _iso(
                                                   NOW + timedelta(minutes=5))}})
        check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        assert blocker.read_text(encoding="utf-8").count("[SUSPECT]") == 2

    def test_missing_env_state_fail_open_unchanged(self, tmp_path):
        """Regression pin: missing env-state.json keeps the current
        fail-open behavior — no marker, no pending file, no event."""
        from worker_budget import check_env_premise
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        ok, _msg = check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        assert ok is True
        assert "[SUSPECT]" not in blocker.read_text(encoding="utf-8")
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists()
        assert not (ws / "runs" / "logs").exists()

    def test_no_contradiction_when_env_state_fail(self, tmp_path):
        """FAIL agrees with the premise — reconciliation stays silent
        (check_env_fresh's existing reject path owns that face)."""
        from worker_budget import check_env_premise
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        _write_env_state(ws, {"vm_reachable": {"status": "fail",
                                               "detail": "VM unreachable"}})
        check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        assert "[SUSPECT]" not in blocker.read_text(encoding="utf-8")

    def test_no_contradiction_when_premise_absent_or_resolved(self, tmp_path):
        from worker_budget import check_env_premise
        ws = _mk_ws(tmp_path)
        _write_env_state(ws, {"vm_reachable": {"status": "pass",
                                               "detail": "ok"}})
        # no blockers at all
        check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists()
        # resolved (INVALIDATED) blocker is not an active premise
        blocker = _write_blocker(ws)
        blocker.write_text(
            blocker.read_text(encoding="utf-8")
            + "\n- INVALIDATED 2026-09-22: manually resolved\n",
            encoding="utf-8")
        check_env_premise(_paths(ws), tier=2, tools=["vmr-shell"])
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists()

    def test_full_pre_check_allows_on_contradiction(self, tmp_path, capsys):
        """End-to-end at the dispatch-vetting seam: pre_check must not
        reject this dispatch ('REJECT envpremise' never appears)."""
        from worker_budget import pre_check
        ws = _mk_ws(tmp_path)
        (ws / "facts").mkdir()
        _write_blocker(ws)
        _write_env_state(ws, {"vm_reachable": {"status": "pass",
                                               "detail": "ok"}})
        payload = {"tool_input": {
            "name": "w-t", "description": "dynamic detonation",
            "prompt": '{"kunglao_dispatch": {"version": 1, '
                      '"claim": "C-001", "tier": 2, '
                      '"tools": ["vmr-shell"], '
                      '"method_family": "dynamic-trace", "action_type": "static_re", "context_recipe": "facts_snapshot", "verification_mode": "replay", "control": "orchestrator"}}\n'
                      "detonate "
                      "facts-snapshot: 0 facts at 2026-09-22T00:00Z"}}
        rc = pre_check(payload, _paths(ws))
        captured = capsys.readouterr()
        assert "envpremise" not in captured.err
        assert rc == 0, captured.err


# =====================================================================
# B: one-shot re-probe consumer (the on-demand capability channel)
# =====================================================================

class TestReprobeConsumer:
    def _pending(self, ws: Path) -> None:
        (ws / "runs").mkdir(parents=True, exist_ok=True)
        (ws / "runs" / ".env-reprobe-pending.json").write_text(json.dumps({
            "caps": ["vm_reachable"], "reason": "env_premise_contradiction",
            "blockers": ["C-1"], "ts": _iso(NOW), "attempts": 0,
        }), encoding="utf-8")

    def test_reprobe_via_existing_toolchain_channel(self, tmp_path):
        """The consumer must route through scripts/toolchain.py --capability
        (the on-demand capability channel) — never a reinvented probe."""
        ws = _mk_ws(tmp_path)
        (ws / "analysis_state.txt").write_text(
            "project_type=windows\n", encoding="utf-8")
        blocker = _write_blocker(ws)
        self._pending(ws)
        calls = []

        def fake_runner(argv, timeout):
            calls.append((argv, timeout))
            return 0, json.dumps({"items": [], "overall_status": "PASS"}), ""

        out = premise_gate.run_pending_reprobe(ws, runner=fake_runner)
        assert out.get("ran") is True
        assert calls, "toolchain --capability must be invoked"
        argv, _t = calls[0]
        assert "toolchain.py" in " ".join(str(a) for a in argv)
        assert "--capability" in [str(a) for a in argv]
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists(), \
            "one-shot: pending consumed"
        text = blocker.read_text(encoding="utf-8")
        assert "re-probe" in text and "PASS" in text

    def test_reprobe_failure_increments_attempts_then_consumes(self, tmp_path):
        ws = _mk_ws(tmp_path)
        (ws / "analysis_state.txt").write_text(
            "project_type=windows\n", encoding="utf-8")
        blocker = _write_blocker(ws)
        self._pending(ws)

        def failing(argv, timeout):
            return 1, "", "boom"

        premise_gate.run_pending_reprobe(ws, runner=failing)
        pending = json.loads(
            (ws / "runs" / ".env-reprobe-pending.json").read_text("utf-8"))
        assert pending["attempts"] == 1, "one failure keeps the one-shot pending"
        premise_gate.run_pending_reprobe(ws, runner=failing)
        premise_gate.run_pending_reprobe(ws, runner=failing)
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists(), \
            "3 failed attempts consume the one-shot with an honest failure note"
        assert "re-probe" in blocker.read_text(encoding="utf-8")

    def test_no_pending_is_noop(self, tmp_path):
        ws = _mk_ws(tmp_path)
        out = premise_gate.run_pending_reprobe(ws, runner=lambda a, t: (0, "", ""))
        assert out.get("ran") is False


# =====================================================================
# C: premise expiry
# =====================================================================

class TestPremiseExpiry:
    def test_stale_blocker_invalidated_after_horizon(self, tmp_path):
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires="2")
        ws_arg = Path(ws)
        t0 = datetime.now(timezone.utc)
        premise_gate.expire_stale(ws_arg, now=t0)   # fresh, stays active
        assert _active_blockers(ws_arg) == ["C-1"]
        premise_gate.expire_stale(ws_arg, now=t0 + timedelta(minutes=1))
        assert _active_blockers(ws_arg) == ["C-1"]  # 1 < 2 min
        premise_gate.expire_stale(ws_arg, now=t0 + timedelta(minutes=3))
        text = blocker.read_text(encoding="utf-8")
        assert "INVALIDATED(stale)" in text
        assert _active_blockers(ws_arg) == [], "convergence must exclude it"

    def test_invalidation_is_append_only(self, tmp_path):
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires="1")
        before = blocker.read_bytes()
        t0 = datetime.now(timezone.utc)
        premise_gate.expire_stale(Path(ws), now=t0)
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=5))
        after = blocker.read_bytes()
        assert after.startswith(before), "history preserved byte-prefix"
        assert before in after

    def test_invalidation_idempotent_within_and_across_passes(
            self, tmp_path):
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires="1")
        t0 = datetime.now(timezone.utc)
        premise_gate.expire_stale(Path(ws), now=t0)
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=5))
        first = blocker.read_text(encoding="utf-8")
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=9))
        assert blocker.read_text(encoding="utf-8") == first, \
            "already-invalidated files are not re-appended"

    def test_fresh_probe_evidence_resets_clock(self, tmp_path):
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires="2")
        t0 = datetime.now(timezone.utc)
        premise_gate.expire_stale(Path(ws), now=t0)
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=1))
        # re-verification: fresh probe evidence lands (a rewrite is a new
        # premise with new evidence — the clock restarts)
        blocker.write_text(
            blocker.read_text(encoding="utf-8").replace(
                "probe_evidence: \"su -c id -> su: not found (rc 1)\"",
                "probe_evidence: \"re-probe: id -> uid=2000 shell\""),
            encoding="utf-8")
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=2))
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=3))
        text = blocker.read_text(encoding="utf-8")
        assert "INVALIDATED(stale)" not in text
        assert _active_blockers(Path(ws)) == ["C-1"]

    def test_iso_expires_in_past_invalidates(self, tmp_path):
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires='"2026-09-01T00:00:00Z"')
        premise_gate.expire_stale(Path(ws))
        assert "INVALIDATED(stale)" in blocker.read_text(encoding="utf-8")

    def test_iso_expires_in_future_stays(self, tmp_path):
        ws = _mk_ws(tmp_path)
        future = _iso(NOW + timedelta(days=1))
        blocker = _write_blocker(ws, expires=f'"{future}"')
        premise_gate.expire_stale(Path(ws))
        assert "INVALIDATED(stale)" not in blocker.read_text(encoding="utf-8")

    def test_default_expiry_horizon_is_60_minutes(self):
        assert premise_gate.DEFAULT_EXPIRY_MIN == 60.0

    def test_missing_expires_uses_configurable_default(self, tmp_path,
                                                       monkeypatch):
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        text = blocker.read_text(encoding="utf-8").replace("expires: 12\n", "")
        blocker.write_text(text, encoding="utf-8")
        monkeypatch.setenv("KUNGLAO_PREMISE_EXPIRY_MIN", "1")
        t0 = datetime.now(timezone.utc)
        premise_gate.expire_stale(Path(ws), now=t0)
        premise_gate.expire_stale(Path(ws), now=t0 + timedelta(minutes=2))
        assert "INVALIDATED(stale)" in blocker.read_text(encoding="utf-8")

    def test_non_env_blockers_never_auto_expire(self, tmp_path):
        """A B2 user-stop blocker carries no env attribution — it is not an
        env-class premise and must not be invalidated by the sweep."""
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(
            ws, stem="C-2", claim_id="C-2",
            attributed="user stopped the session at 14:03",
            probe_evidence="stop hook signal bytes: [Stop] user",
            expires="1")
        premise_gate.expire_stale(Path(ws))
        premise_gate.expire_stale(Path(ws))
        premise_gate.expire_stale(Path(ws))
        text = blocker.read_text(encoding="utf-8")
        assert "INVALIDATED(stale)" not in text
        assert _active_blockers(Path(ws)) == ["C-2"]

    def test_legacy_shape_blocker_skipped_by_sweep(self, tmp_path):
        """No-compat ruling: legacy files are not migrated by the sweep —
        the write gate rejects them on touch; expiry ignores them."""
        ws = _mk_ws(tmp_path)
        blocker = ws / "blockers" / "C-9.md"
        blocker.write_text(
            "---\nclaim_id: C-9\nblocker_type: B1a\n---\n\nlegacy body\n",
            encoding="utf-8")
        for _ in range(5):
            premise_gate.expire_stale(Path(ws))
        assert "INVALIDATED" not in blocker.read_text(encoding="utf-8")

    def test_registry_declares_premise_expiry_mechanism(self):
        """Scope C lives in the mechanism registry — trigger/cost_class/
        cockpit_signal all three, or the registry rejects."""
        import mechanism_scheduler as ms
        res = ms.validate_registry()
        assert res["ok"], res["errors"]
        entries, _ = ms.load_registry()
        me = [e for e in entries if e["name"] == "premise_expiry"]
        assert me, "premise_expiry mechanism must be declared"
        e = me[0]
        assert e["channel"] == "tick"
        assert e["trigger"]["type"] == "tick"
        assert e["trigger"]["gate"] in ms.GATES
        assert e["cost_class"] in ms.COST_CLASSES
        assert e["cockpit_signal"].strip()
        assert e["entry"] == "scripts/premise_gate.py"

    def test_cli_entry_runs_and_writes_state(self, tmp_path):
        ws = _mk_ws(tmp_path)
        _write_blocker(ws)
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "premise_gate.py"), str(ws)],
            capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace")
        assert r.returncode == 0, r.stderr
        state = ws / "runs" / ".premise-expiry.json"
        assert state.exists()
        data = json.loads(state.read_text(encoding="utf-8"))
        assert data["schema"] == 2
        assert data["last_sweep_ts"]


# =====================================================================
# mutation strengthening: exact faces + edge branches
# =====================================================================

T0 = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)


def _no_env_blocker(ws: Path, stem: str = "C-9") -> Path:
    p = ws / "blockers" / f"{stem}.md"
    p.write_text(
        "---\n"
        f"claim_id: {stem}\n"
        "blocker_type: B2\n"
        'reason: "operator paused the session"\n'
        "created: 2026-09-22\n"
        'observed: "operator message: wait for review"\n'
        'attributed: "operator stopped the session at 14:03"\n'
        'probe_evidence: "stop hook signal bytes: [Stop] user"\n'
        "expires: 5\n"
        "---\n\n# Blocker\n\n- wait\n",
        encoding="utf-8")
    return p


class TestWarnAndFiles:
    def test_warn_line_shape(self, capsys) -> None:
        premise_gate._warn("op-x", "why-y")
        assert capsys.readouterr().err == (
            "[kunglao-agent] premise_gate WARN (fail-open): op-x: why-y\n")

    def test_blocker_files_skips_readme_dirs_and_non_md(
            self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        assert premise_gate._blocker_files(tmp_path / "absent") == []
        (ws / "blockers" / "README.md").write_text("readme\n",
                                                   encoding="utf-8")
        (ws / "blockers" / "notes.txt").write_text("x\n", encoding="utf-8")
        (ws / "blockers" / "dir.md").mkdir()
        (ws / "blockers" / "z.md").write_text("z\n", encoding="utf-8")
        (ws / "blockers" / "a.md").write_text("a\n", encoding="utf-8")
        assert [p.name for p in premise_gate._blocker_files(ws)] == [
            "a.md", "z.md"]

    def test_active_env_premises_filters(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        assert premise_gate.active_env_premises(tmp_path / "none") == []
        _write_blocker(ws, stem="C-1")
        _no_env_blocker(ws, stem="C-9")
        (ws / "blockers" / "README.md").write_text(
            "device unusable\n", encoding="utf-8")
        p3 = _write_blocker(ws, stem="C-3")
        p3.write_text(p3.read_text(encoding="utf-8")
                      + "\n- INVALIDATED 2026-09-22: done\n",
                      encoding="utf-8")
        out = premise_gate.active_env_premises(ws)
        assert [o["stem"] for o in out] == ["C-1"]
        assert set(out[0]) == {"path", "stem", "text", "phrases"}
        assert out[0]["path"] == ws / "blockers" / "C-1.md"
        assert out[0]["phrases"]

    def test_premises_for_caps_matches_keywords(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws, stem="C-1")
        hits = premise_gate.premises_for_caps(ws, {"vm_reachable"})
        assert [(h["stem"], h["cap"]) for h in hits] == [("C-1", "vm_reachable")]
        assert premise_gate.premises_for_caps(ws, {"jdwp_debug"}) == []
        assert premise_gate.premises_for_caps(ws, set()) == []


class TestMarkSuspect:
    def test_missing_file_and_line_shape(self, tmp_path, capsys) -> None:
        assert premise_gate.mark_suspect(
            tmp_path, "nope", "vm_reachable", "ts-1") is False
        ws = _mk_ws(tmp_path)
        p = ws / "blockers" / "C-1.md"
        p.write_text("body-without-newline", encoding="utf-8")
        assert premise_gate.mark_suspect(
            ws, "C-1", "vm_reachable", "ts-1", "extra detail") is True
        text = p.read_text(encoding="utf-8")
        assert text.startswith("body-without-newline\n- [SUSPECT] ")
        assert ("`vm_reachable` unavailable vs PASS " in text)
        assert ("env_premise_contradiction: premise claims `vm_reachable` "
                "unavailable, but runs/env-state.json recorded "
                "`vm_reachable` PASS (probe ts-1) — probe wins; one-shot "
                "capability re-probe scheduled (issue 340); extra detail"
                ) in text
        assert text.endswith("\n")

    def test_probe_ts_unreadable_and_no_detail(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws, stem="C-1")
        assert premise_gate.mark_suspect(
            ws, "C-1", "vm_reachable", "") is True
        text = (ws / "blockers" / "C-1.md").read_text(encoding="utf-8")
        assert "(probe ts-unreadable)" in text
        assert "issue 340);" not in text.split("issue 340)")[-1]

    def test_dedupe_same_cap_ts_and_fresh_ts(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws, stem="C-1")
        assert premise_gate.mark_suspect(
            ws, "C-1", "vm_reachable", "ts-1") is True
        assert premise_gate.mark_suspect(
            ws, "C-1", "vm_reachable", "ts-1") is False
        assert premise_gate.mark_suspect(
            ws, "C-1", "vm_reachable", "ts-2") is True
        assert premise_gate.mark_suspect(
            ws, "C-1", "mcp_bridge", "ts-1") is True
        text = (ws / "blockers" / "C-1.md").read_text(encoding="utf-8")
        assert text.count("[SUSPECT]") == 3

    def test_append_failure_warns_and_returns_false(self, tmp_path,
                                                    capsys) -> None:
        ws = _mk_ws(tmp_path)
        p = _write_blocker(ws, stem="C-1")
        p.chmod(0o444)
        try:
            assert premise_gate.mark_suspect(
                ws, "C-1", "vm_reachable", "ts-1") is False
            assert "mark_suspect: PermissionError" in capsys.readouterr().err
        finally:
            p.chmod(0o644)


class TestScheduleReprobe:
    def test_fresh_pending_exact_shape(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = premise_gate.schedule_reprobe(
            ws, {"vm_reachable"}, "env_premise_contradiction", ["C-1"])
        assert p == ws / "runs" / ".env-reprobe-pending.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        assert set(data) == {"caps", "blockers", "reason", "ts", "attempts"}
        assert data["caps"] == ["vm_reachable"]
        assert data["blockers"] == ["C-1"]
        assert data["reason"] == "env_premise_contradiction"
        assert data["attempts"] == 0
        assert isinstance(data["ts"], str) and data["ts"].endswith("Z")
        assert p.read_text(encoding="utf-8") == json.dumps(data, indent=2)

    def test_merges_sorted_unique_and_keeps_attempts(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = ws / "runs" / ".env-reprobe-pending.json"
        p.write_text(json.dumps({"caps": ["mcp_bridge"], "blockers": ["C-2"],
                                 "attempts": 2, "reason": "old",
                                 "ts": "t0"}), encoding="utf-8")
        premise_gate.schedule_reprobe(
            ws, {"vm_reachable", "mcp_bridge"}, "new", ["C-1", "C-2"])
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["caps"] == ["mcp_bridge", "vm_reachable"]
        assert data["blockers"] == ["C-1", "C-2"]
        assert data["attempts"] == 2 and data["reason"] == "new"

    def test_invalid_existing_pending_starts_fresh(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = ws / "runs" / ".env-reprobe-pending.json"
        p.write_text("not json", encoding="utf-8")
        premise_gate.schedule_reprobe(ws, {"vm_reachable"}, "r", ["C-1"])
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["caps"] == ["vm_reachable"] and data["attempts"] == 0
        p.write_text("[]", encoding="utf-8")
        premise_gate.schedule_reprobe(ws, {"vm_reachable"}, "r", ["C-1"])
        assert json.loads(p.read_text(encoding="utf-8"))["attempts"] == 0

    def test_write_failure_warns(self, tmp_path, capsys) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "runs").write_text("not a dir", encoding="utf-8")
        p = premise_gate.schedule_reprobe(ws, {"vm_reachable"}, "r", ["C-1"])
        assert p == ws / "runs" / ".env-reprobe-pending.json"
        assert "schedule_reprobe: FileExistsError" in capsys.readouterr().err


class TestEmitContradiction:
    def test_emit_row_exact(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        premise_gate._emit_contradiction(
            ws, "C-1", "vm_reachable", "ts-1")
        logs = sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl"))
        rows = [json.loads(ln) for ln in logs[-1].read_text(
            encoding="utf-8").splitlines() if ln.strip()]
        row = rows[-1]
        assert row["actor"] == "premise_gate"
        assert row["action"] == "env_premise_contradiction"
        assert row["artifact"] == "blockers/C-1.md"
        assert row["detail"] == (
            "premise claims `vm_reachable` unavailable while env-state "
            "shows PASS (probe ts-1); premise marked SUSPECT, one-shot "
            "capability re-probe scheduled")

    def test_emit_empty_probe_ts_and_failure_warns(self, tmp_path,
                                                   monkeypatch, capsys) -> None:
        ws = _mk_ws(tmp_path)
        premise_gate._emit_contradiction(ws, "C-1", "vm_reachable", "")
        logs = sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl"))
        text = logs[-1].read_text(encoding="utf-8")
        assert "(probe n/a)" in text

        def _boom(*a, **k):
            raise OSError("disk full")

        monkeypatch.setattr(premise_gate.kunglao_log, "emit", _boom)
        premise_gate._emit_contradiction(ws, "C-1", "vm_reachable", "ts-1")
        assert "_emit_contradiction: OSError: disk full" in \
            capsys.readouterr().err


class TestReconcileDispatch:
    def test_contradiction_shape_and_side_effects(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        per = {"vm_reachable": {"status": "pass",
                                "last_probe_ts": "ts-1"}}
        out = premise_gate.reconcile_dispatch(ws, {"vm_reachable"}, per)
        assert out == [{"blocker": "C-1", "cap": "vm_reachable",
                        "probe_ts": "ts-1"}]
        assert "[SUSPECT]" in blocker.read_text(encoding="utf-8")
        pending = ws / "runs" / ".env-reprobe-pending.json"
        assert json.loads(pending.read_text(encoding="utf-8"))["caps"] == [
            "vm_reachable"]
        logs = sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl"))
        assert any("env_premise_contradiction" in ln for ln in
                   logs[-1].read_text(encoding="utf-8").splitlines())

    def test_non_pass_and_non_dict_entries_skip(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws)
        assert premise_gate.reconcile_dispatch(
            ws, {"vm_reachable"}, {"vm_reachable": {"status": "fail"}}) == []
        assert premise_gate.reconcile_dispatch(
            ws, {"vm_reachable"}, {"vm_reachable": "pass"}) == []
        assert premise_gate.reconcile_dispatch(ws, set(), {}) == []
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists()

    def test_missing_probe_ts_is_empty_string(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws)
        out = premise_gate.reconcile_dispatch(
            ws, {"vm_reachable"}, {"vm_reachable": {"status": "pass"}})
        assert out == [{"blocker": "C-1", "cap": "vm_reachable",
                        "probe_ts": ""}]

    def test_already_marked_skips_reschedule(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        premise_gate.mark_suspect(ws, "C-1", "vm_reachable", "ts-1")
        out = premise_gate.reconcile_dispatch(
            ws, {"vm_reachable"},
            {"vm_reachable": {"status": "pass", "last_probe_ts": "ts-1"}})
        assert len(out) == 1
        assert not (ws / "runs" / ".env-reprobe-pending.json").exists()
        assert blocker.read_text(encoding="utf-8").count("[SUSPECT]") == 1

    def test_internal_error_never_blocks(self, tmp_path, monkeypatch,
                                         capsys) -> None:
        ws = _mk_ws(tmp_path)

        def _boom(*a, **k):
            raise ValueError("bad scan")

        monkeypatch.setattr(premise_gate, "premises_for_caps", _boom)
        assert premise_gate.reconcile_dispatch(
            ws, {"vm_reachable"}, {}) == []
        assert "reconcile_dispatch: ValueError: bad scan" in \
            capsys.readouterr().err


class TestHistoryAndPendingHelpers:
    def test_append_history_newline_and_errors(self, tmp_path, capsys) -> None:
        ws = _mk_ws(tmp_path)
        p = ws / "runs" / "h.txt"
        p.write_text("line1", encoding="utf-8")
        assert premise_gate._append_history(p, "line1", "line2") is True
        assert p.read_text(encoding="utf-8") == "line1\nline2\n"
        assert premise_gate._append_history(p, "line1\nline2\n", "line3") \
            is True
        assert p.read_text(encoding="utf-8") == "line1\nline2\nline3\n"
        bad = ws / "no-such-dir" / "h.txt"
        assert premise_gate._append_history(bad, "", "x") is False
        assert "_append_history: FileNotFoundError" in \
            capsys.readouterr().err

    def test_load_pending_shapes(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = ws / "runs" / ".env-reprobe-pending.json"
        assert premise_gate._load_pending(ws) is None
        p.write_text("{bad", encoding="utf-8")
        assert premise_gate._load_pending(ws) is None
        p.write_text("[]", encoding="utf-8")
        assert premise_gate._load_pending(ws) is None
        p.write_text('{"caps": ["vm_reachable"]}', encoding="utf-8")
        assert premise_gate._load_pending(ws) == {"caps": ["vm_reachable"]}

    def test_note_blockers_appends_each(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        a = _write_blocker(ws, stem="C-1")
        b = _write_blocker(ws, stem="C-2")
        premise_gate._note_blockers(ws, ["C-1", "C-2", "missing"], "- note")
        for p in (a, b):
            assert p.read_text(encoding="utf-8").endswith("- note\n")

    def test_project_type_reads_state_and_failure(self, tmp_path,
                                                  monkeypatch, capsys) -> None:
        ws = _mk_ws(tmp_path)
        assert premise_gate._project_type(ws) is None
        (ws / "analysis_state.txt").write_text(
            "project_type=linux\n", encoding="utf-8")
        assert premise_gate._project_type(ws) == "linux"
        monkeypatch.setitem(sys.modules, "init_state", None)
        assert premise_gate._project_type(ws) is None
        assert "project_type: ModuleNotFoundError" in \
            capsys.readouterr().err

    def test_default_runner_paths(self, tmp_path, monkeypatch) -> None:
        import subprocess as sp

        class _Done:
            returncode = 3
            stdout = "out"
            stderr = "err"

        monkeypatch.setattr(premise_gate.subprocess, "run",
                            lambda *a, **k: _Done())
        assert premise_gate._default_runner(["x"], 50) == (3, "out", "err")

        def _timeout(*a, **k):
            raise sp.TimeoutExpired(["x"], 50)

        monkeypatch.setattr(premise_gate.subprocess, "run", _timeout)
        assert premise_gate._default_runner(["x"], 50) == (
            -1, "", "timeout after 50s")

        def _oserr(*a, **k):
            raise OSError("nope")

        monkeypatch.setattr(premise_gate.subprocess, "run", _oserr)
        assert premise_gate._default_runner(["x"], 50) == (
            -1, "", "OSError: nope")

    def test_reprobe_argv_exact(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        argv = premise_gate._reprobe_argv(ws, "windows")
        assert argv == [
            sys.executable, str(premise_gate._SCRIPT_DIR / "toolchain.py"),
            str(ws), "--type", "windows", "--capability", "--json"]


class TestReprobeBranches:
    def _pending(self, ws: Path, **over) -> Path:
        data = {"caps": ["vm_reachable"], "blockers": ["C-1"],
                "reason": "env_premise_contradiction", "ts": _iso(NOW),
                "attempts": 0, **over}
        p = ws / "runs" / ".env-reprobe-pending.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_reprobe_success_evidence_and_note(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        p = self._pending(ws)
        out = {"overall_status": "pass", "items": []}
        res = premise_gate._reprobe_success(ws, p, ["C-1"], json.dumps(out))
        assert res == {"ran": True, "outcome": "pass"}
        assert not p.exists()
        ev = list((ws / "runs").glob("env-reprobe-*.json"))
        assert len(ev) == 1 and ":" not in ev[0].name
        assert json.loads(ev[0].read_text(encoding="utf-8")) == out
        text = blocker.read_text(encoding="utf-8")
        assert "capability re-probe completed: pass" in text
        assert f"evidence runs/{ev[0].name}" in text

    def test_reprobe_success_empty_and_invalid_report(self, tmp_path,
                                                      capsys) -> None:
        ws = _mk_ws(tmp_path)
        p = self._pending(ws)
        res = premise_gate._reprobe_success(ws, p, [], "")
        assert res == {"ran": True, "outcome": "completed"}
        ev = list((ws / "runs").glob("env-reprobe-*.json"))
        assert ev[0].read_text(encoding="utf-8") == "{}"
        p = self._pending(ws)
        res = premise_gate._reprobe_success(ws, p, [], "not-json")
        assert res == {"ran": True, "outcome": "completed"}
        assert "evidence json: JSONDecodeError" in capsys.readouterr().err
        p = self._pending(ws)
        res = premise_gate._reprobe_success(ws, p, [], "[1, 2]")
        assert res == {"ran": True, "outcome": "completed"}

    def test_reprobe_success_write_failure_still_consumes(
            self, tmp_path, monkeypatch, capsys) -> None:
        ws = _mk_ws(tmp_path)
        p = self._pending(ws)
        monkeypatch.setattr(premise_gate, "utc_now",
                            lambda: "2026-12-26T00:00:00Z")
        (ws / "runs" / "env-reprobe-2026-12-26T000000Z.json").mkdir()
        res = premise_gate._reprobe_success(ws, p, [], "{}")
        assert res == {"ran": True, "outcome": "completed"}
        assert "evidence: IsADirectoryError" in capsys.readouterr().err
        assert not p.exists()

    def test_reprobe_failure_retry_and_consume(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        p = self._pending(ws)
        res = premise_gate._reprobe_failure(
            ws, p, {"attempts": 0, "blockers": ["C-1"]}, ["C-1"],
            2, "", "out-text")
        assert res == {"ran": True, "outcome": "retry_scheduled",
                       "attempts": 1}
        assert json.loads(p.read_text(encoding="utf-8"))["attempts"] == 1
        res = premise_gate._reprobe_failure(
            ws, p, {"attempts": 2, "blockers": ["C-1"]}, ["C-1"],
            7, "boom", "")
        assert res == {"ran": True, "outcome": "failed_consumed",
                       "attempts": 3}
        assert not p.exists()
        text = blocker.read_text(encoding="utf-8")
        assert "FAILED after 3 attempt(s) (last rc=7: boom)" in text

    def test_reprobe_failure_prefers_out_and_truncates(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        p = self._pending(ws, attempts=2)
        premise_gate._reprobe_failure(
            ws, p, {"attempts": 2}, ["C-1"], 1, "", "o" * 300)
        text = blocker.read_text(encoding="utf-8")
        assert "(last rc=1: " + "o" * 160 + ")" in text
        assert "o" * 161 not in text

    def test_reprobe_failure_write_error(self, tmp_path, capsys) -> None:
        ws = _mk_ws(tmp_path)
        p = ws / "runs"
        res = premise_gate._reprobe_failure(
            ws, p, {"attempts": 0}, [], 1, "", "")
        assert res == {"ran": True, "outcome": "retry_scheduled",
                       "attempts": 1}
        assert "run_pending_reprobe: IsADirectoryError" in \
            capsys.readouterr().err

    def test_run_pending_no_pending_exact(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        assert premise_gate.run_pending_reprobe(ws) == {
            "ran": False, "reason": "no pending re-probe"}

    def test_run_pending_skips_without_project_type(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws)
        p = self._pending(ws)
        res = premise_gate.run_pending_reprobe(ws, runner=lambda a, t: (0, "", ""))
        assert res == {"ran": True, "outcome": "skipped_no_project_type"}
        assert not p.exists()
        assert "NOT RUN" in blocker.read_text(encoding="utf-8")

    def test_run_pending_passes_argv_and_timeout(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        (ws / "analysis_state.txt").write_text(
            "project_type=windows\n", encoding="utf-8")
        _write_blocker(ws)
        self._pending(ws)
        seen = []

        def runner(argv, timeout):
            seen.append((argv, timeout))
            return 0, json.dumps({"overall_status": "PASS"}), ""

        res = premise_gate.run_pending_reprobe(ws, runner=runner)
        assert res == {"ran": True, "outcome": "PASS"}
        assert seen == [(premise_gate._reprobe_argv(ws, "windows"),
                         premise_gate.REPROBE_TIMEOUT_S)]
        assert premise_gate.REPROBE_TIMEOUT_S == 50

    def test_run_pending_failure_path(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        (ws / "analysis_state.txt").write_text(
            "project_type=linux\n", encoding="utf-8")
        p = self._pending(ws)
        res = premise_gate.run_pending_reprobe(ws, runner=lambda a, t: (1, "", "e"))
        assert res == {"ran": True, "outcome": "retry_scheduled",
                       "attempts": 1}
        assert json.loads(p.read_text(encoding="utf-8"))["attempts"] == 1


class TestExpiryStateAndEvaluate:
    def test_expiry_minutes_config(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("KUNGLAO_PREMISE_EXPIRY_MIN", "15")
        assert premise_gate._expiry_minutes() == 15.0
        monkeypatch.setenv("KUNGLAO_PREMISE_EXPIRY_MIN", "0")
        assert premise_gate._expiry_minutes() == 60.0
        monkeypatch.setenv("KUNGLAO_PREMISE_EXPIRY_MIN", "-3")
        assert premise_gate._expiry_minutes() == 60.0
        monkeypatch.delenv("KUNGLAO_PREMISE_EXPIRY_MIN", raising=False)
        assert premise_gate._expiry_minutes() == 60.0

    def test_load_and_write_expiry_state(self, tmp_path, capsys) -> None:
        ws = _mk_ws(tmp_path)
        assert premise_gate._load_expiry_state(ws) == {}
        p = ws / "runs" / ".premise-expiry.json"
        p.write_text("{bad", encoding="utf-8")
        assert premise_gate._load_expiry_state(ws) == {}
        p.write_text("[]", encoding="utf-8")
        assert premise_gate._load_expiry_state(ws) == {}
        premise_gate._write_expiry_state(ws, {"z": 1, "a": 2})
        assert p.read_text(encoding="utf-8") == '{\n  "a": 2,\n  "z": 1\n}\n'
        assert not (ws / "runs" / ".premise-expiry.json.tmp").exists()
        assert premise_gate._load_expiry_state(ws) == {"z": 1, "a": 2}
        ws2 = tmp_path / "fresh"
        ws2.mkdir()
        premise_gate._write_expiry_state(ws2, {"ok": True})
        assert (ws2 / "runs" / ".premise-expiry.json").is_file()
        ws3 = tmp_path / "bad"
        ws3.mkdir()
        (ws3 / "runs").write_text("file", encoding="utf-8")
        premise_gate._write_expiry_state(ws3, {"ok": True})
        assert "_write_expiry_state: FileExistsError" in \
            capsys.readouterr().err

    def test_iso_utc_converts_to_z(self) -> None:
        import datetime as _dt

        tz8 = timezone(_dt.timedelta(hours=8))
        assert premise_gate._iso_utc(
            datetime(2026, 1, 1, 8, 0, tzinfo=tz8)) == "2026-01-01T00:00:00Z"

    def test_age_minutes_edges(self) -> None:
        now = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
        assert premise_gate._age_minutes("2026-01-01T00:58:30Z", now) \
            == 1.5
        assert premise_gate._age_minutes("2026-01-01T00:00:00", now) == 60.0
        assert premise_gate._age_minutes("2026-01-01T02:00:00Z", now) == 0.0
        assert premise_gate._age_minutes("garbage", now) == 0.0
        assert premise_gate._age_minutes(None, now) == 0.0

    def test_evaluate_blocker_skip_branches(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = _write_blocker(ws)
        text = p.read_text(encoding="utf-8")
        assert premise_gate._evaluate_blocker(
            p, text + "\nINVALIDATED(stale)", {}, T0) == (None, None)
        assert premise_gate._evaluate_blocker(
            p, "device unusable", {}, T0) == (None, None)
        assert premise_gate._evaluate_blocker(
            p, "device unusable without frontmatter", {}, T0) == (None, None)

    def test_evaluate_blocker_minutes_and_iso(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = _write_blocker(ws, expires="2")
        text = p.read_text(encoding="utf-8")
        st, hit = premise_gate._evaluate_blocker(p, text, {}, T0)
        assert hit is None and st["first_seen_ts"] == "2026-12-26T12:00:00Z"
        st, hit = premise_gate._evaluate_blocker(
            p, text, {"C-1": st}, T0 + timedelta(minutes=1))
        assert hit is None
        st, hit = premise_gate._evaluate_blocker(
            p, text, {"C-1": st}, T0 + timedelta(minutes=2))
        assert hit == {"blocker": "C-1",
                       "why": "2 min without probe-evidence refresh "
                              "(expires 2 min)"}

        pi = _write_blocker(ws, stem="C-2", claim_id="C-2",
                            expires='"2026-06-01T00:00:00Z"')
        ti = pi.read_text(encoding="utf-8")
        st_i, hit_i = premise_gate._evaluate_blocker(pi, ti, {}, T0)
        assert hit_i is not None and "ISO deadline" in hit_i["why"]
        assert hit_i["why"].endswith(" reached")

    def test_evaluate_blocker_missing_expires_uses_default(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = _write_blocker(ws)
        p.write_text(p.read_text(encoding="utf-8").replace("expires: 12\n", ""),
                     encoding="utf-8")
        text = p.read_text(encoding="utf-8")
        st, hit = premise_gate._evaluate_blocker(p, text, {}, T0)
        assert hit is None
        _st, hit = premise_gate._evaluate_blocker(
            p, text, {"C-1": st}, T0 + timedelta(minutes=60))
        assert hit == {"blocker": "C-1",
                       "why": "60 min without probe-evidence refresh "
                              "(expires 60 min)"}

    def test_evaluate_blocker_evidence_change_resets_clock(self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        p = _write_blocker(ws, expires="2")
        text = p.read_text(encoding="utf-8")
        st, _ = premise_gate._evaluate_blocker(p, text, {}, T0)
        changed = text.replace("su -c id -> su: not found (rc 1)",
                               "re-probe: id -> uid=2000 shell")
        st2, hit = premise_gate._evaluate_blocker(
            p, changed, {"C-1": st}, T0 + timedelta(minutes=10))
        assert hit is None
        assert st2["probe_sha"] != st["probe_sha"]
        assert st2["first_seen_ts"] == "2026-12-26T12:10:00Z"

    def test_expire_stale_ignores_schema_one_and_records_invalidated_ts(
            self, tmp_path) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires="2")
        state_path = ws / "runs" / ".premise-expiry.json"
        state_path.write_text(json.dumps({
            "schema": 1, "tick": 5,
            "blockers": {"C-1": {"probe_sha": "old",
                                 "first_seen_tick": 1}}}),
            encoding="utf-8")
        assert premise_gate.expire_stale(ws, now=T0) == []
        state = json.loads(state_path.read_text(encoding="utf-8"))
        assert state["schema"] == 2
        assert state["last_sweep_ts"] == "2026-12-26T12:00:00Z"
        assert state["blockers"]["C-1"]["first_seen_ts"] == \
            "2026-12-26T12:00:00Z"
        assert "INVALIDATED" not in blocker.read_text(encoding="utf-8")
        out = premise_gate.expire_stale(ws, now=T0 + timedelta(minutes=3))
        assert out == [{"blocker": "C-1",
                        "why": "3 min without probe-evidence refresh "
                               "(expires 2 min)"}]
        state = json.loads(state_path.read_text(encoding="utf-8"))
        assert state["blockers"]["C-1"]["invalidated_ts"] == \
            "2026-12-26T12:03:00Z"

    def test_expire_stale_append_failure_not_reported(self, tmp_path,
                                                      capsys) -> None:
        ws = _mk_ws(tmp_path)
        blocker = _write_blocker(ws, expires="1")
        premise_gate.expire_stale(ws, now=T0)  # seed the clock, fresh
        blocker.chmod(0o444)
        try:
            out = premise_gate.expire_stale(
                ws, now=T0 + timedelta(minutes=5))
            assert out == []
            assert "_append_history: PermissionError" in \
                capsys.readouterr().err
        finally:
            blocker.chmod(0o644)


class TestMainCliInProcess:
    def test_usage_and_bad_workspace(self, tmp_path, capsys) -> None:
        assert premise_gate.main([]) == 2
        assert "usage: premise_gate.py <workspace> [--json]" in \
            capsys.readouterr().err
        assert premise_gate.main([str(tmp_path / "nope")]) == 2
        assert "is not an existing directory" in capsys.readouterr().err

    def test_main_invalidates_and_prints_text(self, tmp_path, capsys) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws, expires='"2026-01-01T00:00:00Z"')
        rc = premise_gate.main([str(ws)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "premise_expiry: INVALIDATED(stale) C-1" in out
        assert "ISO deadline" in out

    def test_main_json_output(self, tmp_path, capsys) -> None:
        ws = _mk_ws(tmp_path)
        _write_blocker(ws, expires='"2026-01-01T00:00:00Z"')
        rc = premise_gate.main([str(ws), "--json"])
        out = capsys.readouterr().out
        assert rc == 0
        data = json.loads(out)
        assert set(data) == {"ts", "invalidated", "reprobe"}
        assert data["invalidated"][0]["blocker"] == "C-1"

    def test_main_reprobe_skip_line_and_error_paths(self, tmp_path,
                                                    monkeypatch, capsys) -> None:
        ws = _mk_ws(tmp_path)
        (ws / "runs" / ".env-reprobe-pending.json").write_text(
            json.dumps({"caps": ["vm_reachable"], "blockers": ["C-1"],
                        "attempts": 0}), encoding="utf-8")
        rc = premise_gate.main([str(ws)])
        assert rc == 0
        assert "premise_gate: re-probe skipped_no_project_type" in \
            capsys.readouterr().out

        def _boom(*a, **k):
            raise ValueError("sweep blew")

        monkeypatch.setattr(premise_gate, "expire_stale", _boom)
        rc = premise_gate.main([str(ws), "--json"])
        out = capsys.readouterr()
        assert rc == 0
        assert "expire_stale: ValueError: sweep blew" in out.err
        assert json.loads(out.out)["invalidated"] == []

    def test_main_reprobe_exception_is_reported(self, tmp_path,
                                                monkeypatch, capsys) -> None:
        ws = _mk_ws(tmp_path)

        def _boom(*a, **k):
            raise ValueError("reprobe blew")

        monkeypatch.setattr(premise_gate, "run_pending_reprobe", _boom)
        rc = premise_gate.main([str(ws), "--json"])
        out = capsys.readouterr().out
        assert rc == 0
        assert json.loads(out)["reprobe"] == {
            "ran": False, "reason": "ValueError: reprobe blew"}
