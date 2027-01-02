# -*- coding: utf-8 -*-
"""tests/_closure_bench_seams.py — rc6 closure-bench seam assertions
A15-A19 (K1, K2, K3, K4, K5).

  A15  K1  redteam template record (verdict + verifier-identity) is
           accepted by verifier_integrity/write_gate and unblocks the
           PROVEN mint; a heading-only record is refused.
  A16  K2  duplicate settlement: the oracle pass settles first (no
           verification record) -> mint refused; the record lands ->
           re-settle (ledger duplicate) -> PROVEN without double-bank.
  A17  K3  blind park admits runs/ artifacts only (facts/notes
           excluded); a phantom stop neither consumes nor parks.
  A18  K4  completion_gate blocks Stop with SETTLEMENTS_PENDING naming
           the claim + kunglao-settler action; a landed verdict clears.
  A19  K5  a tripped cost breaker refuses a worker dispatch and admits
           verifier-role dispatches (redteam/settler).

Each case is pinned to fail on the pre-fix (dev 53a13b8c) semantics.
"""
from __future__ import annotations

import json
import os
import re

from _closure_bench_core import ROOT, _load_json, _run_hook
from _closure_bench_seams_base import SeamAssertionBase


class SeamAssertionMixinA(SeamAssertionBase):
    # -- A15 (K1): redteam template record -> PROVEN mint -----------
    def _seam_redteam_template(self) -> str | None:
        text = (ROOT / "agents" / "kunglao-redteam.md").read_text(
            encoding="utf-8")
        m = re.search(
            r"Write `runs/verify-redteam-<target>\.md`[^\n]*\n\s*```[^\n]*\n"
            r"(.*?)\n```", text, re.DOTALL)
        return m.group(1) if m else None

    def _a15(self) -> None:
        try:
            import verifier_integrity as vi  # noqa: PLC0415
            import write_gate as wg  # noqa: PLC0415
            from rlvr import settlement_gate as gate  # noqa: PLC0415
            tpl = self._seam_redteam_template()
            if not tpl:
                self._result("A15", False,
                             "the redteam template block was not found")
                return
            has_contract = bool(
                re.search(r"^verdict:\s*\S+", tpl, re.M)
                and re.search(r"^verifier-identity:\s*\S+", tpl, re.M))

            def scenario(name: str, mode: str) -> dict:
                b = self._seam_clone(name)
                _, claim, family, pend = self._seam_decide(b)
                if not claim:
                    return {"error": "no pending decision"}
                admit, accepted, rc_post = self._seam_admit_post(
                    b, b._envelope(claim, family, 1))
                if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0 \
                        or rc_post != 0:
                    return {"error": f"dispatch failed: {admit} post={rc_post}"}
                fid, _ = self._seam_write_fact(b, claim, slug="keygen")
                art = self._seam_write_artifact(b, claim)
                self._seam_record_steps(b, claim)
                if mode == "template":
                    rec = re.sub(r"^verdict:.*$", "verdict: CONFIRMED", tpl,
                                 flags=re.M)
                    rec = re.sub(r"^verifier-identity:.*$",
                                 "verifier-identity: fixture-checker", rec,
                                 flags=re.M)
                    rec = rec.replace("<claim/target description>",
                                      f"{claim} ({fid})")
                    rec = rec.replace(
                        "<claim id C-NN and the fact id F-NNN this record "
                        "verifies, when it backs a fact promotion>",
                        f"{claim} {fid}")
                    rec = rec.replace(
                        "<the claim, as given by the orchestrator>",
                        f"{claim} {fid}")
                else:
                    rec = (
                        f"# Red-team verification: {claim} ({fid})\n"
                        "RED-TEAM VERDICT: CONFIRMED\n"
                        "verifier-identity: fixture-checker\n"
                        f"claim: {claim} {fid}\n"
                        f"## Claim under attack\n{claim}\n")
                (b.ws / "runs" / f"verify-redteam-{claim}.md").write_text(
                    rec, encoding="utf-8")
                rc_stop = self._seam_stop(b, claim)
                gate.park_input(b.ws, claim, claim, [art])
                inp = b.ws / "runs" / f"settlement-input-{claim}.json"
                if not inp.is_file():
                    return {"error": f"parked input missing "
                                     f"(stop rc={rc_stop})",
                            "claim": claim, "fid": fid}
                self._seam_seal_verdict(b.ws, claim)
                res = gate.settle(b.ws, claim, step_id=claim,
                                  oracle_verdict="pass")
                return {
                    "claim": claim, "fid": fid,
                    "resolve": vi.resolve_verification(
                        b.ws, claim, f"runs/verify-redteam-{claim}.md"),
                    "write_gate": wg._fact_runs_records(fid, b.ws),
                    "settled": res.get("settled"),
                    "mint": res.get("claim_transition") or {},
                    "status": self._seam_claim_status(b.ws, claim),
                }

            tpl_res = scenario("rc6-a15-template", "template")
            head_res = scenario("rc6-a15-heading", "heading")
            t_ok = (
                not tpl_res.get("error")
                and tpl_res.get("resolve", (False,))[0] is True
                and tpl_res.get("resolve", ("", ""))[1] == "confirmed"
                and tpl_res.get("write_gate", (False,))[0] is True
                and tpl_res.get("settled") is True
                and (tpl_res.get("mint") or {}).get("ok") is True
                and (tpl_res.get("mint") or {}).get("from") == "IN_PROGRESS"
                and (tpl_res.get("mint") or {}).get("to") == "PROVEN"
                and tpl_res.get("status") == "PROVEN")
            h_mint = head_res.get("mint") or {}
            h_ok = (
                not head_res.get("error")
                and head_res.get("resolve", (False,))[0] is False
                and h_mint.get("ok") is False
                and "verification" in str(h_mint.get("reason") or "")
                and head_res.get("status") == "IN_PROGRESS")
            passed = has_contract and t_ok and h_ok
            self._result(
                "A15", passed,
                (f"template record resolved (confirmed) and minted PROVEN "
                 f"(write_gate ok); heading-only refused (claim stayed "
                 f"IN_PROGRESS)" if passed else
                 f"redteam record seam failed: template_contract="
                 f"{has_contract} template={tpl_res} heading={head_res}"),
                template_contract=has_contract, template=tpl_res,
                heading=head_res)
        except Exception as exc:  # noqa: BLE001 — the report is the truth
            self._result("A15", False,
                         f"K1 redteam seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A16 (K2): duplicate settlement mints without double-bank --
    def _a16(self) -> None:
        try:
            from rlvr import q_cells as qc  # noqa: PLC0415
            from rlvr import settlement_gate as gate  # noqa: PLC0415
            b = self._seam_clone("rc6-a16")
            _, claim, family, _ = self._seam_decide(b)
            if not claim:
                self._result("A16", False, "no pending decision")
                return
            admit, _, rc_post = self._seam_admit_post(
                b, b._envelope(claim, family, 1))
            if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0 \
                    or rc_post != 0:
                self._result("A16", False,
                             f"dispatch failed: {admit} post={rc_post}")
                return
            art = self._seam_write_artifact(b, claim)
            self._seam_record_steps(b, claim)
            if self._seam_stop(b, claim) != 0:
                self._result("A16", False, "stop face returned non-zero")
                return
            gate.park_input(b.ws, claim, claim, [art])
            inp = b.ws / "runs" / f"settlement-input-{claim}.json"
            if not inp.is_file():
                self._result("A16", False,
                             "parked input missing after stop face")
                return
            self._seam_seal_verdict(b.ws, claim)

            def _snap() -> dict:
                exp = b.ws / "runs" / "experience.jsonl"
                exp_bytes = exp.read_bytes() if exp.is_file() else b""
                roll = 0
                sp = b.ws / "runs" / "settlement.jsonl"
                if sp.is_file():
                    for ln in sp.read_text(encoding="utf-8").splitlines():
                        if not ln.strip():
                            continue
                        try:
                            row = json.loads(ln)
                        except ValueError:
                            continue
                        if row.get("schema") == "rollout-ledger/1":
                            roll += 1
                obs = qc.JSONLQStore(b.ws).observations()
                credits = sum(
                    1 for r in obs
                    if r.get("credit") is not None
                    and r.get("source") in ("settlement", "a1"))
                steps = sum(
                    1 for r in obs
                    if str(r.get("claim") or "") == claim
                    and r.get("credit_kind") == "step_reward")
                a1 = sum(
                    1 for r in obs
                    if str(r.get("claim") or "") == claim
                    and r.get("credit_kind") == "a1_reward")
                return {"exp": exp_bytes, "roll": roll, "credits": credits,
                        "steps": steps, "a1": a1}

            first = gate.settle(b.ws, claim, step_id=claim,
                                oracle_verdict="pass")
            status1 = self._seam_claim_status(b.ws, claim)
            before = _snap()
            (b.ws / "runs" / f"verify-redteam-{claim}.md").write_text(
                f"verifier-identity: fixture-checker\n"
                f"verdict: verified\nclaim: {claim}\n", encoding="utf-8")
            second = gate.settle(b.ws, claim, step_id=claim,
                                 oracle_verdict="pass")
            after = _snap()
            status2 = self._seam_claim_status(b.ws, claim)
            third = gate.settle(b.ws, claim, step_id=claim,
                                oracle_verdict="pass")
            after3 = _snap()
            m1 = first.get("claim_transition") or {}
            m2 = second.get("claim_transition") or {}
            first_ok = (
                first.get("settled") is True
                and m1.get("ok") is False
                and "verification" in str(m1.get("reason") or "")
                and status1 == "IN_PROGRESS"
                and before["steps"] == 1 and before["a1"] == 0)
            second_ok = (
                second.get("settled") is False
                and second.get("duplicate") is True
                and m2.get("ok") is True
                and m2.get("from") == "IN_PROGRESS"
                and m2.get("to") == "PROVEN"
                and status2 == "PROVEN"
                and after["steps"] == 1)
            no_double = (after3 == after and after["steps"] == 1
                         and after["a1"] <= 1
                         and third.get("duplicate") is True)
            passed = first_ok and second_ok and no_double
            self._result(
                "A16", passed,
                (f"first settle refused the mint (no verification), "
                 f"duplicate re-settle minted PROVEN without double-bank"
                 if passed else
                 f"duplicate-settle seam failed: first={first.get('settled')}"
                 f"/{m1.get('ok')} second={second.get('settled')}/"
                 f"{second.get('duplicate')}/{m2} status={status1}->"
                 f"{status2} before={before['roll']}/{before['credits']}"
                 f"/{before['steps']} after={after['roll']}/"
                 f"{after['credits']}/{after['steps']} after3="
                 f"{after3['roll']}/{after3['credits']}/{after3['steps']}"),
                claim=claim, first_mint=m1, second_mint=m2,
                first_settled=first.get("settled"),
                second_duplicate=second.get("duplicate"),
                status={"first": status1, "second": status2},
                no_double_bank=no_double,
                bank_before={k: (v if k != "exp" else len(v))
                             for k, v in before.items()},
                bank_after={k: (v if k != "exp" else len(v))
                            for k, v in after.items()})
        except Exception as exc:  # noqa: BLE001
            self._result("A16", False,
                         f"K2 duplicate-settle seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A17 (K3): park shape — runs/ artifacts only, stop audit-only --
    def _a17(self) -> None:
        try:
            from rlvr import settlement_gate as gate  # noqa: PLC0415
            b = self._seam_clone("rc6-a17")
            _, claim, family, _ = self._seam_decide(b)
            if not claim:
                self._result("A17", False, "no pending decision")
                return
            admit, _, rc_post = self._seam_admit_post(
                b, b._envelope(claim, family, 1),
                tool_name="Agent", agent_id="agent-real-1")
            if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0 \
                    or rc_post != 0:
                self._result("A17", False,
                             f"dispatch failed: {admit} post={rc_post}")
                return
            stash_path = b.ws / "runs" / f"dispatch-launch-{claim}.json"
            if not stash_path.is_file():
                self._result("A17", False, "launch stash missing")
                return
            stash = _load_json(stash_path)
            bound = str(stash.get("agent_id") or "")
            art = self._seam_write_artifact(b, claim, name=f"verify-{claim}.py")
            self._seam_write_fact(b, claim, slug="keygen")
            notes = b.ws / "notes"
            notes.mkdir(parents=True, exist_ok=True)
            (notes / f"{claim}.md").write_text("note body\n",
                                               encoding="utf-8")
            self._seam_record_steps(b, claim)
            rc_phantom = self._seam_stop(b, claim, agent_id="phantom-x")
            stash_after_phantom = stash_path.is_file()
            parked_after_phantom = bool(
                list((b.ws / "runs").glob("settlement-input-*.json")))
            rc_real = self._seam_stop(b, claim, agent_id="agent-real-1")
            stash_after_real = stash_path.is_file()
            parked_after_stops = bool(
                list((b.ws / "runs").glob("settlement-input-*.json")))
            # the park face: the step window scan admits the runs/ artifact
            # and the exclusion wall screens the narrative faces
            started = str(stash.get("ts") or "")
            arts = gate.step_window_artifacts(b.ws, started) \
                if started else []
            parked = gate.park_input(b.ws, claim, claim, arts)
            doc = parked.get("doc") or {}
            arts_list = [str((a or {}).get("path") or "")
                         for a in doc.get("artifacts") or []]
            pending = [str(p.get("claim") or "")
                       for p in gate.pending_rulings(b.ws)]
            passed = (
                bound == "agent-real-1" and rc_phantom == 0
                and stash_after_phantom and not parked_after_phantom
                and rc_real == 0 and stash_after_real
                and not parked_after_stops
                and arts == [art] and arts_list == [art]
                and claim in pending)
            self._result(
                "A17", passed,
                (f"stop is audit-only (stash kept, nothing parked); the "
                 f"step-window park admits the runs/ artifact only "
                 f"({arts_list})" if passed else
                 f"park-shape seam failed: bound={bound!r} phantom_rc="
                 f"{rc_phantom} stash_kept={stash_after_phantom} "
                 f"phantom_parked={parked_after_phantom} real_rc={rc_real} "
                 f"stash_after_real={stash_after_real} "
                 f"parked_after_stops={parked_after_stops} "
                 f"arts={arts} artifacts={arts_list} pending={pending}"),
                claim=claim, bound_agent_id=bound,
                phantom_rc=rc_phantom,
                stash_kept_after_phantom=stash_after_phantom,
                phantom_parked=parked_after_phantom,
                real_rc=rc_real,
                stash_kept_after_real=stash_after_real,
                artifacts=arts_list, expected_artifact=art,
                pending=pending)
        except Exception as exc:  # noqa: BLE001
            self._result("A17", False,
                         f"K3 park-shape seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A18 (K4): the pending-rulings dispatch read face ----------
    def _a18(self) -> None:
        try:
            from rlvr import settlement_gate as gate  # noqa: PLC0415
            from hook_exit_codes import ExitCode  # noqa: PLC0415
            b = self._seam_clone("rc6-a18")
            _, claim, family, _ = self._seam_decide(b)
            if not claim:
                self._result("A18", False, "no pending decision")
                return
            admit, _, rc_post = self._seam_admit_post(
                b, b._envelope(claim, family, 1))
            if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0 \
                    or rc_post != 0:
                self._result("A18", False,
                             f"dispatch failed: {admit} post={rc_post}")
                return
            art = self._seam_write_artifact(b, claim)
            self._seam_record_steps(b, claim)
            gate.park_input(b.ws, claim, claim, [art])
            pending = gate.pending_rulings(b.ws)
            claims = [str(p.get("claim") or "") for p in pending]
            paths = [str(p.get("path") or "") for p in pending]
            steps = [str(p.get("step_id") or "") for p in pending]
            named_ok = (claim in claims and str(claim) in steps
                        and bool(paths)
                        and all(p.startswith("runs/settlement-input-")
                                for p in paths))
            self._seam_seal_verdict(b.ws, claim)
            pending_after = gate.pending_rulings(b.ws)
            retired = not hasattr(ExitCode, "SETTLEMENTS_PENDING")
            passed = named_ok and pending_after == [] and retired
            self._result(
                "A18", passed,
                (f"the parked ruling is named on the dispatch read face "
                 f"({claims}); a landed verdict clears it; the "
                 f"SETTLEMENTS_PENDING Stop lock is retired" if passed else
                 f"pending-rulings seam failed: named={named_ok} "
                 f"pending_after={pending_after} retired={retired} "
                 f"claims={claims} steps={steps} paths={paths}"),
                claims=claims, paths=paths, steps=steps,
                pending_after=pending_after, retired=retired)
        except Exception as exc:  # noqa: BLE001
            self._result("A18", False,
                         f"K4 pending-rulings seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A19 (K5): cost-breaker role exemption ----------------------
    def _a19(self) -> None:
        try:
            import cost_input_capture as cic  # noqa: PLC0415
            import worker_budget_sinks as sinks  # noqa: PLC0415
            from datetime import datetime, timezone  # noqa: PLC0415
            b = self._seam_clone("rc6-a19")
            _, claim, family, _ = self._seam_decide(b)
            if not claim:
                self._result("A19", False, "no pending decision")
                return
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            ratio_path = b.ws / cic.COCKPIT_RATIO_REL
            ratio_path.parent.mkdir(parents=True, exist_ok=True)
            ratio_path.write_text(json.dumps({
                "ts": now, "machine_input_tokens": 3000,
                "analysis_input_tokens": 400,
                "analysis_output_tokens": 600,
                "analysis_total_tokens": 1000, "ratio": 3.0,
                "alarm": True}), encoding="utf-8")
            saved = {k: os.environ.pop(k, None)
                     for k in ("KUNGLAO_COST_BREAKER",
                               "KUNGLAO_COST_BREAKER_K")}
            try:
                worker = b._admit(b._envelope(claim, family, 1))
                verifier_results = {}
                for agent, tool_id in (("kunglao-redteam",
                                        "toolu_seam_v19a"),
                                       ("kunglao-settler",
                                        "toolu_seam_v19b")):
                    payload = self._seam_verifier_payload(
                        b, claim, agent=agent, tool_id=tool_id)
                    rc, out, err = _run_hook(
                        lambda p=payload: sinks.pre_check(p, b._paths()),
                        payload)
                    verifier_results[agent] = {
                        "rc": rc, "costbreaker": "costbreaker" in
                        ((err or "") + (out or "")).lower()}
            finally:
                for key, val in saved.items():
                    if val is not None:
                        os.environ[key] = val
            worker_ok = (worker.get("wb_rc") != 0
                         and "costbreaker" in str(worker.get("wb_err")
                                                  or "").lower())
            verifier_ok = all(
                v["rc"] == 0 and not v["costbreaker"]
                for v in verifier_results.values())
            passed = worker_ok and verifier_ok
            self._result(
                "A19", passed,
                (f"tripped breaker refused the worker dispatch and admitted "
                 f"verifier-role dispatches {sorted(verifier_results)}"
                 if passed else
                 f"cost-breaker role seam failed: worker_rc="
                 f"{worker.get('wb_rc')} worker_costbreaker={worker_ok} "
                 f"verifiers={verifier_results}"),
                claim=claim, worker_rc=worker.get("wb_rc"),
                worker_err=str(worker.get("wb_err") or "")[:300],
                verifiers=verifier_results)
        except Exception as exc:  # noqa: BLE001
            self._result("A19", False,
                         f"K5 cost-breaker role seam failed: "
                         f"{type(exc).__name__}: {exc}")
