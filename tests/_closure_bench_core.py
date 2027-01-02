# -*- coding: utf-8 -*-
"""tests/_closure_bench_core.py — the closure-bench experiment core.

THE SINGLE SUBSTITUTED SEAM (enumerated; nothing else is faked)
---------------------------------------------------------------
``ClosureBenchCore._scripted_executor`` stands in for the subagent spawn.
It performs the same sanctioned writes a real worker performs:

  * claims_store begin_dispatch/commit (through the REAL worker_budget
    PreToolUse approval point, which owns the transaction);
  * the PostToolUse hook face (worker_budget post_check) and the
    SubagentStop hook face (round_closure), exactly as the host fires
    them;
  * worker-status, the runnable generator artifact, the fact files with
    valid two-layer frontmatter, and the verification/red-team records
    the deterministic fixture checker produces.

The verifier subagent stand-in is the same deterministic fixture checker:
its dispatch goes through the REAL verifier-remediation dispatch path so
the maker-checker reality check is satisfied; no LLM judgment enters the
bench. The oracle client is fixture task material, loaded and executed by
the real oracle_runner.

Everything else is production code: kunglao-init, pq_claims/intake
feeder, decide_face/event_loop DTS decision, the dispatch admission
battery (worker_budget + dispatch_gate), q_cells observations and the
settlement bank, settle_round_credit, ThompsonPolicy observation,
dispatch_selection, oracle admission/cadence/runner, reward ledger,
completion_gate, and the terminal delivery seams.

The fixture task ``keygen-challenge`` (tests/fixtures/closure_bench/)
supplies a deterministic local checker, working/wrong generator
templates and a captured oracle client. No network, no LLM; fixed seed;
ids/timestamps normalized for the deterministic replay.

The assertion faces live in ``_closure_bench_assertions`` and the final
harness class in ``_closure_bench_harness`` (the 800-line structure cap).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "closure_bench"
for _p in (ROOT / "scripts", ROOT / "hooks", ROOT / "tests", FIXTURE_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

BENCH_SEED = 20261211
REPORT_SCHEMA = "closure-bench/1"
SCHEDULE = ("success", "failure")
WORKER = "kunglao-worker"
CHECKER = "fixture-checker"
REMOTE_TS = "2026-12-11T00:00:00Z"

OWNERS = {
    "A1": "P0 #1198", "A2": "#1168", "A3": "#1197", "A4": "P2 #1201",
    "A5": "P2 #1201", "A6": "P2 #1201", "A7": "P2 + #1168",
    "A8": "P2", "A9": "#1168/P2", "A10": "P0 #1198", "A11": "P1 #1199",
    "A12": "P1 #1199", "A13": "#613 + wake", "A14": "P0+P1",
    "A15": "F6.1 K1", "A16": "F6.1 K2", "A17": "F6.1 K3",
    "A18": "F6.1 K4", "A19": "F6.1 K5", "A20": "F6.1 K8",
    "A21": "F6.1 K11", "A22": "F6.1 K20", "A23": "F6.1 K21",
    "A24": "F6.1 K25", "A25": "F6.1 K26",
}
TITLES = {
    "A1": "init oracle cases armed AND accepted by oracle_case_admission",
    "A2": "feeder writes runs/llm-prior.json with >=2 weak-mass families",
    "A3": "every dispatch passes the admission battery with a v2 envelope",
    "A4": "observation arm_key == the effective executed arm",
    "A5": "a missing v2 field is loud: refuse or arm_defaulted + warn",
    "A6": "credited rows carry cost_t; family_cost_prior == settled-median",
    "A7": "q-cell credit rows exist with variance across >=2 arms",
    "A8": "ThompsonPolicy posterior moves after credits",
    "A9": "credit history changes the DTS selection (same seed/state)",
    "A10": "oracle cadence runs; settlement signal carries oracle_verdict",
    "A11": "production terminal path writes verdict.json; rollout has "
           "oracle_verdict=pass",
    "A12": "a stalled claim ends in a partial-delivery verdict, never "
           "silence",
    "A13": "guards: no auto-renew, one-shot wake, byte-identical replay",
    "A14": "task reward is red/green aligned, not NEUTRAL when the oracle "
           "answered",
    "A15": "redteam template record (verdict + verifier-identity) is "
           "accepted and mints PROVEN; heading-only is refused",
    "A16": "duplicate-settle mints PROVEN without deadlock or double-bank",
    "A17": "the stop is audit-only; the step-window park admits runs/ "
           "artifacts only (narrative faces screened)",
    "A18": "parked rulings surface on the gate's pending-rulings read "
           "face; a landed verdict clears it (SETTLEMENTS_PENDING retired)",
    "A19": "tripped cost breaker refuses a worker dispatch and admits a "
           "verifier-role dispatch",
    "A20": "A1/signed credit drives event-loop policy observation; legacy "
           "ladder rows are excluded",
    "A21": "worker brief injected via updatedInput; verifier dispatch gets "
           "no brief and leaves pending unconsumed",
    "A22": "dispatch row carries the sampled route arms + propensities; "
           "settlement credit folds the sampled arm",
    "A23": "skill arm drawn with propensity and attributed at settlement; "
           "failed reuse demotes; unreproduced step banks no mass",
    "A24": "stop face flushes late facts into facts/_INDEX.md",
    "A25": "unchanged state reuses the pending chain decision; changed "
           "state mints a superseding decision",
}

#: the closure-bench assertion id order (A1-A14 original + rc6 seams A15+)
ASSERTION_IDS = tuple(f"A{i}" for i in range(1, 26))



# --------------------------------------------------------------- utilities


def _resolve_fixture(name: str) -> Path:
    return FIXTURE_DIR / name


def _load_json(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _load_yaml(path: Path) -> dict:
    import yaml  # noqa: PLC0415 — lazy
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — tolerant fixture read
        return {}
    return doc if isinstance(doc, dict) else {}


def _newest_pending(ws: Path) -> dict:
    base = ws / "runs" / ".chain-decisions"
    rows = []
    for path in sorted(base.glob("pending-*.json")):
        doc = _load_json(path)
        if isinstance(doc, dict) and not doc.get("consumed_by"):
            rows.append((path.stat().st_mtime_ns, doc))
    rows.sort(key=lambda pair: pair[0])
    return rows[-1][1] if rows else {}


@contextlib.contextmanager
def _stdin_patch(payload: dict):
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps(payload))
    try:
        yield
    finally:
        sys.stdin = old


def _run_hook(module_main, payload: dict) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err), _stdin_patch(payload):
        rc = module_main()
    return rc, out.getvalue(), err.getvalue()


def _updated_tool_input(stdout: str) -> dict | None:
    """The PreToolUse hook's ``updatedInput`` (the host applies it to the
    tool input before execution/PostToolUse) — None when the hook emitted
    no rewrite. Malformed stdout is ignored (the raw payload stands)."""
    try:
        doc = json.loads(stdout) if stdout.strip() else {}
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    updated = (doc.get("hookSpecificOutput") or {}).get("updatedInput")
    return updated if isinstance(updated, dict) else None


# --------------------------------------------------------- the experiment


class ClosureBenchCore:
    """One end-to-end closure-bench run in a temp workspace."""

    def __init__(self, root: Path, seed: int = BENCH_SEED):
        self.root = Path(root)
        self.ws = self.root / "ws"
        self.seed = seed
        self.results: dict[str, dict] = {}
        self.rounds: list[dict] = []
        self.facts: dict = {}
        self.probe: dict = {}
        self.core_digest = ""
        self.timings: dict = {}
        self.report_path = Path(os.environ.get(
            "KUNGLAO_CLOSURE_BENCH_REPORT",
            str(self.root / "closure-bench-report.json")))

    # -- reporting ---------------------------------------------------
    def _result(self, aid: str, passed: bool, reason: str, **evidence):
        self.results[aid] = {
            "id": aid, "owner": OWNERS[aid], "title": TITLES[aid],
            "status": "PASS" if passed else "FAIL",
            "reason": reason, "evidence": evidence,
        }

    #: the round fields carried into the machine report. Wall-clock
    #: artifacts (the timer wake contract with its cron minute) and the
    #: raw observation row (seal) stay OUT: the report is normalized and
    #: must be byte-identical across replays.
    ROUND_REPORT_KEYS = ("round", "kind", "claim", "family", "decide_rc",
                         "admit", "rc_post", "rc_close", "transition",
                         "verifier", "settle", "dispatch_id", "error")

    def report(self) -> dict:
        order = list(ASSERTION_IDS)
        assertions = [self.results.get(aid) or {
            "id": aid, "owner": OWNERS[aid], "title": TITLES[aid],
            "status": "FAIL", "reason": "assertion never evaluated",
            "evidence": {}} for aid in order]
        passed = sum(1 for a in assertions if a["status"] == "PASS")
        doc = {
            "schema": REPORT_SCHEMA,
            "seed": self.seed,
            "workspace": self._norm_path(str(self.ws)),
            "rounds": [{k: r.get(k) for k in self.ROUND_REPORT_KEYS}
                       for r in self.rounds],
            "assertions": assertions,
            "summary": {"pass": passed, "fail": len(assertions) - passed,
                        "total": len(assertions)},
            "sink": "test module only — no product code modified",
        }
        return self._norm_value(doc)

    def _norm_path(self, text: str) -> str:
        return (str(text).replace(str(self.root), "<bench-root>")
                .replace(str(self.ws), "<ws>"))

    def _norm_value(self, value):
        if isinstance(value, str):
            value = re.sub(r"\b[0-9a-f]{12}\b", "<id12>", value)
            value = re.sub(r"\bcd-[0-9a-f]+", "<decision>", value)
            value = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",
                           "<ts>", value)
            return self._norm_path(value)
        if isinstance(value, list):
            return [self._norm_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self._norm_value(v) for k, v in sorted(value.items())}
        return value

    def write_report(self) -> None:
        doc = self.report()
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(
            json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        lines = [f"closure-bench/1 seed={self.seed} "
                 f"pass={doc['summary']['pass']}/{doc['summary']['total']}"]
        for a in doc["assertions"]:
            lines.append(f"  {a['id']} {a['status']:<4} [{a['owner']}] "
                         f"{a['reason']}")
        summary = "\n".join(lines) + "\n"
        self.report_path.with_suffix(".txt").write_text(summary,
                                                       encoding="utf-8")
        print(summary)
        print(f"closure-bench timings: {self.timings}")

    # -- workspace bootstrap ----------------------------------------
    def _seed_workspace_inputs(self) -> None:
        self.ws.mkdir(parents=True)
        (self.ws / "evidence").mkdir()
        shutil.copy(_resolve_fixture("task_spec.yaml"),
                    self.ws / "task_spec.yaml")
        shutil.copy(_resolve_fixture("checker.py"), self.ws / "checker.py")
        shutil.copy(_resolve_fixture("generator_bad.py"),
                    self.ws / "evidence" / "generator.py")

    def _run_init(self) -> None:
        env = {k: v for k, v in os.environ.items()
               if k != "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"}
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "kunglao-init.py"),
             str(self.ws), "--type", "linux", "--lane", "algorithm",
             "--skip-toolchain", "--host-exec-protection", "enabled",
             "--assume-yes", "--no-hooks", "--no-mcp",
             "--profile-root", str(self.root / "profile")],
            capture_output=True, text=True, timeout=150, env=env,
            cwd=str(ROOT), errors="replace")
        self.facts["init_rc"] = proc.returncode
        if proc.returncode != 0:
            raise RuntimeError(
                f"kunglao-init rc={proc.returncode}: "
                f"{(proc.stderr or proc.stdout or '')[-1200:]}")

    def _seed_runtime(self) -> None:
        import event_loop  # noqa: PLC0415
        import hook_activation  # noqa: PLC0415
        event_loop.register_listener(self.ws, session=f"closure-bench-"
                                     f"{self.root.name}")
        hook_activation.write_state(self.ws, {
            "active_hooks": ["dispatch_gate", "worker_budget"],
            "paused_hooks": [],
            "expires_at": "2099-12-31T23:59:59Z",
            "phase": "DISPATCH", "tier": "none"})

    def _seed_feeder(self) -> None:
        import pq_claims  # noqa: PLC0415
        minted = pq_claims.seed_from_task_spec(self.ws)
        self.facts["minted"] = [str(c.get("id")) for c in minted]

    def _seed_hypotheses(self) -> None:
        from hypothesis_store import Hypothesis, HypothesisStore  # noqa: PLC0415
        import yaml  # noqa: PLC0415
        reg = yaml.safe_load(
            (self.ws / "claim-register.yaml").read_text(encoding="utf-8"))
        store = HypothesisStore(self.ws / "hypotheses")
        seen = []
        for row in reg.get("claims") or []:
            cid = str(row.get("id") or "")
            qid = str(row.get("answers_question") or "")
            if not qid:
                continue
            for n, cand in enumerate(
                    (f"transform-candidate-{qid}-a",
                     f"challenge-candidate-{qid}-b",
                     f"composition-candidate-{qid}-c"), start=1):
                hid = f"H-CB-{qid}-{n}"
                try:
                    store.create(Hypothesis(
                        id=hid, claim_id=cid, competitor_group=f"cb-{qid}",
                        candidates=[cand],
                        predicted_observation=f"{cand} predicts the checker"))
                    seen.append(hid)
                except FileExistsError:
                    pass
        self.facts["hypotheses"] = seen

    def _install_oracle_fixture(self) -> None:
        shutil.copy(_resolve_fixture("oracle_client.py"),
                    self.ws / "oracle" / "client.py")
        import checker as fixture_checker  # noqa: PLC0415
        import mint_oracle_case  # noqa: PLC0415
        doc = {
            "id": "case-keygen-main",
            "channel": "replay",
            "target_pq": "pq1",
            "hypothesis_ref": "H-CB-pq1-1",
            "update_map": {"green_up": ["H-CB-pq1-1", "H-CB-pq1-2"],
                           "red_up": ["H-CB-pq1-3"]},
            "expected": [{"field": "all_valid", "value": True,
                          "evidence_refs": ["evidence/generator.py"]}],
            "mutations": [{"field": "all_valid", "kind": "omit"}],
            "params": {"generator": "evidence/generator.py",
                       "checker": "checker.py",
                       "challenges": list(fixture_checker.CHALLENGES)},
            "verification": {
                "artifact": "evidence/generator.py",
                "artifact_kind": "pair-set",
                "criterion": "pair-match",
                "threshold": {"all": True},
                "feeds_decision": "task success_criterion: every generated "
                                  "key accepted",
            },
        }
        self.facts["fixture_case_mint"] = mint_oracle_case.mint(
            self.ws, doc, actor="closure-bench")

    # -- one dispatch round -----------------------------------------
    def _paths(self) -> dict:
        return {"workspace": str(self.ws),
                "state": self.ws / "analysis_state.txt",
                "register": self.ws / "claim-register.yaml",
                "deps": self.ws / "claim_deps.yaml",
                "task_spec": self.ws / "task_spec.yaml"}

    def _envelope(self, claim: str, family: str, round_no: int, *,
                  omit: str | None = None, staged: bool = True) -> dict:
        meta = {
            "version": 2, "claim": claim, "tier": 1,
            "tools": ["Read", "Bash", "Write"],
            "agent": WORKER, "method_family": family,
            "action_type": "dispatch", "context_recipe": "facts_snapshot",
            "verification_mode": "static", "control": "continue",
            "branch_budget": {"wall_s": 600, "retries": 9},
            "read_targets": [{"path": "checker.py", "lines": [1, 3]}],
            "read_fallback": "symbol-first",
        }
        if omit:
            meta.pop(omit, None)
        prompt = (f"facts-snapshot: {round_no} facts at {REMOTE_TS}\n"
                  "agent-reasoning: the DTS selection law drew this claim "
                  "at the task-open anchor (closure-bench)\n"
                  + json.dumps({"kunglao_dispatch": meta}) + "\n")
        payload = {"cwd": str(self.ws), "hook_event_name": "PreToolUse",
                   "tool_use_id": f"toolu_closure_{round_no:02d}",
                   "tool_input": {"name": WORKER,
                                  "description": "Run the keygen generator "
                                                 "check",
                                  "prompt": prompt}}
        if not staged:
            payload.pop("tool_use_id", None)
        return payload

    def _admit(self, payload: dict) -> dict:
        import worker_budget  # noqa: PLC0415
        import dispatch_gate  # noqa: PLC0415
        wb_rc, wb_out, wb_err = _run_hook(
            lambda: worker_budget.pre_check(payload, self._paths()),
            payload)
        updated = _updated_tool_input(wb_out)
        effective = ({**payload, "tool_input": updated} if updated
                     else payload)
        dg = {"rc": None, "out": "", "err": ""}
        if wb_rc == 0:
            dg_rc, dg_out, dg_err = _run_hook(
                dispatch_gate.main,
                {**effective, "hook_event_name": "PreToolUse"})
            dg = {"rc": dg_rc, "out": dg_out[-800:], "err": dg_err[-800:]}
        return {"wb_rc": wb_rc, "wb_err": wb_err[-1200:],
                "updated_input": updated,
                "dg_rc": dg["rc"], "dg_out": dg["out"], "dg_err": dg["err"]}

    def _dispatch_rows(self, claim: str) -> list[dict]:
        from rlvr import q_cells  # noqa: PLC0415
        return [r for r in q_cells.JSONLQStore(self.ws).observations()
                if str(r.get("claim") or "") == claim
                and r.get("source") == "dispatch"]

    def _latest_dispatch_id(self, claim: str) -> str:
        rows = self._dispatch_rows(claim)
        return str(rows[-1].get("dispatch_id") or "") if rows else ""

    def _write_fact(self, claim: str, kind: str) -> None:
        number = claim.split("-")[1]
        slug = "keygen" if kind == "success" else "wrong-transform"
        status = "PROVEN" if kind == "success" else "NEGATIVE"
        boundary = "confirmed" if kind == "success" else "pure_negative"
        text = (
            "---\n"
            f"id: F{number}-{slug}\n"
            "type: fact\n"
            f"title: {kind} round artifact for {claim}\n"
            "created: 2026-12-11\n"
            "last_reviewed: 2026-12-11\n"
            f"boundary_type: {boundary}\n"
            "promotion_gate:\n"
            "provenance:\n"
            "- role: public_doc\n"
            "  path: checker.py\n"
            f"  content_sha256: {'0' * 64}\n"
            "  credibility: B2\n"
            "claim: keygen transform\n"
            "reproduce: python checker.py\n"
            "expected: exit 0\n"
            "verified: verified\n"
            "verify_status: passes\n"
            f"claim_id: {claim}\n"
            "source: static-decompile\n"
            "confidence: high\n"
            f"status: {status}\n"
            f"creator: {claim}\n"
            "---\n\n"
            f"{kind} round body\n")
        (self.ws / "facts" / f"F{number}-{slug}.md").write_text(
            text, encoding="utf-8")

    def _write_checker_records(self, claim: str, kind: str) -> None:
        # the single canonical verification record surface
        verdict = "verified" if kind == "success" else "refuted"
        (self.ws / "runs" / f"verify-redteam-{claim}.md").write_text(
            f"RED-TEAM VERDICT: "
            f"{'CONFIRMED' if kind == 'success' else 'REFUTED'}\n"
            f"verifier-identity: {CHECKER}\nverdict: {verdict}\n"
            f"claim: {claim}\n", encoding="utf-8")

    def _record_steps(self, claim: str) -> None:
        from rlvr import step_ledger  # noqa: PLC0415
        for i in range(2):
            step_ledger.record_step(self.ws, step_ledger.build_step_row(
                session_id=WORKER, tool="Bash",
                tool_input={"command": f"keygen-round-{claim}-{i}"},
                tool_response={"stdout": "ok"}, duration_ms=120000,
                ts=REMOTE_TS))

    def _verifier_dispatch(self, claim: str, round_no: int) -> dict:
        """The verifier subagent stand-in (deterministic checker).

        Fires the REAL verifier dispatch path so the unified log carries
        the hook-attributed verifier row the plan-drift reality check
        (D3) requires before a PROVEN claim can precede another
        dispatch. The claim is already PROVEN, so the battery takes the
        verifier-remediation pass-through; the claims transaction
        refuses (PROVEN has no dispatch edge) — the lifecycle log row is
        still written, and post_check removes the verifier worker.
        """
        import worker_budget  # noqa: PLC0415
        import dispatch_gate  # noqa: PLC0415
        import worker_budget_sinks  # noqa: PLC0415
        meta = {
            "version": 2, "claim": claim, "tier": 1, "tools": ["Read"],
            "agent": "kunglao-redteam",
            "method_family": "red-team-verification",
            "action_type": "verify", "context_recipe": "facts_snapshot",
            "verification_mode": "static", "control": "continue",
            "branch_budget": {"wall_s": 600, "retries": 9},
            "read_targets": [{"path": f"runs/verify-redteam-{claim}.md",
                              "lines": [1, 2]}],
            "read_fallback": "symbol-first",
        }
        prompt = (f"facts-snapshot: 1 facts at {REMOTE_TS}\n"
                  "agent-reasoning: maker-checker pass for the PROVEN "
                  "claim (closure-bench; verifier is the deterministic "
                  f"fixture checker); plan-{claim.replace('-', '')}.md\n"
                  + json.dumps({"kunglao_dispatch": meta}) + "\n")
        payload = {"cwd": str(self.ws), "hook_event_name": "PreToolUse",
                   "tool_use_id": f"toolu_verify_{round_no:02d}",
                   "tool_input": {"name": "kunglao-redteam",
                                  "description": "Verify the keygen fact",
                                  "prompt": prompt}}
        wb_rc, wb_out, wb_err = _run_hook(
            lambda: worker_budget.pre_check(payload, self._paths()),
            payload)
        updated = _updated_tool_input(wb_out)
        effective = ({**payload, "tool_input": updated} if updated
                     else payload)
        dg_rc = None
        if wb_rc == 0:
            dg_rc, _dg_out, _dg_err = _run_hook(
                dispatch_gate.main,
                {**effective, "hook_event_name": "PreToolUse"})
        worker_budget_sinks.post_check(
            {**effective, "hook_event_name": "PostToolUse",
             "tool_response": {"content": [{"type": "text",
                                            "text": "verifier done"}]}},
            self._paths())
        return {"wb_rc": wb_rc, "dg_rc": dg_rc, "wb_err": wb_err[-400:]}

    def _scripted_executor(self, claim: str, family: str, kind: str,
                           round_no: int,
                           accepted_input: dict | None = None) -> dict:
        """The ONLY substituted seam: play the worker's sanctioned writes."""
        import worker_budget_sinks  # noqa: PLC0415
        import round_closure  # noqa: PLC0415

        payload = self._envelope(claim, family, round_no)
        if accepted_input is not None:
            payload = {**payload, "tool_input": accepted_input}
        post = {**payload, "hook_event_name": "PostToolUse",
                "tool_response": {"content": [{"type": "text",
                                               "text": "worker done"}]}}
        rc_post = worker_budget_sinks.post_check(post, self._paths())
        worker_rows = self._dispatch_rows(claim)
        worker_obs = worker_rows[-1] if worker_rows else {}
        src = _resolve_fixture(
            "generator_good.py" if kind == "success"
            else "generator_bad.py")
        # a failure round's wrong candidate never clobbers the success
        # arm's artifact: it lands beside it for the parser/checker to
        # reject, while evidence/generator.py keeps the working output.
        target = ("generator.py" if kind == "success"
                  else "generator-rejected.py")
        shutil.copy(src, self.ws / "evidence" / target)
        (self.ws / "runs" / f"worker-status-{WORKER}.md").write_text(
            "status: DONE\ntokens: 1000\nduration_s: 2\n", encoding="utf-8")
        self._write_fact(claim, kind)
        self._write_checker_records(claim, kind)
        self._record_steps(claim)
        rc_close = round_closure.main_with_payload({
            "cwd": str(self.ws), "session_id": WORKER,
            "transcript_path": str(
                self.ws / "runs" / f"transcript-{claim}.jsonl")})
        verifier = (self._verifier_dispatch(claim, round_no)
                    if kind == "success" else {})
        # the ONE settlement entrance (post-segment-3): park the informed
        # input, record the settler launch, seal the verdict, settle
        from rlvr import settlement_gate as gate  # noqa: PLC0415
        step = f"cb-{claim}-s1"
        artifact_rel = f"evidence/{target}"
        credit = 1.0 if kind == "success" else 0.0
        gate.park_input(self.ws, claim, step, [artifact_rel])
        gate.record_settler_launch(self.ws, claim, "closure-bench-settler",
                                   step_id=step)
        gate.write_sealed_verdict(self.ws, step, {
            "schema": "settlement-verdict/1",
            "identity": "settler:closure-bench-settler",
            "claim": claim, "step_id": step,
            "question": "",
            "actions": [{"action_id": step, "credit": credit,
                         "evidence": [artifact_rel]}],
            "trajectory_credit": credit})
        res = gate.settle(
            self.ws, claim, step_id=step,
            oracle_verdict="pass" if kind == "success" else "fail",
            has_reproducible_evidence=(kind == "success"),
            family=family,
            cost_tokens=1000.0, cost_seconds=2.0)
        mint = res.get("claim_transition") or {}
        steps = res.get("steps") or []
        # the chain terminal: the settled claim's open chain closes (the
        # synchronous environment's close face)
        from rlvr import rollout_chain as _rc  # noqa: PLC0415
        _rc.close_face(self.ws, claim, str(mint.get("to") or ""), None)
        return {"rc_post": rc_post, "rc_close": rc_close,
                "transition": {"ok": bool(mint.get("ok")),
                               "to": mint.get("to"),
                               "reason": mint.get("reason")},
                "verifier": verifier,
                "observation": worker_obs,
                "settle": {"settled": bool(res.get("settled")),
                           "banked": bool(steps and steps[0].get("appended")),
                           "rounds": 1 if res.get("settled") else 0,
                           "cases_armed": 0}}

    def _from_snapshot(self, target_root: Path) -> "ClosureBenchCore":
        """A fresh bench whose workspace is the post-bootstrap snapshot."""
        clone = type(self)(target_root, seed=self.seed)
        shutil.copytree(self.snapshot, clone.ws)
        return clone

    def _capture_wake(self) -> dict:
        return _load_json(self.ws / "runs" / "rollout-timer-wake.json")

    def _round(self, round_no: int, kind: str) -> dict:
        import decide_face  # noqa: PLC0415
        rc = decide_face.decide_once(self.ws, seed=self.seed + round_no)
        pending = _newest_pending(self.ws)
        claim = str(pending.get("claim") or "")
        family = str(pending.get("family") or "")
        record = {"round": round_no, "kind": kind, "claim": claim,
                  "family": family, "decide_rc": rc}
        if not claim:
            record["error"] = "no pending chain decision"
            return record
        payload = self._envelope(claim, family, round_no)
        admit = self._admit(payload)
        record["admit"] = {"wb_rc": admit["wb_rc"],
                           "dg_rc": admit["dg_rc"]}
        record["wake"] = self._capture_wake()
        if admit["wb_rc"] != 0 or admit["dg_rc"] != 0:
            record["error"] = (admit["wb_err"] or admit["dg_err"] or
                               admit["dg_out"] or "dispatch rejected")
            return record
        record.update(self._scripted_executor(
            claim, family, kind, round_no,
            accepted_input=admit.get("updated_input")))
        record["dispatch_id"] = str(
            (record.get("observation") or {}).get("dispatch_id") or "")
        return record

    # -- the experiment ---------------------------------------------
    def run_core(self) -> "ClosureBenchCore":
        """The state-producing experiment (no assertion side effects)."""
        started = time.monotonic()
        self._seed_workspace_inputs()
        self._run_init()
        self.timings["init"] = round(time.monotonic() - started, 2)
        self.facts["init_case_ids"] = sorted(
            p.stem for p in (self.ws / "oracle" / "cases").glob("*.yaml"))
        self._seed_feeder()
        self._seed_hypotheses()
        self._install_oracle_fixture()
        self._seed_runtime()
        # a post-bootstrap snapshot feeds the replay and stalled-queue
        # scenarios without a second init (same bytes, same state).
        self.snapshot = self.root / "bootstrap"
        if self.snapshot.exists():
            shutil.rmtree(self.snapshot)
        shutil.copytree(self.ws, self.snapshot)
        # the A16 scheduled-mechanism pass is not part of the asserted
        # loop and its subprocess budget is prohibitive for a <90s bench;
        # the documented harness opt-out is exact 0 (never the default).
        old = os.environ.get("KUNGLAO_MECH_PASS_ON_BEAT")
        os.environ["KUNGLAO_MECH_PASS_ON_BEAT"] = "0"
        rounds_started = time.monotonic()
        try:
            self.rounds = [self._round(i, kind)
                           for i, kind in enumerate(SCHEDULE, start=1)]
        finally:
            if old is None:
                os.environ.pop("KUNGLAO_MECH_PASS_ON_BEAT", None)
            else:
                os.environ["KUNGLAO_MECH_PASS_ON_BEAT"] = old
        self.timings["rounds"] = round(time.monotonic() - rounds_started, 2)
        self.core_digest = self._digest(self)
        return self
