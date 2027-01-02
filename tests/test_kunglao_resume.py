# -*- coding: utf-8 -*-
"""Issue #466 — /kunglao-agent:resume crash/reboot breakpoint recovery (TDD).

RED on baseline (origin/dev @ 45856bd): no scripts/kunglao_resume.py, no
`resume` in skills/subcommands.yaml (3-command registry), no
skills/resume/SKILL.md, no `resume` subcommand on scripts/kunglao.py.

Scope split under test (design.md D1): external_kicker (#39) recovers the
DYING session and WRITES; resume diagnoses the CRASHED workspace and is
READ-ONLY — every test below that runs resume also asserts it left the
workspace byte-identical (file set + mtimes + ledger line count).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from _factories import write_hook_state

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SKILLS = ROOT / "skills"
REGISTRY_FILE = SKILLS / "subcommands.yaml"
RESUME_SKILL = SKILLS / "resume" / "SKILL.md"
HELP_SKILL = SKILLS / "help" / "SKILL.md"
ROOT_SKILL = ROOT / "SKILL.md"
README = ROOT / "README.md"

for _p in (str(SCRIPTS),):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _armed_ws(tmp_path: Path, *, name: str = "ws",
              heartbeat_age_min: int | None = 0,
              with_ledger: bool = True,
              with_hook_state: bool = True,
              with_event_log: bool = True,
              with_plan: bool = True,
              with_narratives: bool = True,
              with_register: bool = True,
              with_listener: bool = True,
              claims: list[dict] | None = None) -> Path:
    """A crashed-workspace fixture: the #461-armed shape minus the session.

    Same claim-register/task_spec shape as
    the read-only convergence predicate (canonical decision_face() input).
    """
    ws = tmp_path / name
    ws.mkdir(parents=True)
    (ws / "runs").mkdir()
    now = datetime.now(timezone.utc)
    # arming is the event-loop face now: a LIVE listener (this process)
    if with_listener:
        import event_loop
        event_loop.register_listener(ws, session=name)

    if with_register:
        rows = claims or [
            {"id": "C-1", "status": "OPEN", "answers_question": "q1"},
        ]
        lines = ["claims:"]
        for c in rows:
            lines.append(f"- id: {c['id']}")
            for k, v in c.items():
                if k != "id":
                    lines.append(f"  {k}: {v}")
        (ws / "claim-register.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        # the three required intake answers ride the contract (these tests
        # pin resume delegation, not the anchor interview)
        (ws / "task_spec.yaml").write_text(
            "primary_questions:\n  - q1: sample family\n"
            "goal_verbatim: legacy goal\n"
            "success_criterion: legacy criterion\n"
            "verification_method: manual\n", encoding="utf-8")

    # #748: stamp the workspace template version so the stale-workspace
    # gate (RC=5) passes — these tests are about resume's delegation
    # behavior, not about the gate itself.
    from template_version import read_skill_version
    ws_version = read_skill_version()
    (ws / "CLAUDE.md").write_text(
        f"# kunglao_template_version: {ws_version}\n", encoding="utf-8")

    facts = ws / "facts"
    facts.mkdir(exist_ok=True)
    (facts / "_INDEX.md").write_text("# _INDEX\n", encoding="utf-8")

    if heartbeat_age_min is not None:
        ts = _iso(now - timedelta(minutes=heartbeat_age_min))
        (ws / "runs" / ".heartbeat.json").write_text(
            json.dumps({"last_tick_ts": ts, "activity_ts": ts}), encoding="utf-8")

    if with_ledger:
        snap = {"type": "snapshot", "ts": _iso(now - timedelta(minutes=30)),
                "decision": "DISPATCH", "open_ids": ["C-1"],
                "active_workers": [], "blockers": [], "facts_total": 0}
        (ws / ".convergence_ledger.jsonl").write_text(
            json.dumps(snap) + "\n", encoding="utf-8")

    if with_hook_state:
        write_hook_state(ws, active_hooks=["worker_budget.py", "dispatch_gate.py"],
                         expires_at=_iso(now + timedelta(minutes=10)))

    if with_event_log:
        logs = ws / "runs" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / f"kunglao-{now:%Y-%m-%d}.jsonl").write_text(
            json.dumps({"ts": _iso(now - timedelta(minutes=25)), "actor": "orchestrator",
                        "action": "converge", "detail": "DISPATCH", "exit": 1}) + "\n",
            encoding="utf-8")

    if with_plan:
        (ws / "global_plan.txt").write_text("plan: dispatch C-1 (static first)\n", encoding="utf-8")
    if with_narratives:
        (ws / "analysis_state.txt").write_text("current_task: C-1 strings\n", encoding="utf-8")
        (ws / "progress.txt").write_text("## VERIFIED-FACTS LEDGER\n(none yet)\n", encoding="utf-8")
    return ws


def _snapshot_tree(ws: Path) -> dict:
    """relpath -> (mtime_ns, size) for every file under ws (read-only proof)."""
    out = {}
    for p in sorted(ws.rglob("*")):
        if p.is_file():
            st = p.stat()
            out[str(p.relative_to(ws))] = (st.st_mtime_ns, st.st_size)
    return out


def _ledger_lines(ws: Path) -> int:
    p = ws / ".convergence_ledger.jsonl"
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def _armed_ws_with_active_worker(tmp_path: Path) -> Path:
    """The flagship crash shape (review F1): the session died with >=1
    worker in flight — a FRESH in-progress worker-status file, so
    decide() reports active_workers=1 (and it is not a stale-worker
    annotation)."""
    ws = _armed_ws(tmp_path)
    (ws / "runs" / "worker-status-w1.md").write_text(
        "# worker w1\nstatus: in-progress\n", encoding="utf-8")
    return ws


# ===========================================================================
# 1. module + exit-code triage
# ===========================================================================

def test_module_exists_with_rc_constants() -> None:
    import kunglao_resume as kr
    assert (kr.RC_RESUMABLE, kr.RC_MANUAL, kr.RC_NO_STATE) == (0, 1, 2)


def test_empty_workspace_rc_no_state_with_init_guidance(tmp_path) -> None:
    import kunglao_resume as kr
    empty = tmp_path / "empty"
    empty.mkdir()
    rc = kr.main([str(empty)])
    assert rc == kr.RC_NO_STATE
    brief = kr.build_brief(empty)
    assert brief["verdict"] == "NO-STATE"
    guidance = json.dumps(brief, ensure_ascii=False)
    assert "/kunglao-agent:init" in guidance, "no-state must point at init"


def test_nonexistent_path_rc_no_state(tmp_path, capsys) -> None:
    import kunglao_resume as kr
    rc = kr.main([str(tmp_path / "never-existed")])
    assert rc == kr.RC_NO_STATE
    assert "/kunglao-agent:init" in capsys.readouterr().out


def test_armed_open_workspace_rc_resumable_with_real_decision(tmp_path) -> None:
    """The core drill: OPEN claim + live heartbeat -> rc 0 and the brief
    carries convergence_check's OWN decision verbatim (never recomputed)."""
    import convergence_check as cc
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    pre = cc.decision_face(ws)  # the pre-crash convergence output
    brief = kr.build_brief(ws)
    assert brief["rc"] == kr.RC_RESUMABLE
    assert brief["health"]["heartbeat"]["status"] == "ALIVE"
    d = brief["summary"]["decision"]
    assert d is not None
    assert d["decision"] == pre["decision"] == "DISPATCH"
    assert d["open_count"] == pre["open_count"] == 1
    assert d["action"] == pre["action"]
    assert brief["next_step"], "next-step advice must be non-empty"


def test_stale_heartbeat_rc_manual_with_rearm_advice(tmp_path) -> None:
    """Issue negative path: state present, loop NOT armed -> annotate +
    rc 1 + the re-arm chain (resume itself never re-arms)."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_listener=False)
    rc = kr.main([str(ws)])
    assert rc == kr.RC_MANUAL
    brief = kr.build_brief(ws)
    assert brief["health"]["heartbeat"]["status"] == "STALE"
    advice = chr(10).join(brief["advice"])
    assert "--wire-up" in advice and "event_loop.py" in advice, (
        "advice must name the event-loop re-arm chain")
    assert "listen" in advice

def test_missing_heartbeat_rc_manual(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_listener=False)
    brief = kr.build_brief(ws)
    assert brief["health"]["heartbeat"]["status"] in ("MISSING", "STALE"), (
        brief["health"]["heartbeat"])
    assert brief["rc"] == kr.RC_MANUAL


def test_blocked_decision_rc_manual(tmp_path, monkeypatch) -> None:
    """decision in MANUAL set (BLOCKED / INVALID — both exit 4 in VERDICTS)
    -> needs the self-recovery ladder / a human, not a plain continue."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    blocked = {"decision": "BLOCKED", "exit_code": 4, "action": "x",
               "open_count": 1, "partial_count": 0, "active_workers": [],
               "free_slots": 3, "worker_cap": 3, "stuck_workers": [],
               "active_blockers": ["B-1"], "failure_blocked": []}
    monkeypatch.setattr(kr, "_decide", lambda ws: blocked)
    brief = kr.build_brief(ws)
    assert brief["rc"] == kr.RC_MANUAL
    assert any("BLOCKED" in r for r in brief["manual_reasons"])


def test_missing_register_with_other_state_rc_manual(tmp_path) -> None:
    """CRITICAL degradation: register gone but ledger/facts survive ->
    counts untrustworthy, decision WITHHELD (never approximated), rc 1."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_register=False)
    brief = kr.build_brief(ws)
    assert brief["rc"] == kr.RC_MANUAL
    assert brief["summary"]["decision"] is None
    assert brief["sources"]["claim-register.yaml"] == "missing"


# ===========================================================================
# 2. crash-drill fidelity (issue acceptance: counts/decision equal pre-crash)
# ===========================================================================

def test_crash_drill_brief_matches_pre_crash_convergence(tmp_path) -> None:
    import convergence_check as cc
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, heartbeat_age_min=5)  # crash: no tick since
    pre = cc.decision_face(ws)
    brief = kr.build_brief(ws)
    d = brief["summary"]["decision"]
    for key in ("decision", "exit_code", "action", "open_count",
                "partial_count", "active_workers", "free_slots",
                "active_blockers"):
        assert d[key] == pre[key], f"resume diverged from pre-crash on {key}"
    assert brief["rc"] == kr.RC_RESUMABLE


def test_decision_counters_are_ints_not_collections(tmp_path) -> None:
    """Review F1 type pin: decide()'s counters are INTs — active_workers is
    a COUNT (convergence_check._DecideInputs.active: int), not a worker
    list. Renderers must never len()/iterate them; with a worker in flight
    the count is 1, not a 1-element list."""
    import convergence_check as cc
    import kunglao_resume as kr
    ws = _armed_ws_with_active_worker(tmp_path)
    pre = cc.decision_face(ws)
    assert pre["active_workers"] == 1, (
        f"fixture must put one worker in flight, got {pre['active_workers']!r}")
    d = kr.build_brief(ws)["summary"]["decision"]
    for key in ("open_count", "partial_count", "active_workers",
                "free_slots", "worker_cap"):
        assert isinstance(d[key], int) and not isinstance(d[key], bool), (
            f"summary.{key} must stay decide()'s int, got {type(d[key])}")


def test_resume_is_read_only(tmp_path) -> None:
    """The load-bearing contract (issue-466, as amended by issue-282 and by
    the timeline-face amendment): resume writes NOTHING except the derived
    views — the progress.txt timeline repair, the structured projection
    (runs/timeline.jsonl), and the plan view rendered FROM it
    (global_plan.txt; write-on-diff, narrative sidecar mirror allowed) —
    not the ledger (cc.main appends; decide() must be called directly),
    not state files, not even new artifacts like runs/digest.md. In the
    steady state (content already current) resume touches nothing at all."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    before_tree, before_ledger = _snapshot_tree(ws), _ledger_lines(ws)
    kr.main([str(ws), "--json"])
    after_tree = _snapshot_tree(ws)
    changed = {k for k in after_tree
               if k in before_tree and after_tree[k] != before_tree[k]}
    added = set(after_tree) - set(before_tree)
    # issue-282: progress.txt may be repaired; runs/progress-narrative.jsonl
    # (the narrative mirror it ingests) and the advisory render lock may
    # appear; the timeline-face amendment adds the projection + the plan
    # view. NOTHING else may move.
    derived_views = {"progress.txt", "global_plan.txt", "runs/timeline.jsonl"}
    assert changed <= derived_views, f"resume modified: {changed}"
    assert added <= {"runs/progress-narrative.jsonl",
                     "runs/.progress-render.lock", *derived_views}, \
        f"resume created: {added}"
    assert _ledger_lines(ws) == before_ledger, "resume appended to the ledger"
    # steady state: with the view already current, a second resume is a
    # FULL no-op (byte- and mtime-identical, issue-282 write-on-diff face)
    steady_tree = _snapshot_tree(ws)
    kr.main([str(ws), "--json"])
    assert _snapshot_tree(ws) == steady_tree, \
        "steady-state resume must not write anything"
    assert _ledger_lines(ws) == before_ledger, "resume appended to the ledger"


# ===========================================================================
# 3. degradation drills (issue acceptance: >=3 missing sources)
# ===========================================================================

def _row(brief: dict, source: str) -> dict:
    for r in brief["data_age"]:
        if r["source"] == source:
            return r
    raise AssertionError(f"data-age row missing: {source} "
                         f"(have {[r['source'] for r in brief['data_age']]})")


def test_missing_ledger_degrades_with_flag(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_ledger=False)
    brief = kr.build_brief(ws)
    assert _row(brief, ".convergence_ledger.jsonl")["exists"] is False
    assert brief["rc"] == kr.RC_RESUMABLE  # DEGRADE, not CRITICAL


def test_missing_hook_state_degrades_with_flag(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_hook_state=False)
    brief = kr.build_brief(ws)
    assert _row(brief, ".hook_state.json")["exists"] is False
    assert brief["health"]["activation"]["status"] == "MISSING"
    assert brief["rc"] == kr.RC_RESUMABLE


def test_missing_event_log_degrades_with_flag(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_event_log=False)
    brief = kr.build_brief(ws)
    assert _row(brief, "runs/logs/kunglao-*.jsonl")["exists"] is False
    assert brief["rc"] == kr.RC_RESUMABLE


def test_missing_facts_index_degrades_with_flag(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    (ws / "facts" / "_INDEX.md").unlink()
    brief = kr.build_brief(ws)
    assert _row(brief, "facts/_INDEX.md")["exists"] is False
    assert brief["rc"] == kr.RC_RESUMABLE


def test_expired_activation_flagged(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    expired = _iso(datetime.now(timezone.utc) - timedelta(minutes=5))
    write_hook_state(ws, active_hooks=[], paused_hooks=None,
                     expires_at=expired)
    brief = kr.build_brief(ws)
    assert brief["health"]["activation"]["status"] == "EXPIRED"


# ===========================================================================
# 4. data-age STALE rules (issue comment: per-class thresholds)
# ===========================================================================

def test_stale_plan_warns(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    plan = ws / "global_plan.txt"
    old = datetime.now().timestamp() - 3 * 86400  # >= 2 days
    os.utime(plan, (old, old))
    row = _row(kr.build_brief(ws), "global_plan.txt")
    assert row["flag"] == "plan-stale"


def test_plan_variant_single_source_warning(tmp_path) -> None:
    """D1-family: >1 global_plan* file -> warn (pointer FIX is #446's)."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    (ws / "global_plan.v5.yaml").write_text("plan: v5\n", encoding="utf-8")
    brief = kr.build_brief(ws)
    assert len(brief["plan"]["variants"]) >= 2


def test_stale_open_claim_annotated(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, claims=[
        {"id": "C-1", "status": "OPEN", "answers_question": "q1",
         "last_activity_at": "2026-08-17T00:00:00Z"},  # > 24h (claim_expiry line)
    ])
    brief = kr.build_brief(ws)
    assert any(s["id"] == "C-1" for s in brief["stale_claims"])


def test_stale_inprogress_worker_annotated(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    w = ws / "runs" / "worker-status-w9.md"
    w.write_text("# worker w9\nstatus: in-progress\n", encoding="utf-8")
    old = datetime.now().timestamp() - 2 * 3600  # > FRESH_WORKER_MINUTES (20)
    os.utime(w, (old, old))
    brief = kr.build_brief(ws)
    assert any(s["worker"] == "w9" for s in brief["stale_workers"])


def test_armed_registry_row_ok(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)  # listener live -> armed
    row = _row(kr.build_brief(ws), "runs/.event-loop.json")
    assert row["flag"] == "ok"


# ===========================================================================
# 5. timeline (issue req: last event -> crash point, human-readable)
# ===========================================================================

def test_breakpoint_timeline_ascending_and_names_crash_point(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, heartbeat_age_min=40)
    brief = kr.build_brief(ws)
    tl = brief["timeline"]
    assert len(tl) >= 4, "timeline must aggregate ledger/heartbeat/log/mtimes"
    ts_list = [e["ts"] for e in tl]
    assert ts_list == sorted(ts_list), "timeline must be oldest -> newest"
    assert "crash" in tl[-1]["note"].lower(), (
        "the newest signal is the crash point — label it")


def test_timeline_includes_ledger_snapshot_and_event_log(tmp_path) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    sources = {e["source"] for e in kr.build_brief(ws)["timeline"]}
    assert ".convergence_ledger.jsonl" in sources
    assert "runs/logs/kunglao-*.jsonl" in sources


# ===========================================================================
# 6. render: text + JSON
# ===========================================================================

def test_json_mode_roundtrip(tmp_path, capsys) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    rc = kr.main([str(ws), "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    for key in ("rc", "verdict", "health", "summary", "data_age",
                "timeline", "next_step", "advice", "sources"):
        assert key in data, f"json brief missing {key}"


def test_text_mode_sections(tmp_path, capsys) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    kr.main([str(ws)])
    out = capsys.readouterr().out
    for marker in ("RESUME BRIEF", "verdict", "health", "state summary",
                   "data age", "timeline", "next step"):
        assert marker.lower() in out.lower(), f"text brief missing {marker!r}"


def test_text_mode_names_convergence_as_decision_source(tmp_path, capsys) -> None:
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    kr.main([str(ws)])
    out = capsys.readouterr().out
    assert "convergence_check" in out, "brief must cite its decision source"


def test_text_mode_renders_with_worker_in_flight(tmp_path, capsys) -> None:
    """Review F1 regression: the flagship crash input (>=1 active worker at
    crash time) must render on the DEFAULT text path — was
    `TypeError: object of type 'int' has no len()` from len() on
    decide()'s int active_workers."""
    import kunglao_resume as kr
    ws = _armed_ws_with_active_worker(tmp_path)
    rc = kr.main([str(ws)])
    out = capsys.readouterr().out
    assert rc == kr.RC_RESUMABLE
    assert "workers: 1/3 (2 free)" in out, (
        f"text brief must render the in-flight worker count verbatim, got: {out!r}")


def test_kunglao_entry_text_mode_with_worker_in_flight(tmp_path) -> None:
    """Review F1 regression, second entry point: `kunglao.py resume` (text
    mode, no --json) must render the in-flight-worker brief, not a
    traceback."""
    ws = _armed_ws_with_active_worker(tmp_path / "cli")
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "kunglao.py"), "resume", str(ws)],
        capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=str(ROOT))
    assert r.returncode == 0, f"stdout={r.stdout[-400:]}\nstderr={r.stderr[-400:]}"
    assert "workers: 1/3" in r.stdout
    assert "Traceback" not in r.stderr


def test_text_mode_counters_withheld_not_faked_when_register_missing(
        tmp_path, capsys) -> None:
    """Counters are withheld ('-') when the decision is withheld — never
    faked as 0 (the old `x or []` fallback rendered a false 0)."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path, with_register=False)
    rc = kr.main([str(ws)])
    out = capsys.readouterr().out
    assert rc == kr.RC_MANUAL
    assert "workers: -/-" in out


def test_render_crash_exits_rc_error_with_distinct_message(
        tmp_path, capsys, monkeypatch) -> None:
    """Review F4: an unexpected internal failure must not surface as a bare
    traceback exiting rc 1 — silently colliding with RC_MANUAL's
    needs-a-manual-step verdict. It exits RC_ERROR (same 1, triage surface
    stable) with a stderr message that names it a tool failure."""
    import kunglao_resume as kr

    def _boom(brief: dict) -> str:
        raise RuntimeError("render exploded")

    monkeypatch.setattr(kr, "render_text", _boom)
    rc = kr.main([str(_armed_ws(tmp_path))])
    err = capsys.readouterr().err
    assert rc == kr.RC_ERROR == kr.RC_MANUAL, "RC_ERROR keeps the 0/1/2 triage"
    assert "internal error" in err.lower()
    assert "render exploded" in err, "the underlying exception must survive"
    assert "not a" in err.lower() and "verdict" in err.lower(), (
        "the message must distinguish tool failure from a workspace verdict")


# ===========================================================================
# 7. routing — #456 single source, four-command surface (issue acceptance)
# ===========================================================================

def _registry() -> dict:
    data = yaml.safe_load(REGISTRY_FILE.read_text(encoding="utf-8"))
    return data["subcommands"]


def test_registry_covers_four_commands() -> None:
    reg = _registry()
    # #466 acceptance: registry must be the four-command set; #746 added
    # upgrade to the user-facing slash-command UX surface (the CLI was
    # workspace-internal via #726, now promoted per user 2026-08-26).
    assert set(reg) == {"init", "analysis", "help", "resume", "upgrade"}, (
        f"#466 acceptance: registry must be the four-command set (now five "
        f"after #746): got {sorted(reg)}")


def test_registry_resume_record_complete() -> None:
    rec = _registry()["resume"]
    for field in ("invocation", "argument-hint", "zero-args",
                  "missing-args", "example", "next-step"):
        assert str(rec.get(field, "")).strip(), f"resume.{field} empty"
    assert "<workspace>" in rec["argument-hint"]
    assert rec["invocation"].startswith("/kunglao-agent:resume")


def test_resume_skill_hint_and_no_args_section() -> None:
    text = RESUME_SKILL.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert m, "skills/resume/SKILL.md needs YAML frontmatter"
    fm = yaml.safe_load(m.group(1))
    assert fm.get("argument-hint") == _registry()["resume"]["argument-hint"], (
        "resume hint drifts from subcommands.yaml (#413 defect class)")
    body = text[m.end():]
    sec = re.search(r"^## No arguments.*?$(.*?)(?=^## )", body, re.S | re.M)
    assert sec, "resume needs a '## No arguments' guided-prompt section"
    low = sec.group(1).lower()
    assert "guided" in low and "never guess" in low
    assert "workspace" in low


def test_root_menu_and_routing_render_resume() -> None:
    body = ROOT_SKILL.read_text(encoding="utf-8")
    menu = re.search(r"^## No arguments.*?$(.*?)(?=^## )", body, re.S | re.M).group(1)
    rec = _registry()["resume"]
    assert "/kunglao-agent:resume" in menu, "menu missing the resume command"
    assert rec["example"] in menu, "menu missing the resume example"
    routing = re.search(r"^## Routing$(.*?)(?=^## )", body, re.S | re.M)
    assert routing and "resume" in routing.group(1).lower(), (
        "Routing section must route the resume token")
    assert "crashed" in menu.lower() or "reboot" in menu.lower(), (
        "menu must say what resume is for (crash/reboot recovery)")


def test_readme_and_help_tables_carry_resume_row() -> None:
    # 2026-09-06 re-pin (#96): the README's Subcommands row carries the args
    # inside the same backtick span (`/kunglao-agent:resume <workspace>`), so
    # the standalone backticked token is gone; pin the unbackticked token and
    # the row's when-to-use cell (crash/reboot recovery) instead.
    readme = README.read_text(encoding="utf-8")
    assert "/kunglao-agent:resume" in readme
    assert "after a crash, reboot" in readme, (
        "the resume row must say what it is for (crash/reboot recovery)")
    help_text = HELP_SKILL.read_text(encoding="utf-8")
    assert "/kunglao-agent:resume" in help_text


def test_kunglao_entry_resume_subcommand_delegates(tmp_path) -> None:
    """scripts/kunglao.py resume <ws> --json == kunglao_resume.main — the
    unified entry must carry the subcommand (issue routing requirement)."""
    ws = _armed_ws(tmp_path / "cli")
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "kunglao.py"), "resume", str(ws), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=str(ROOT))
    assert r.returncode == 0, f"stdout={r.stdout[-400:]}\nstderr={r.stderr[-400:]}"
    data = json.loads(r.stdout)
    assert data["summary"]["decision"]["decision"] == "DISPATCH"


def test_cli_matrix_registers_resume_cli() -> None:
    """kunglao_resume.py is a real CLI -> it belongs in the CLIS registry
    (test_cli_matrix) so --help stays convergent."""
    src = (ROOT / "tests" / "test_cli_matrix.py").read_text(encoding="utf-8")
    assert "kunglao_resume.py" in src


def test_text_mode_frames_the_decision_as_an_advisory_next_step(
        tmp_path, capsys) -> None:
    """State-machine advice is an ADVISORY next step, not an authoritative
    decision: the render names the source and keeps the advisory frame."""
    import kunglao_resume as kr
    ws = _armed_ws(tmp_path)
    kr.main([str(ws)])
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln.startswith("advisory next-step:")]
    assert lines and "(exit " in lines[0]
    assert "advisory from convergence_check.decision_face" in out
    assert not any(ln.startswith("decision:") for ln in out.splitlines())


# ===========================================================================
# 8. strict data-age / helper contract pins
# ===========================================================================

def _set_mtime(path: Path, when: datetime) -> None:
    ts = when.timestamp()
    os.utime(path, (ts, ts))


def _full_age_ws(tmp_path: Path, now: datetime) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs" / "logs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "blockers").mkdir()
    (ws / "claim-register.yaml").write_text(
        "claims:\n  - id: C-1\n    status: OPEN\n", encoding="utf-8")
    (ws / "facts" / "_INDEX.md").write_text("idx\n", encoding="utf-8")
    (ws / ".convergence_ledger.jsonl").write_text("{}\n", encoding="utf-8")
    (ws / "runs" / "worker-status-C-1.md").write_text(
        "status: in-progress\n", encoding="utf-8")
    (ws / "task_spec.yaml").write_text("primary_questions: []\n",
                                       encoding="utf-8")
    (ws / "analysis_state.txt").write_text("state\n", encoding="utf-8")
    (ws / "global_plan.txt").write_text("plan\n", encoding="utf-8")
    (ws / "progress.txt").write_text("progress\n", encoding="utf-8")
    (ws / "blockers" / "B-1.md").write_text("open blocker\n", encoding="utf-8")
    (ws / "runs" / "digest.md").write_text("digest\n", encoding="utf-8")
    ev_ts = (now - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (ws / "runs" / "logs" / "kunglao-2026-12-26.jsonl").write_text(
        json.dumps({"ts": ev_ts, "actor": "a", "action": "b"}) + "\n",
        encoding="utf-8")
    first = now - timedelta(minutes=30)
    for rel in ("claim-register.yaml", "facts/_INDEX.md",
                ".convergence_ledger.jsonl", "runs/worker-status-C-1.md",
                "task_spec.yaml", "analysis_state.txt", "global_plan.txt",
                "progress.txt", "runs/digest.md"):
        _set_mtime(ws / rel, first)
    _set_mtime(ws / "blockers", first)
    expires = (now + timedelta(minutes=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_hook_state(ws, active_hooks=["completion_gate"],
                     expires_at=expires)
    # a live listener + an open claim makes the heartbeat leg ALIVE
    import event_loop
    event_loop.register_listener(ws, session="age-t")
    return ws


def test_data_age_rows_full_workspace_exact(tmp_path) -> None:
    import kunglao_resume as kr
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    ws = _full_age_ws(tmp_path, now)
    rows = kr._data_age_rows(ws, now)
    assert rows == [
        {"source": "claim-register.yaml", "class": "claims",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "facts/_INDEX.md", "class": "facts",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": ".convergence_ledger.jsonl", "class": "events",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "runs/worker-status-*.md", "class": "workers",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "task_spec.yaml", "class": "value",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "analysis_state.txt", "class": "narrative",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "global_plan.txt", "class": "plan",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "progress.txt", "class": "narrative",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "blockers/", "class": "blockers",
         "exists": True, "age_min": 30.0, "flag": "ok"},
        {"source": "runs/.event-loop.json", "class": "liveness",
         "exists": True, "age_min": None, "flag": "ok"},
        {"source": ".hook_state.json", "class": "activation",
         "exists": True, "age_min": -90.0, "flag": "ok"},
        {"source": "runs/logs/kunglao-*.jsonl", "class": "eventlog",
         "exists": True, "age_min": 15.0, "flag": "ok"},
        {"source": "runs/digest.md", "class": "digest",
         "exists": True, "age_min": 30.0, "flag": "ok"},
    ]
    assert kr._sources_flags(rows) == {
        r["source"]: "present" for r in rows}


def test_data_age_rows_missing_workspace_exact(tmp_path) -> None:
    import kunglao_resume as kr
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    ws = tmp_path / "empty"
    ws.mkdir()
    rows = kr._data_age_rows(ws, now)
    assert [(r["source"], r["class"], r["exists"], r["age_min"], r["flag"])
            for r in rows] == [
        ("claim-register.yaml", "claims", False, None, "critical-missing"),
        ("facts/_INDEX.md", "facts", False, None, "missing"),
        (".convergence_ledger.jsonl", "events", False, None, "missing"),
        ("runs/worker-status-*.md", "workers", False, None, "missing"),
        ("task_spec.yaml", "value", False, None, "missing"),
        ("analysis_state.txt", "narrative", False, None, "missing"),
        ("global_plan.txt", "plan", False, None, "missing"),
        ("progress.txt", "narrative", False, None, "missing"),
        ("blockers/", "blockers", False, None, "missing"),
        ("runs/.event-loop.json", "liveness", False, None, "stale"),
        (".hook_state.json", "activation", False, None, "missing"),
        ("runs/logs/kunglao-*.jsonl", "eventlog", False, None, "missing"),
        ("runs/digest.md", "digest", False, None, "missing"),
    ]
    assert kr._sources_flags(rows) == {
        r["source"]: "missing" for r in rows}


def test_data_age_rows_stale_plan_and_expired_activation(tmp_path) -> None:
    import kunglao_resume as kr
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    ws = _full_age_ws(tmp_path, now)
    old = now - timedelta(days=3)
    _set_mtime(ws / "global_plan.txt", old)
    write_hook_state(ws, active_hooks=["completion_gate"],
                     expires_at="2026-12-26T11:00:00Z")
    (ws / "runs" / ".event-loop.json").write_text(
        json.dumps({"schema": "event-loop/1", "listeners": [],
                    "events": []}), encoding="utf-8")
    rows = {r["source"]: r for r in kr._data_age_rows(ws, now)}
    assert rows["global_plan.txt"]["age_min"] == 4320.0
    assert rows["global_plan.txt"]["flag"] == "plan-stale"
    assert rows["global_plan.txt"]["exists"] is True
    assert rows[".hook_state.json"]["flag"] == "expired"
    assert rows[".hook_state.json"]["age_min"] == 60.0
    assert rows["runs/.event-loop.json"]["flag"] == "stale"
    assert rows["runs/.event-loop.json"]["age_min"] is None


def test_parse_fmt_and_age_minutes_contracts() -> None:
    import kunglao_resume as kr
    assert kr._parse_ts(None) is None
    assert kr._parse_ts("") is None
    assert kr._parse_ts(123) is None
    assert kr._parse_ts("garbage") is None
    parsed = kr._parse_ts("2026-01-02T03:04:05Z")
    assert parsed == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert kr._fmt_ts(aware) == "2026-01-02T03:04:05Z"
    assert kr._fmt_ts(None) == "(none)"
    assert kr._age_minutes(None, aware) is None
    assert kr._age_minutes(aware - timedelta(minutes=7, seconds=30),
                           aware) == 7.5


def test_mtime_newest_and_fresh_workers(tmp_path) -> None:
    import kunglao_resume as kr
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    ws = tmp_path / "ws"
    runs = ws / "runs"
    runs.mkdir(parents=True)
    assert kr._mtime(runs / "nope") is None
    assert kr._newest([]) is None
    a = runs / "worker-status-a.md"
    b = runs / "worker-status-b.md"
    a.write_text("status: in-progress\n", encoding="utf-8")
    b.write_text("status: done\n", encoding="utf-8")
    real_now = datetime.now(timezone.utc)
    _set_mtime(a, real_now - timedelta(minutes=5))
    _set_mtime(b, real_now - timedelta(minutes=2))
    assert kr._mtime(a) == real_now - timedelta(minutes=5)
    assert kr._newest([a, b]) == real_now - timedelta(minutes=2)
    assert kr.has_fresh_workers(runs, fresh_minutes=30) is True
    assert kr.has_fresh_workers(runs / "missing", fresh_minutes=30) is False
    assert kr.has_fresh_workers(runs, fresh_minutes=1) is False
    _set_mtime(a, real_now - timedelta(minutes=60))
    assert kr._stale_workers(ws, real_now) == [
        {"worker": "a", "age_min": 60.0}]


def test_plan_health_and_blocker_ids(tmp_path) -> None:
    import kunglao_resume as kr
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    ws = tmp_path / "ws"
    ws.mkdir()
    assert kr._plan_health(ws, now) == {
        "exists": False, "age_min": None, "stale": False, "variants": []}
    (ws / "global_plan.txt").write_text("p\n", encoding="utf-8")
    (ws / "global_plan.v2.txt").write_text("p2\n", encoding="utf-8")
    _set_mtime(ws / "global_plan.txt", now - timedelta(hours=47))
    plan = kr._plan_health(ws, now)
    assert plan["variants"] == ["global_plan.txt", "global_plan.v2.txt"]
    assert plan["exists"] is True and plan["stale"] is False
    assert plan["age_min"] == 2820.0
    _set_mtime(ws / "global_plan.txt", now - timedelta(hours=48))
    plan2 = kr._plan_health(ws, now)
    assert plan2["stale"] is True and plan2["age_min"] == 2880.0
    assert kr._blocker_ids(ws, None) == []
    assert kr._blocker_ids(ws, {"blockers": ["B-9"]}) == ["B-9"]
    assert kr._blocker_ids(ws, {"blockers": []}) == []
    (ws / "blockers").mkdir()
    (ws / "blockers" / "b-2.md").write_text("open\n", encoding="utf-8")
    (ws / "blockers" / "b-1.md").write_text("invalidated\n",
                                            encoding="utf-8")
    assert kr._blocker_ids(ws, None) == ["b-2"]
    assert kr._blocker_ids(ws, {"other": 1}) == ["b-2"]


def test_gate_rejections_and_last_event(tmp_path) -> None:
    import kunglao_resume as kr
    ws = tmp_path / "ws"
    pass_dir = ws / "runs" / "logs"
    pass_dir.mkdir(parents=True)
    assert kr._gate_rejections(ws) is None
    rej = ws / "runs" / "gate-rejections.jsonl"
    rej.write_text("\n", encoding="utf-8")
    assert kr._gate_rejections(ws) is None
    rows = [{"claim": f"C-{i}"} for i in range(7)]
    rej.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                   encoding="utf-8")
    doc = kr._gate_rejections(ws)
    assert doc["total"] == 7
    assert [r["claim"] for r in doc["last"]] == ["C-2", "C-3", "C-4",
                                                 "C-5", "C-6"]
    rej.write_text('"scratch"\n', encoding="utf-8")
    assert kr._gate_rejections(ws) is None
    assert kr._last_structured_event(ws) is None
    (pass_dir / "kunglao-a.jsonl").write_text(
        json.dumps({"ts": "T1", "actor": "a1", "action": "x1"}) + "\n",
        encoding="utf-8")
    (pass_dir / "kunglao-b.jsonl").write_text(
        "not json\n" + json.dumps({"ts": "T2", "actor": "a2",
                                   "action": "x2"}) + "\n",
        encoding="utf-8")
    assert kr._last_structured_event(ws) == {
        "ts": "T2", "file": "kunglao-b.jsonl", "actor": "a2", "action": "x2"}


def test_activation_health_contract(tmp_path) -> None:
    import kunglao_resume as kr
    now = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    ws = tmp_path / "ws"
    ws.mkdir()
    assert kr._activation_health(ws, now) == {
        "status": "MISSING", "expires_at": None, "active_hooks": []}
    write_hook_state(ws, active_hooks=["completion_gate", "write_guard"],
                     expires_at="2026-12-26T12:30:00Z")
    assert kr._activation_health(ws, now) == {
        "status": "ACTIVE", "expires_at": "2026-12-26T12:30:00Z",
        "active_hooks": ["completion_gate", "write_guard"]}
    write_hook_state(ws, active_hooks=["completion_gate"],
                     expires_at="2026-12-26T11:00:00Z")
    assert kr._activation_health(ws, now)["status"] == "EXPIRED"
    assert kr._open_hypotheses(ws) == {"open_count": 0, "pointers": []}
