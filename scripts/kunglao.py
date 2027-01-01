#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kunglao.py — kunglao-agent unified entry point (Phase 3 E3.1).

Replaces the 31 scattered CLIs with subcommands, each composing existing
script pure functions. Output contract (JSON + exit codes) is FROZEN to
match the legacy scripts — worker_pulse.py parses convergence_check --json
via subprocess (worker_pulse.py:258), so byte-identical output is mandatory
for that face. The priority leg now reads priority_ratio.py --json
(worker_pulse.py:296) — the #107 Thompson ranker — and carries no
byte-identity constraint on kunglao.py (which has no priority subcommand).

E3.1 criteria: kunglao.py decide <ws> --json == convergence_check.py <ws> --json
(byte-identical diff on same fixture).

Subcommands (Phase 3, first wave):
  decide    <- convergence_check.decide (M1)
  verify    <- kunglao_verify.main (M3)
  record    <- kunglao_record.main (M4)
  health    <- convergence_health (M5)
  resume    <- kunglao_resume.main (#466 crash/reboot brief, read-only)

Usage:
    python kunglao.py decide <workspace> --json
    python kunglao.py verify <workspace> <fact_id> [--json]
    python kunglao.py record <workspace> --event '<json>'
    python kunglao.py health <workspace>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import convergence_check as cc
import template_version

from _hooks_path import load_module_by_path  # #863 Family B: loader delegation (#671 authority)


# Exit codes used by the stale-workspace gate (#748).
#   5 = workspace template stamp is older than the active skill version, or
#       the stamp is missing entirely — refuse with an explicit "run
#       /kunglao-agent:upgrade <ws> first" rather than silently letting the
#       loop run against a stale workspace (the #717 三层闸门 escape pattern).
RC_STALE_WORKSPACE = 5

# #754 T3: analysis-entry heartbeat verify failure — monitoring is not
# verifiably alive (<2 consecutive ticks / cadence gap > 2x interval /
# last tick > STALE_MINUTES). Distinct from rc=5 so SKILL.md can map each
# refusal to its exact remediation.
RC_HEARTBEAT_VERIFY_FAIL = 6

# The required intake answers (goal verbatim / success criterion /
# verification method) are missing from task_spec.yaml — analysis entry
# refuses until the init interview collects them. Never a guessed default:
# a blank field or an out-of-enum method is missing.
RC_ORACLE_ANCHORS_MISSING = 7


def cmd_decide(args) -> int:
    ws = Path(args.workspace).resolve()
    if args.json:
        # Legacy contract: convergence_check --json emits decision dict + exit code
        d = cc.decide(ws)
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return d["exit_code"]
    # Human mode: render cc.decide() via convergence_check's own _human —
    # never call cc.main(), whose argparse would re-parse the ROUTER's argv
    # (["decide", <ws>]) and SystemExit 2 (issue #370).
    d = cc.decide(ws)
    print(cc._human(d))
    return d["exit_code"]


def cmd_verify(args) -> int:
    """M3 VERIFY: delegate to kunglao_verify.main (L1 mechanical + L2 redteam)."""
    import kunglao_verify as kv
    argv = [str(args.workspace)]
    if args.fact_id:
        argv.append(args.fact_id)
    if args.json:
        argv.append("--json")
    return kv.main(argv)


def cmd_record(args) -> int:
    """M4 RECORD: delegate to kunglao_record.main (ledger idempotent append)."""
    import kunglao_record as kr
    argv = [str(args.workspace)]
    if args.event:
        argv += ["--event", args.event]
    if args.claim_migrate:
        argv += ["--claim-migrate"] + args.claim_migrate
    if args.read is not None:
        argv += ["--read", args.read] if args.read else ["--read"]
    return kr.main(argv)


def cmd_health(args) -> int:
    """M5 health: compose convergence_health's module functions directly —
    never ch.main(), whose argparse would re-parse the ROUTER's argv
    (["health", <ws>]) and SystemExit 2 (issue #370)."""
    import convergence_health as ch
    ws = Path(args.workspace).resolve()
    ledger = ch._read_ledger(ws)
    if not ledger:
        print(f"FAIL: no {ch.LEDGER_NAME} under {ws} (run convergence_check.py first)",
              file=sys.stderr)
        return ch.EXIT_NO_DATA
    r = ch.assess(ledger, ws=ws)  # ws -> #127 detector liveness telemetry
    # the vocabulary block is an ON-DEMAND operator face: merged HERE,
    # never inside assess() — the dispatch gate's per-hook subprocess
    # call must not pay the usage scan.
    r.update(ch.family_vocabulary(ws))
    print(ch._human(r))
    return r["exit_code"]


def _load_upgrade_module():
    """#863 Family B loader (same pattern cmd_upgrade uses): the #5
    pending-merge marker contract (path constants + record reader/clearer)
    is single-sourced in kunglao_upgrade; check-stale borrows it instead of
    duplicating the relpaths."""
    mod_path = Path(__file__).resolve().parent / "kunglao_upgrade.py"
    return load_module_by_path("kunglao_upgrade", mod_path)


def _resolve_pending_merge(ws: Path) -> int:
    """#5 explicit escape hatch: clear the pending CLAUDE.md manual-merge
    marker. Idempotent — no marker is a clean rc 0."""
    up = _load_upgrade_module()
    if up.pending_merge_record(ws) is None:
        print(f"no pending CLAUDE.md merge marker under {ws} — nothing to "
              f"resolve (check-stale semantics unchanged)")
        return 0
    try:
        up.clear_pending_merge(ws)
    except OSError as exc:
        print(f"kunglao: FAILED to remove {up.PENDING_MERGE_REL} under "
              f"{ws} ({exc}) — remove it by hand", file=sys.stderr)
        return 1
    print(f"cleared {up.PENDING_MERGE_REL} under {ws} — now finish the "
          f"refresh: run /kunglao-agent:upgrade {ws}, then check-stale "
          f"to confirm")
    return 0


def cmd_check_stale(args) -> int:
    """#748: stale-workspace gate — emit a JSON envelope and exit 5 when the
    workspace stamp is older than the active skill version (or missing
    entirely). Used by `/kunglao-agent:analysis` and `/kunglao-agent:resume`
    SKILL.md bodies as the first step of entry.

    JSON envelope:

        {
          "status":     "stale" | "current" | "no-stamp" | "deploy-drift"
                      | "manual-merge-pending",
          "rc":         0 | 5,
          "workspace_stamp": "0.1.0" | null,
          "skill_version":   "0.1.3",
          "advice":     "run /kunglao-agent:upgrade <workspace> first" | null
        }

    #5: a `manual-merge-pending` status replaces the endless stale loop when
    a previous upgrade's CLAUDE.md collect-and-merge REFUSED a user-edited
    body (upgrade leaves runs/claudemd-pending-merge.yaml + a diff report).
    The rc stays 5 — the frame IS still stale — but the advice is now the
    sanctioned recovery path: review the diff, merge manually, clear the
    marker with `check-stale --resolve`, re-run the upgrade. `--resolve`
    alone clears the marker (rc 0) and restores normal semantics.
    """
    ws = Path(args.workspace).resolve()
    if getattr(args, "resolve", False):
        return _resolve_pending_merge(ws)
    skill_v = template_version.read_skill_version()
    ws_v = template_version.read_workspace_version(ws)
    if ws_v is None:
        envelope = {
            "status": "no-stamp",
            "rc": RC_STALE_WORKSPACE,
            "workspace_stamp": None,
            "skill_version": skill_v,
            "advice": f"run /kunglao-agent:init {ws} first",
        }
        print(json.dumps(envelope, ensure_ascii=False))
        return RC_STALE_WORKSPACE
    try:
        # parse-validation only — the call raises on an unparseable stamp
        template_version._semver_tuple(ws_v)
        template_version._semver_tuple(skill_v)
    except Exception:
        envelope = {
            "status": "stale",
            "rc": RC_STALE_WORKSPACE,
            "workspace_stamp": ws_v,
            "skill_version": skill_v,
            "advice": f"workspace stamp {ws_v!r} not parseable — "
                      f"run /kunglao-agent:init {ws} first",
        }
        print(json.dumps(envelope, ensure_ascii=False))
        return RC_STALE_WORKSPACE
    if ws_v != skill_v:
        # 0.1.6 sweep: EXACT-match gate (string equality — a .post agent
        # or workspace is a mismatch too; the semver tuple is kept only
        # for the unparseable-stamp face above). A workspace stamped
        # OLDER **or NEWER** than the skill refuses (the #5 pending-merge
        # recovery path still applies on the mismatch side).
        # #5: a pending manual-merge marker means a previous upgrade run
        # already REFUSED here — repeating "run /upgrade first" would loop
        # forever (the merge refusal is exactly what keeps the stamp stale).
        # Surface the sanctioned recovery path instead.
        up = _load_upgrade_module()
        pending = up.pending_merge_record(ws)
        if pending is not None:
            diff_rel = str(pending.get("diff_report")
                           or up.PENDING_MERGE_DIFF_REL)
            diff_path = Path(diff_rel)
            if not diff_path.is_absolute():
                diff_path = ws / diff_path
            reason = str(pending.get("reason") or "(unspecified)")
            envelope = {
                "status": "manual-merge-pending",
                "rc": RC_STALE_WORKSPACE,
                "workspace_stamp": ws_v,
                "skill_version": skill_v,
                "pending_since": pending.get("created"),
                "pending_reason": reason,
                "diff_report": str(diff_path),
                "advice": (
                    "CLAUDE.md auto-merge was refused during a previous "
                    f"upgrade ({reason}); review the diff at {diff_path}, "
                    "merge it into CLAUDE.md manually, then clear the "
                    "marker: python scripts/kunglao.py check-stale "
                    f"--resolve {ws} — and re-run /kunglao-agent:upgrade "
                    f"{ws}"),
            }
            print(json.dumps(envelope, ensure_ascii=False))
            return RC_STALE_WORKSPACE
        envelope = {
            "status": "stale",
            "rc": RC_STALE_WORKSPACE,
            "workspace_stamp": ws_v,
            "skill_version": skill_v,
            "advice": f"run /kunglao-agent:upgrade {ws} first "
                      f"(stamp {ws_v} != skill {skill_v} — exact match "
                      f"required; upgrade is the only path forward)",
        }
        print(json.dumps(envelope, ensure_ascii=False))
        return RC_STALE_WORKSPACE
    # #783 T5 third criterion: deployed framework copies are present
    # (phase-2 semantics) — the manifest digest decides, not just the stamp.
    # Priority: no-stamp > stale(version) > deploy-drift > current (a
    # version upgrade overwrites the copies, so stale wins on purpose).
    if (ws / ".claude" / "hooks").is_dir():
        import deploy_manifest as deploy_manifest
        try:
            drift = deploy_manifest.deploy_drift(ws)
        except Exception as exc:  # noqa: BLE001 — fail loud-ish, stay a gate
            drift = {"drift": True, "reason": f"probe-error:{exc}",
                     "observed": None, "expected": None,
                     "carrier_digest": None}
        if drift.get("drift"):
            envelope = {
                "status": "deploy-drift",
                "rc": RC_STALE_WORKSPACE,
                "workspace_stamp": ws_v,
                "skill_version": skill_v,
                "drift_reason": drift.get("reason"),
                "deployed_digest": drift.get("carrier_digest"),
                "observed_digest": drift.get("observed"),
                "skill_manifest_digest": drift.get("expected"),
                "advice": f"run /kunglao-agent:upgrade {ws} first "
                          f"(framework copies drifted)",
            }
            print(json.dumps(envelope, ensure_ascii=False))
            return RC_STALE_WORKSPACE
    envelope = {
        "status": "current",
        "rc": 0,
        "workspace_stamp": ws_v,
        "skill_version": skill_v,
        "advice": None,
    }
    print(json.dumps(envelope, ensure_ascii=False))
    return 0


def cmd_resume(args) -> int:
    """#466: crash/reboot recovery brief — pure delegation to
    kunglao_resume.main (READ-ONLY: decide() direct, never cc.main()).

    #748: stale-workspace gate runs first; if the workspace template stamp
    trails the skill version, refuse with RC=5 and direct the operator to
    `/kunglao-agent:upgrade <workspace>` (user must explicitly act —
    no auto-fix per #748 user ruling 2026-08-26).

    The required intake answers gate resume the same way they gate
    analysis entry: no anchorless reasoning after a crash — repair the
    anchors (in place, or full re-init on an unreadable contract) and
    re-run.
    """
    ws = Path(args.workspace).resolve()
    rc = _gate_stale_workspace(ws)
    if rc != 0:
        return rc
    rc = _gate_oracle_anchors(ws)
    if rc != 0:
        return rc
    import kunglao_resume as kresume
    argv = [str(ws)]
    if args.json:
        argv.append("--json")
    return kresume.main(argv)


def _gate_stale_workspace(ws: Path) -> int:
    """Shared #748 gate — emits the check-stale envelope to stderr and
    returns RC_STALE_WORKSPACE on a stale workspace, 0 otherwise. Used by
    cmd_resume; cmd_check_stale emits its own envelope and does not call
    this (it is the canonical consumer)."""
    import sys
    skill_v = template_version.read_skill_version()
    ws_v = template_version.read_workspace_version(ws)
    if ws_v is None:
        print(
            f"kunglao: workspace {ws} has no version stamp — "
            f"run /kunglao-agent:init {ws} first.",
            file=sys.stderr,
        )
        return RC_STALE_WORKSPACE
    try:
        # parse-validation only — the call raises on an unparseable stamp
        template_version._semver_tuple(ws_v)
        template_version._semver_tuple(skill_v)
    except Exception:
        print(
            f"kunglao: workspace stamp {ws_v!r} is not parseable — "
            f"run /kunglao-agent:init {ws} first.",
            file=sys.stderr,
        )
        return RC_STALE_WORKSPACE
    if ws_v != skill_v:
        print(
            f"kunglao: workspace stamp {ws_v} != skill version {skill_v} "
            f"(exact match required, older AND newer refuse — the "
            f"transactional upgrade is the only path forward): "
            f"run /kunglao-agent:upgrade {ws} first.",
            file=sys.stderr,
        )
        return RC_STALE_WORKSPACE
    return 0


def _gate_heartbeat_rearm(ws: Path) -> int:
    """The analysis-entry liveness gate (the event-loop acceptance face;
    same rc contract as the retired tick-continuity standard):

      armed = a LIVE listener process is registered in the workspace's
      event-loop registry (Node semantics — the loop dies with its
      process; no timers, no OS cron, no tick continuity).

    Returns 0 when the entry is clear; RC_HEARTBEAT_VERIFY_FAIL (6) with
    an explicit stderr hint otherwise. NEVER a silent pass: a corrupt or
    missing registry reads as unarmed (armed() fail-closed)."""
    import event_loop
    if not event_loop.armed(ws):
        print(
            "event loop UNARMED — monitoring is not verifiably alive. "
            "Register a listener: uv run --project <skill> <skill>/scripts/"
            f"event_loop.py {ws} register --session <orchestrator-session>; "
            "run /kunglao-agent:resume for re-arm guidance",
            file=sys.stderr)
        return RC_HEARTBEAT_VERIFY_FAIL
    print("OK: analysis entry clear - event loop armed (a live listener "
          f"process is registered; registry {ws / 'runs' / '.event-loop.json'})")
    return 0


def _gate_oracle_anchors(ws: Path) -> int:
    """Analysis entry AND resume refuse while the required intake answers
    are missing. Two states, two remedies:

    - answers missing on a parseable contract -> repair IN PLACE (the
      intake re-entry fills ONLY the missing fields; analysis state is
      preserved);
    - contract unreadable -> not repairable in place: full re-init (the
      register is backed up first).
    The loop never reasons without its anchors, and never guesses one.
    """
    import oracle_anchors
    ok, gaps, state = oracle_anchors.inspect(ws)
    if ok:
        return 0
    print(f"kunglao: entry refused - "
          f"{oracle_anchors.refusal_hint(gaps, state)}", file=sys.stderr)
    return RC_ORACLE_ANCHORS_MISSING


def cmd_analysis(args) -> int:
    """#754 T3: the /kunglao-agent:analysis ENTRY gate chain — run once
    before entering the convergence loop (SKILL.md contract):

      1. _gate_stale_workspace (#748, same mount-point pattern as resume);
      2. _gate_oracle_anchors (the required intake answers);
      3. _gate_heartbeat_rearm: event-loop liveness verify (a LIVE
         listener process registered); rc=6 maps to the re-arm hint.

    Pure gate/checker surface: entering the loop remains the orchestrator's
    job (this command decides READINESS mechanically, then exits).
    """
    ws = Path(args.workspace).resolve()
    rc = _gate_stale_workspace(ws)
    if rc != 0:
        return rc
    rc = _gate_oracle_anchors(ws)
    if rc != 0:
        return rc
    return _gate_heartbeat_rearm(ws)


def cmd_upgrade(args) -> int:
    """#726: workspace framework-scaffold migration — pure delegation to
    kunglao_upgrade.main. Hyphenated filename blocks a plain import; the
    module is loaded via importlib (same pattern the test suite uses for
    kunglao-init). #863 Family B: by-path prologue collapsed into the
    canonical loader (via scripts/_hooks_path)."""
    mod_path = Path(__file__).resolve().parent / "kunglao_upgrade.py"
    mod = load_module_by_path("kunglao_upgrade", mod_path)
    argv = [str(args.workspace)]
    if args.dry_run:
        argv.append("--dry-run")
    return mod.main(argv)


def cmd_seal(args) -> int:
    """The learning-channel seal operator face: provision the HMAC key
    (idempotent, never overwrites) and print the armed status. The key
    material NEVER reaches output or logs — the status names the path
    and a short sha256 id only. Exit 0 = the channel is armed; exit 1 =
    it is not (a declared path is not the fixed key path, a short or
    broken key file, or a failed mode hardening — the note names the
    repair). The sealed-row count names the workspace it counted: an
    explicit --workspace first, else the resolvable one — a wrong-tree
    count prints its own tree instead of posing as the live number."""
    import kunglao_log
    from rlvr import learning_seal as seal
    st = seal.provision(args.key_path)
    print(f"learning seal: {'ARMED' if st['armed'] else 'UNARMED'}")
    print(f"key path: {st['path']}")
    if st.get("key_id"):
        print(f"key id: sha256:{st['key_id']} (prefix only — the key "
              f"material is never printed)")
    note = st.get("note")
    if note:
        print(f"note: {note}")
    ws = getattr(args, "workspace", None) or kunglao_log.warn_workspace()
    count = seal.sealed_row_count(ws)
    if ws is not None:
        print(f"sealed rows: {count} (workspace: {ws})")
    else:
        print(f"sealed rows: {count} (no workspace resolved)")
    return 0 if st["armed"] else 1


def cmd_seal_verdict_write(args) -> int:
    """The harness-written settlement verdict face: read the verdict doc
    JSON on stdin, mint the channel seal over it, and land it at the
    canonical verdict path. The ONLY sanctioned writer of
    runs/settlement-verdict-<step>.json — a ruling that bypasses this
    face is refused at the settlement read face on an armed channel.
    The landing walls are structural only (schema/claim/step/identity);
    the IDENTITY semantics live in the gate — the CLI itself books
    nothing (settlement writes converge on rlvr.settlement_gate.settle).
    The receipt names the path and the sealed/unsealed mint state; the
    doc never echoes back. Exit 0 = landed; exit 1 = refused (non-JSON
    stdin or a landing-wall miss — the reason prints on stderr)."""
    from rlvr import settlement_gate as wire
    try:
        doc = json.loads(sys.stdin.read() or "")
    except ValueError as exc:
        print(f"verdict-write: stdin is not JSON: {exc}", file=sys.stderr)
        return 1
    try:
        out = wire.write_sealed_verdict(args.workspace, args.step, doc)
    except ValueError as exc:
        print(f"verdict-write: refused: {exc}", file=sys.stderr)
        return 1
    print(f"verdict written: {out['path']} "
          f"({'sealed' if out['sealed'] else 'unsealed (channel unarmed)'})")
    return 0


def cmd_chains(args) -> int:
    """Operational/audit read face: the claim's TERMINAL chains
    (chain_id / family / status / credit_units). NOT a worker planning
    input — trajectory history never enters agent context (the learning
    channel is credit -> posterior -> sampling, #1236)."""
    import json as _json
    from pathlib import Path as _Path
    from rlvr import rollout_chain as _rc
    ws = _Path(args.workspace).resolve()
    rows = []
    for c in _rc.chains(ws):
        if str(c.get("status") or "") == "open":
            continue
        if args.claim and str(c.get("claim") or "") != args.claim:
            continue
        terminal = c.get("terminal") or {}
        rows.append({"chain_id": str(c.get("chain_id") or ""),
                     "claim": str(c.get("claim") or ""),
                     "family": str(c.get("family") or ""),
                     "status": str(c.get("status") or ""),
                     "credit_units": terminal.get("credit_units")})
    if args.json:
        print(_json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for r in rows:
        print(f"{r['chain_id']}  {r['claim']}  {r['family']}  "
              f"{r['status']}  credit={r['credit_units']}")
    if not rows:
        print("no terminal chains"
              + (f" for claim {args.claim}" if args.claim else ""))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="kunglao.py",
        description="kunglao-agent unified entry",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "refusal exit codes:\n"
            "  5 = stale workspace (template stamp trails or predates the skill "
            "version) — run /kunglao-agent:upgrade <ws> first\n"
            "  6 = heartbeat verify failed (analysis entry) — run "
            "/kunglao-agent:resume for re-arm guidance\n"
            "  7 = required intake answers missing (analysis entry) — fill "
            "goal_verbatim / success_criterion / verification_method in "
            "task_spec.yaml (init intake; README 'How to state the task')\n"
            "(resume/check-stale return 5; analysis entry and resume return "
            "5 or 7; analysis entry additionally returns 6)"
        ),
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_decide = sub.add_parser("decide", help="convergence decision (M1)")
    p_decide.add_argument("workspace", nargs="?", default=".")
    p_decide.add_argument("--json", action="store_true")
    p_decide.set_defaults(func=cmd_decide)

    p_verify = sub.add_parser("verify", help="M3 VERIFY (L1 mechanical + L2 redteam)")
    p_verify.add_argument("workspace", nargs="?", default=".")
    p_verify.add_argument("fact_id", nargs="?", default=None)
    p_verify.add_argument("--json", action="store_true")
    p_verify.set_defaults(func=cmd_verify)

    p_record = sub.add_parser("record", help="M4 RECORD (ledger idempotent append)")
    p_record.add_argument("workspace", nargs="?", default=".")
    p_record.add_argument("--event", default=None, help='event JSON: {"source_module":..., "event_type":..., "payload": {...}}')
    p_record.add_argument("--claim-migrate", nargs=3, metavar=("CLAIM_ID", "NEW_STATUS", "ACTOR"),
                          help="claim status migration (legality-checked)")
    p_record.add_argument("--read", nargs="?", const="", default=None, metavar="EVENT_TYPE",
                          help="read back events (event_type optional, all if omitted)")
    p_record.set_defaults(func=cmd_record)

    p_health = sub.add_parser("health", help="convergence health (M5)")
    p_health.add_argument("workspace", nargs="?", default=".")
    p_health.set_defaults(func=cmd_health)

    p_chains = sub.add_parser(
        "chains", help="operational read: the claim's terminal chain history "
                       "(audit/ops; never an agent planning input)")
    p_chains.add_argument("workspace", nargs="?", default=".")
    p_chains.add_argument("--claim", default="",
                          help="filter to one claim (default: all)")
    p_chains.add_argument("--json", action="store_true")
    p_chains.set_defaults(func=cmd_chains)

    p_resume = sub.add_parser("resume",
                              help="crash/reboot recovery brief (read-only)")
    p_resume.add_argument("workspace", nargs="?", default=".")
    p_resume.add_argument("--json", action="store_true")
    p_resume.set_defaults(func=cmd_resume)

    p_check_stale = sub.add_parser(
        "check-stale",
        help="stale-workspace gate: JSON envelope + rc 0/5 "
             "(status=current|stale|no-stamp); use this before "
             "/kunglao-agent:analysis or /kunglao-agent:resume on a "
             "workspace whose template stamp may trail the skill")
    p_check_stale.add_argument("workspace", nargs="?", default=".")
    p_check_stale.add_argument("--resolve", action="store_true",
                               help="clear a pending CLAUDE.md manual-merge "
                                    "marker (#5) instead of running the "
                                    "staleness check")
    p_check_stale.set_defaults(func=cmd_check_stale)

    p_up = sub.add_parser("upgrade",
                          help="workspace framework-scaffold migration")
    p_up.add_argument("workspace", nargs="?", default=".")
    p_up.add_argument("--dry-run", action="store_true",
                      help="print the migration plan, write nothing")
    p_up.set_defaults(func=cmd_upgrade)

    p_analysis = sub.add_parser(
        "analysis",
        help="analysis entry gate: stale gate -> event-loop liveness "
             "verify; rc0=clear, 5=stale, "
             "6=event-loop verify failed")
    p_analysis.add_argument("workspace", nargs="?", default=".")
    p_analysis.set_defaults(func=cmd_analysis)

    p_seal = sub.add_parser(
        "seal",
        help="learning-channel seal operator face: provision the key, "
             "report the armed status (key material never prints)")
    seal_sub = p_seal.add_subparsers(dest="seal_cmd", required=True)
    p_prov = seal_sub.add_parser(
        "provision",
        help="generate the learning key (idempotent: an existing valid "
             "key is never overwritten) and report the armed status")
    p_prov.add_argument(
        "--key-path", default=None,
        help="provision a declared path instead of the fixed learning-"
             "key path (the live channel reads the fixed path — a "
             "declared-path provisioning reports UNARMED honestly)")
    p_prov.add_argument(
        "--workspace", default=None,
        help="scope the sealed-row count to an explicit workspace "
             "(default: the resolvable one — its path is printed beside "
             "the count either way)")
    p_prov.set_defaults(func=cmd_seal)

    p_vw = seal_sub.add_parser(
        "verdict-write",
        help="the sanctioned settlement-verdict writer: seal the doc on "
             "stdin and land it at runs/settlement-verdict-<step>.json "
             "(the only writer the armed settlement face accepts)")
    p_vw.add_argument("workspace", nargs="?", default=".")
    p_vw.add_argument("step")
    p_vw.set_defaults(func=cmd_seal_verdict_write)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
