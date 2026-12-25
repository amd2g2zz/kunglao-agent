#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""broad_except_lint.py — broad-catch ratchet gate for scripts/, hooks/ and devkit/.

Policy (issue 1242, owner ruling 2026-12-20): broad exception catching is
itself the anti-pattern — `except Exception` swallows bugs (a typo's
TypeError is caught identically to an expected OSError), and the missing
logging compounds it. Every catch must be NARROWED to the specific
exception types the handler actually handles. The fail-open-loud posture
(retired by this ruling) does not exempt broad catching.

Detector rule (exact, mechanical, AST-only — no regex):

  Counting unit: one `except Exception` / bare `except:` HANDLER per
  enclosing symbol per file (ast.ExceptHandler whose type is
  ast.Name('Exception'), an attribute over Exception, or absent — the
  bare catch). Handlers at module level count under ``<module>``.

Deliberate boundaries (documented, not accidental):

  - `except SomeSpecificError` handlers are OUT of scope (narrowing is
    the fix, not the debt).
  - Scan roots are scripts/ + hooks/ + devkit/ — the surveyed surface.
    tests/ is not scanned (tests may pin failure shapes freely).
  - The ledgered debt narrows in waves (issue 1242's wave plan); the
    gate freezes today's surface so no NEW broad catch lands.

Baseline ratchet (scripts/broad_except_baseline.yaml — house pattern of
scripts/silent_except_baseline.yaml): the ledger only shrinks. A count
above the ledger fails; an entry whose count reaches zero must be
deleted; a partially reduced entry must be tightened in the same change;
an entry whose file is gone is stale and fails; new debt without an
entry fails.

Allowlist: the last-resort guard-the-guard cages whose CONTRACT is to
catch anything a gate face can raise and refuse/demote LOUDLY (the
2026-09-28 FAIL_CLOSED ruling) or CLI crash reporters — each entry
carries the enclosing symbol and the rationale. An allowlisted symbol
leaves the ledger entirely; narrowing one is still welcome (delete the
entry when the handler narrows).

Usage:
  python scripts/broad_except_lint.py
  python scripts/broad_except_lint.py --emit-baseline
  python scripts/broad_except_lint.py --json
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_REL = Path("scripts") / "broad_except_baseline.yaml"

#: the scan roots (#1242's surveyed surface; tests/ pins shapes freely)
SCAN_ROOTS = ("scripts", "hooks", "devkit")

#: last-resort cages, per enclosing symbol, with the contract rationale.
#: Narrowing one is still the goal — delete the entry when it happens.
ALLOWLIST: dict[str, dict[str, str]] = {
    "scripts/kunglao.py": {
        "cmd_check_stale":
            "CLI crash reporter: the operator-facing stale check reports "
            "and exits loudly instead of trace-backing the whole menu",
        "_gate_stale_workspace":
            "same CLI crash-reporter posture, shared helper face",
    },
    "hooks/round_closure.py": {
        "_distill_trigger_face":
            "the SubagentStop hook must not die because the distill "
            "trigger face crashed — refuse loud, keep the closure",
        "_terminal_bus_faces":
            "terminal-bus emit cages: closure telemetry must never kill "
            "the agent turn",
        "_kernel_faces":
            "settle-credit/digest kernel cages: a kernel crash degrades "
            "the closure loud instead of blocking the turn",
        "main":
            "hook entry-point crash reporter",
    },
    "hooks/write_guard.py": {
        "_ws_has_live_workers":
            "FAIL_CLOSED (owner ruling 2026-09-28): liveness cannot be "
            "determined → refuse, never wave through",
        "main":
            "hook entry-point crash reporter",
    },
    "hooks/completion_gate.py": {
        "process_event":
            "FAIL_CLOSED gate faces (secondstop anchor / sanction verify "
            "/ judge): a gate crash must refuse loud, never break the "
            "turn-end wire",
        "main":
            "hook entry-point crash reporter",
    },
    "scripts/kunglao_record.py": {
        "claim_migrator":
            "the blind/contradiction/inference GATE verifiers may raise "
            "anything on malformed facts; a verifier crash degrades to "
            "STAMP loud via gate_msg (guardrails SS1b), never aborts the "
            "migration — the guard-the-guard posture",
    },
    "scripts/statusline_snapshot.py": {
        "run":
            "the statusline CLI's per-probe cage: a probe crash must never "
            "kill the live status line (fail-open loud, one warn)",
    },
    "scripts/e2e/checkpoints.py": {
        "run_pipeline":
            "#472 step cage: ANY raising step is converted to a FAIL "
            "CheckpointResult with evidence + one audit row, so the "
            "report (the harness's product) is never lost",
        "_harvest_scripts":
            "the script-harvest engine runs over arbitrary workspace "
            "artifacts; its crash must never break finalize (fail-open "
            "loud)",
    },
    "scripts/kunglao_upgrade.py": {
        "upgrade":
            "the migration transaction boundary: ANY step exception must "
            "roll the workspace back to the pre-migration snapshot and "
            "return RC_INCOMPLETE — narrowing would let an unexpected "
            "step crash skip the rollback",
    },
    "scripts/convergence_check.py": {
        "contradiction_reason":
            "#103 fail-closed: a contradiction-scan crash surfaces as an "
            "explicit blocking reason (cannot verify -> cannot converge) — "
            "any exception type must block the CONVERGED verdict",
        "decide":
            "#103 fail-closed: the carrier-consistency checker error is "
            "itself a drift violation (a CONVERGED verdict may not stand "
            "on a checker that crashed); other decision paths unaffected",
        "main":
            "#99 crash containment: an unguarded decide() crash would "
            "exit rc=1 = the EXIT_DISPATCH byte; any crash must land in "
            "the distinct EXIT_CRASHED byte space",
    },
    "hooks/worker_budget_core.py": {
        "_stalled_remedy_exemption":
            "FAIL_CLOSED by design: the stalled-remedy exemption may only "
            "OPEN for the detector's own prescribed remedy — a lib outage, "
            "an unreadable detector state or a predicate error must keep "
            "the legacy block; any infrastructure exception must fail "
            "closed",
    },
    "scripts/claims_store.py": {
        "apply":
            "fail-closed by design: the verifier-integrity reference must "
            "RESOLVE to a PASSED independent-verification record — a "
            "resolver fault refuses the mint (any exception type must not "
            "let a claim transition on unknown evidence)",
    },
    "scripts/rollup.py": {
        "sweep_terminal_claims":
            "top-level sweep crash-isolation boundary: a pending-register "
            "read crash or a per-claim rollup crash must return the "
            "structured {ok: false, errors} receipt to the tick, never "
            "raise out of the sweep (one bad claim cannot stop the rest)",
    },
    "scripts/plan_drift_detector.py": {
        "plan_repair_tick":
            "fail-open wrapper: an unexpected tick error is reported on "
            "stderr and the tick never alters check()'s verdict",
        "stale_warn_gate":
            "fail-open wrapper: a gate crash never breaks check() — it "
            "degrades to the escalate action",
    },
    "scripts/completion_gate.py": {
        "judge":
            "FAIL_CLOSED on the fact-contradiction scan path: the scan "
            "runs over raw workspace facts and may raise anything — any "
            "crash must refuse completion (cannot verify -> cannot close)",
    },
    "scripts/oracle_runner.py": {
        "check_case":
            "client compute(params) crash-isolation boundary: compute is "
            "case-supplied untrusted code — any exception must land as a "
            "recorded unknown/pending verdict row, never abort the run",
    },
    "scripts/eval_loop_runner.py": {
        "tick_arm_gate":
            "FAIL_CLOSED tick-arming verdict: import/registry or "
            "event_loop.armed crash must REFUSE (unarmed) — an unprovable "
            "live listener is an unarmed loop, never fail open",
        "_emit":
            "run-lifecycle telemetry cage (rc7 s0c, RunLifecycleEvents): a "
            "broken event emit is one loud WARN, never a verdict-row fault "
            "— the loop's stop flags ride the events, the eval row does not",
        "_record_experience":
            "intentional telemetry blanket (fail-open, warns via "
            "_warn_fail_open): any recording failure must never break the "
            "harvest or change the verdict",
    },
    "devkit/quality_gates.py": {
        "main":
            "per-gate crash isolation in the FAIL_CLOSED gate runner: any "
            "gate crash marks that gate FAIL and the remaining gates still "
            "report — a harness crash must never pass silently",
    },
    "hooks/cost_input_capture.py": {
        "main":
            "hook entry-point crash reporter: FAIL_OPEN — any processing "
            "crash exits 0 with empty stdout, never blocks the PostToolUse "
            "stream",
    },
    "hooks/state_anchor.py": {
        "process_event":
            "defense-in-depth FAIL_OPEN at the hook event gate: "
            "build_anchor already swallows its own crashes (empty anchor = "
            "no injection) — an escape must still degrade to no anchor, "
            "never abort the hook",
        "main":
            "hook entry-point crash reporter: FAIL_OPEN — any body crash "
            "exits 0 with empty stdout, never aborts the worker completion",
    },
    "hooks/session_start.py": {
        "main_with_payload":
            "hook SessionStart entry body FAIL_OPEN cage: any bootstrap "
            "crash prints the error loudly to stderr and returns 0 — a "
            "session must never be blocked by its own bootstrap",
    },
    "scripts/planner_handler.py": {
        "_warn":
            "the module's last-resort loud-warn floor: if the canonical "
            "kunglao_log.warn face itself is unavailable or crashes, the "
            "stderr print is the only remaining channel — the fallback "
            "must never raise",
    },
    "scripts/acceptance_check.py": {
        "run_categories":
            "matrix crash-isolation boundary: any category crash is "
            "converted into a recorded exit_code=2 summary row so "
            "matrix-summary.json and the verdict still land — one broken "
            "category must never crash the acceptance matrix",
    },
    "hooks/heartbeat_touch.py": {
        "main":
            "hook entry-point crash cage: the statusline refresh is a "
            "display face — any crash warns and exits 0, never blocks the "
            "tool stream",
    },
    "scripts/kunglao_log.py": {
        "_warn_to_ledger":
            "the telemetry layer's own last-resort cage: warn must never "
            "raise — a ledger-row failure degrades to the stderr line",
        "_level_to_ledger":
            "same telemetry-layer cage for the level-face wrapper: the "
            "ledger write must never break the caller's logging",
        "_maybe_prune":
            "retention sweep crash isolation on the emit write path: a "
            "prune failure warns and continues — emit never raises",
        "_repo_sha":
            "the emit() version-probe git call: emit's documented "
            "contract is NEVER raises on write failure — any fault "
            "(hostile or mocked subprocess seam included) degrades to "
            "sha=None",
    },
    "scripts/kunglao_resume.py": {
        "main":
            "CLI crash-reporter boundary (Review F4): a resume tool "
            "failure is not a workspace verdict — internal failures exit "
            "with the RC_ERROR marker message, never a traceback",
    },
    "scripts/kunglao_verify.py": {
        "verify":
            "FAIL_CLOSED gate on the external capstone disasm checker: a "
            "checker crash lands as a recorded UNVERIFIED-WITH-GAP row "
            "with error_class — it must never pass or crash the verdict",
    },
    "scripts/think_seat.py": {
        "main":
            "CLI crash reporter: any seat crash must exit 0 with the "
            "JSON {\"reason\": \"seat-crashed\"} marker — the caller "
            "treats unparseable stdout as seat unavailable",
    },
    "hooks/skill_cue_gate.py": {
        "evaluate":
            "FAIL_CLOSED adjudication: every fault DENIES (rc=2) — the "
            "verdict matrix pins that an adjudication crash refuses the "
            "cue; narrowing would turn designed denies into harness "
            "rc=1 (non-blocking = effective allow)",
    },
    "hooks/workguard_gate.py": {
        "main":
            "hook entry-point FAIL_OPEN cage: any processing error exits "
            "0 — never deadlock the session",
    },
    "scripts/decision_view.py": {
        "build_view":
            "guard-the-guard view cage (docstring: build_view NEVER "
            "raises): rank-source faults and per-face faults degrade the "
            "view field-by-field instead of crashing the caller",
    },
    "scripts/deployed_refresh.py": {
        "item":
            "WARN-only posture on the migration chain (kunglao_upgrade "
            "calls _item_deployed_refresh): the contract is never raises "
            "into the migration — a fault warns and reports the gap",
    },
    "scripts/oracle_cadence.py": {
        "assert_run_start":
            "never raises, never blocks dispatch: a probe fault must not "
            "fail the claim's begin_dispatch path",
        "run_cadence":
            "the load_client probe executes arbitrary workspace client "
            "code — any fault (test-pinned RuntimeError and "
            "OracleCaseError import failures included) degrades to a "
            "recorded cadence skip",
    },
    "devkit/live_bench.py": {
        "evaluate_oracle":
            "bench-loop armor: an unloadable fixture checker or a "
            "checker crash degrades that challenge to a recorded FAIL "
            "with the cause — one bad fixture must never abort the bench",
    },
    "scripts/convergence_health.py": {
        "main":
            "crash containment: an assess crash lands in the distinct "
            "exit-4 CRASHED byte space (the crash IS the signal), never "
            "as a fake STALLED verdict",
    },
    "scripts/init_channel_default.py": {
        "emit_channel_decision":
            "logging never breaks init (docstring + test injecting "
            "RuntimeError): the channel decision must land even when the "
            "telemetry emit faults",
    },
    "scripts/kunglao-decide.py": {
        "decide":
            "last-decision-entry containment cage: the DecideOutput "
            "record + exit-code space (BLOCKED/exit-4, test-pinned) must "
            "land for any Decide-path crash — a decide fault may never "
            "look like a converged verdict",
    },
    "scripts/rho_checkpoint.py": {
        "attach_signals":
            "logging-never-breaks-decide: the checkpoint attach's emit "
            "cage rides kunglao_log's documented never-raise contract",
    },
    "scripts/rlvr/dispatch_reject.py": {
        "_derive_exhausted_word":
            "docstring-pinned never-raises-at-import: the exhausted-word "
            "derivation degrades instead of breaking the reject face",
        "feedback_face":
            "guard-the-guard: a broken ledger must never sink the "
            "decision machine — feedback_face internally cages every "
            "fault to the static empty face",
    },
    "scripts/rlvr/judge_bonus.py": {
        "_warn":
            "guard-the-guard warn floor: the warning face must never "
            "turn into a crash (planner_handler._warn precedent)",
        "grade_bonus":
            "FAIL_CLOSED on injected executor callables: any executor "
            "fault must refuse the bonus, never crash the caller",
    },
    "scripts/rlvr/orphan_resolver.py": {
        "resolve":
            "never-raises-to-caller (docstring + test pins): per-bucket "
            "cages and the outer guard keep a resolver fault from "
            "breaking resolution",
    },
    "scripts/signals_stream.py": {
        "append":
            "test-pinned NEVER-raises contract: the signal stream must "
            "not raise on unserializable fields",
        "append_once":
            "same never-raise contract as append (docstring-pinned): "
            "the dedup scan must not crash reward paths",
        "penalty_counts":
            "never-raise crash isolation on the reward path "
            "(docstring-pinned): counts degrade instead of crashing "
            "settlement",
    },
    "scripts/toolchain.py": {
        "quick_presence":
            "guard-the-guard probe cage (test-pinned never-raises): a "
            "probe fault answers not-installed, never crashes toolchain",
        "preconditions_questions":
            "same never-raises contract wrapping quick_presence "
            "(test-pinned)",
    },
    "devkit/doc_sync.py": {
        "_load_ext_scan":
            "by-path load executes arbitrary ext-scan.py module code — "
            "docstring-pinned degrade to silence on any load fault",
    },
    "devkit/gc/harvest.py": {
        "_run_leg":
            "umbrella crash isolation across seven independently "
            "evolving leg modules: a leg crash becomes a recorded "
            "{leg, error} row (checkpoints.run_pipeline precedent)",
    },
    "hooks/evidence_pin_guard.py": {
        "<module>":
            "fail-open warn-lifeline shim at hook import: a missing "
            "kunglao_log degrades to the stderr fallback",
    },
    "hooks/orchestrator_tool_guard.py": {
        "<module>":
            "fail-open warn-lifeline shim at hook import: a missing "
            "kunglao_log degrades to the stderr fallback",
    },
    "hooks/user_signal_capture.py": {
        "process_event":
            "docstring-pinned fail-open double cage: any fault exits rc 0 "
            "with zero output (token-zero pin preserved)",
        "main":
            "hook entry-point of the same fail-open double cage: rc 0, "
            "zero output, never blocks the turn",
    },
    "devkit/wiring_gate.py": {
        "<module>":
            "partial-deploy warn-lifeline shim at devkit import: a "
            "corrupted module import can raise non-ImportError "
            "(SyntaxError) — degrades to the stderr fallback",
    },
    "devkit/install_git_hooks.py": {
        "<module>":
            "partial-deploy warn-lifeline shim at devkit import "
            "(same posture as wiring_gate)",
    },
    "devkit/structure_audit.py": {
        "<module>":
            "partial-deploy warn-lifeline shim at devkit import "
            "(same posture as wiring_gate)",
    },
    "devkit/production_replay_gate.py": {
        "run":
            "pluggable-assertion crash isolation (test-registered "
            "assertions; source pin: replay must never be a crash of the "
            "gate; a sibling test bans warn() on this surface)",
    },
    "scripts/e2e/llm_faces.py": {
        "_wave_act":
            "#472 act cage: any face crash is recorded so the wave is "
            "never lost (checkpoints.run_pipeline family; OSError/"
            "RuntimeError test injections)",
        "run_dispatch_parallel":
            "same wave-preservation cage for the parallel dispatch face",
    },
    "scripts/fix_guard.py": {
        "flag_dormant_guards":
            "emit cage: the WARN must never block the settlement it "
            "passes through",
    },
    "scripts/gate_telemetry.py": {
        "wrapper":
            "telemetry must never gate the gate itself — the finally "
            "leak would mask the gate's own verdict",
    },
    "scripts/guardian_kpi.py": {
        "faces":
            "belt-and-braces around a never-raises face: a crash becomes "
            "the explicit unavailable marker",
    },
    "scripts/hypothesis_bridge.py": {
        "_emit":
            "logging must never break the bridge",
        "_emit_arc_event":
            "same bridge-emit cage for the arc-event face",
    },
    "scripts/intake_battery.py": {
        "_run_apkid":
            "belt-and-braces around apkid_scanner.run's documented "
            "never-raises entry",
        "run_battery":
            "test-pinned (injected RuntimeError): an internal defect "
            "must never raise out of the battery",
    },
    "scripts/kunglao_wait.py": {
        "run_wait":
            "test-pinned never-raises: a crash degrades to the terminal "
            "line + exit 3, never an unhandled traceback",
    },
    "scripts/lessons_telemetry.py": {
        "_safe_emit":
            "test-pinned RuntimeError swallow: emit failure must not "
            "corrupt the counters",
    },
    "scripts/oracle_client_producer.py": {
        "_validate_source":
            "load_client executes arbitrary staged client source — any "
            "exception means 'unloadable' (oracle_cadence.run_cadence "
            "precedent)",
    },
    "scripts/rank_face.py": {
        "write_fail_marker":
            "docstring-pinned never raises into the ranker's fail-open "
            "path",
    },
    "scripts/rlvr/learning_seal.py": {
        "_live_version":
            "docstring-pinned Raises-nothing: seal telemetry degrades to "
            "the loud 'unresolved' value",
        "sealed_row_count":
            "best-effort telemetry, never a crash on the seal path — "
            "any family fault degrades to the honest 0 + warn",
    },
    "scripts/rlvr/playbook_distill.py": {
        "_warn":
            "the warn must never become the crash — last-resort stderr "
            "floor",
        "distill":
            "executor seam runs injected third-party callables: an "
            "executor fault is a loud structured failure, the playbook "
            "bytes stay untouched",
    },
    "scripts/status_narration.py": {
        "build_view":
            "docstring-pinned build_view never raises (decision_view."
            "build_view precedent)",
    },
    "scripts/target_ladder.py": {
        "_emit":
            "docstring-pinned never raises, never changes a verdict — "
            "pure kunglao_log emit cage",
    },
    "scripts/toolchain_install.py": {
        "_emit_install_event":
            "defense-in-depth around a contractually non-raising emit",
    },
    "scripts/verifier_integrity.py": {
        "calibration_check":
            "external fail-open telemetry boundary, docstring 'never a "
            "raise'",
    },
    "scripts/verify_backlog_face.py": {
        "face":
            "docstring-pinned: any read/compute failure degrades — "
            "telemetry never blocks the loop (tick-face family)",
    },
}


def _is_broad_handler(handler: ast.ExceptHandler) -> bool:
    """A broad handler: bare `except:`, `except Exception`, or an
    exception tuple containing a bare Exception member."""
    t = handler.type
    if t is None:
        return True
    for node in ast.walk(t):
        if isinstance(node, ast.Name) and node.id == "Exception":
            return True
    return False


class _SymbolHandlerCounter(ast.NodeVisitor):
    """Counts broad handlers per ENCLOSING symbol (functions/methods;
    module level under ``<module>``)."""

    def __init__(self) -> None:
        self.stack: list[str] = []
        self.counts: dict[str, int] = {}

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if _is_broad_handler(node):
            symbol = self.stack[-1] if self.stack else "<module>"
            self.counts[symbol] = self.counts.get(symbol, 0) + 1
        self.generic_visit(node)


def _handler_counts_per_file(path: Path) -> dict[str, int]:
    source = path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(source)
    counter = _SymbolHandlerCounter()
    counter.visit(tree)
    return counter.counts


def scan_counts(root: Path = ROOT) -> tuple[dict[str, int], dict[str, int]]:
    """(current ledgered counts per file, allowlisted counts per file)."""
    current: dict[str, int] = {}
    allowed: dict[str, int] = {}
    for scan in SCAN_ROOTS:
        base = root / scan
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            rel = p.relative_to(root).as_posix()
            try:
                counts = _handler_counts_per_file(p)
            except SyntaxError:
                continue
            if not counts:
                continue
            allow = ALLOWLIST.get(rel, {})
            for symbol, n in counts.items():
                if symbol in allow:
                    allowed[rel] = allowed.get(rel, 0) + n
                else:
                    current[rel] = current.get(rel, 0) + n
    return current, allowed


def _load_baseline() -> dict[str, int]:
    bp = ROOT / BASELINE_REL
    if not bp.is_file():
        return {}
    import yaml
    doc = yaml.safe_load(bp.read_text(encoding="utf-8")) or {}
    if doc.get("schema") != "broad-except-baseline/1":
        raise ValueError(f"{bp}: schema must be broad-except-baseline/1")
    return {k: int(v) for k, v in (doc.get("files") or {}).items()}


def emit_baseline(root: Path, current: dict[str, int]) -> None:
    import yaml
    bp = root / BASELINE_REL
    bp.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema": "broad-except-baseline/1",
            "policy": "the broad-catch ratchet ledger (#1242): per-file "
                      "counts of except-Exception handlers; the ledger "
                      "only shrinks - no growth, zero-count entries "
                      "deleted, partial reductions tightened in the "
                      "same change; allowlisted symbols (the lint's "
                      "ALLOWLIST, rationale-carried) leave the ledger",
            "files": dict(sorted(current.items()))}
    bp.write_text(yaml.safe_dump(body, sort_keys=False,
                                 allow_unicode=True), encoding="utf-8")


def check(current: dict[str, int], baseline: dict[str, int]) -> int:
    violations = 0
    out = []
    all_files = set(current) | set(baseline)
    for rel in sorted(all_files):
        cur = current.get(rel, 0)
        base = baseline.get(rel, 0)
        if cur > base:
            violations += 1
            out.append(f"  [fail] {rel}: {cur} broad handlers > ledger {base}"
                       " — narrow them (issue 1242)")
        elif cur < base:
            out.append(f"  [ok] {rel}: {base} -> {cur} — tighten the ledger"
                       " in the same change")
    for line in out:
        print(line, file=sys.stderr)
    if violations:
        print(f"broad-except: {violations} violation(s)", file=sys.stderr)
        return 1
    print("broad-except: clean", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="broad-catch ratchet gate over scripts/, hooks/ and devkit/")
    ap.add_argument("--emit-baseline", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", type=Path, default=None,
                    help="repo root override (defaults to this file's "
                         "parents[1])")
    args = ap.parse_args()
    root = args.root or ROOT
    current, allowed = scan_counts(root)
    if args.json:
        print(json.dumps({"current": current, "allowed": allowed}))
        return 0
    if args.emit_baseline:
        emit_baseline(root, current)
        print(f"broad-except: emitted {root / BASELINE_REL} "
              f"({sum(current.values())} broad handlers)")
        return 0
    baseline = _load_baseline()
    return check(current, baseline)


if __name__ == "__main__":
    sys.exit(main())
