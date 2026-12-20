# -*- coding: utf-8 -*-
"""tests/_closure_bench_assertions.py — the closure-bench assertion faces.

Each A-face is one assertion of the closure predicate; the report is the
truth (PASS/FAIL + owning card + evidence). This module is a mixin for
``_closure_bench_harness.ClosureBench`` and carries no pytest surface.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import sys
from pathlib import Path

from _closure_bench_core import (ROOT,
                                 SCHEDULE, _load_json,
                                 _load_yaml, _newest_pending, _run_hook)


class AssertionMixin:
    # -- assertion faces --------------------------------------------
    def _a1(self) -> None:
        import oracle_case_admission  # noqa: PLC0415
        import settle_round_credit  # noqa: PLC0415
        init_cases = self.facts.get("init_case_ids") or []
        armed = sorted(settle_round_credit.armed_case_ids(self.ws))
        admitted = oracle_case_admission.admit_set(
            self.ws / "oracle" / "cases")
        refused = {str(r.get("id")): r.get("reason")
                   for r in admitted.get("refused") or []
                   if isinstance(r, dict)}
        admitted_ids = {str(r.get("id")) for r in admitted.get("admitted") or []
                        if isinstance(r, dict)}
        missing_armed = [c for c in init_cases if c not in armed]
        bad = {c: refused[c] for c in init_cases if c in refused}
        not_admitted = [c for c in init_cases
                        if c not in admitted_ids and c not in refused]
        passed = bool(init_cases) and not missing_armed and not bad \
            and not not_admitted
        self._result(
            "A1", passed,
            (f"all {len(init_cases)} init-compiled cases armed and accepted "
             f"by the admission lints" if passed else
             f"init cases {init_cases}: armed={len(armed)} "
             f"refused={bad} unclassified={not_admitted}"),
            init_cases=init_cases, armed=armed, refused=bad,
            unclassified=not_admitted)

    def _a2(self) -> None:
        path = self.ws / "runs" / "llm-prior.json"
        doc = _load_json(path)
        families = doc.get("families") or {}
        mass = sum(float(v.get("alpha") or 0.0) + float(v.get("beta") or 0.0)
                   for v in families.values() if isinstance(v, dict))
        passed = (doc.get("schema") == "llm-prior/1"
                  and len(families) >= 2 and 0.05 <= mass <= 1.0)
        self._result(
            "A2", passed,
            (f"runs/llm-prior.json schema={doc.get('schema')!r} "
             f"families={len(families)} total_mass={round(mass, 6)}"
             if passed else
             f"feeder prior missing/weak: exists={path.is_file()} "
             f"schema={doc.get('schema')!r} families={len(families)} "
             f"total_mass={round(mass, 6)}"),
            families=sorted(families), total_mass=round(mass, 6))

    def _a3(self) -> None:
        records = [r for r in self.rounds if r.get("claim")]
        rejected = [r for r in records
                    if r.get("admit", {}).get("wb_rc") != 0
                    or r.get("admit", {}).get("dg_rc") != 0]
        started = [r for r in records
                   if r.get("rc_post") == 0 and r.get("rc_close") == 0
                   and (r.get("dispatch_id") or "")]
        passed = (len(records) == len(SCHEDULE)
                  and not rejected and len(started) == len(records))
        first_reject = rejected[0].get("error") if rejected else ""
        self._result(
            "A3", passed,
            (f"all {len(records)} dispatches passed the v2 admission "
             f"battery and started the scripted worker" if passed else
             f"{len(rejected)}/{len(records)} dispatches rejected; "
             f"started={len(started)}; first reject: "
             f"{str(first_reject)[:500]}"),
            dispatches=[{"claim": r["claim"], "family": r["family"],
                         "admit": r.get("admit")} for r in records])

    def _a4(self) -> None:
        problems = []
        rows_checked = 0
        for r in self.rounds:
            obs = r.get("observation") or {}
            if not obs:
                continue
            rows_checked += 1
            arm = str(obs.get("arm_key") or "")
            parts = arm.split("|")
            got_context = parts[1] if len(parts) > 1 else ""
            got_verif = parts[2] if len(parts) > 2 else ""
            got_tier = parts[3] if len(parts) > 3 else ""
            want_context = "facts_snapshot"
            want_verif = "static"
            want_tier = str(obs.get("tier"))
            # K20: the arm_key context dim is the envelope context_recipe,
            # never the tool-chain recipe id (its own row column)
            if got_context != want_context:
                problems.append(
                    f"{r['claim']}: arm_key context={got_context!r} != "
                    f"envelope context_recipe={want_context!r}")
            if str(obs.get("recipe_source") or "") == "sampled" \
                    and not str(obs.get("recipe_id") or ""):
                problems.append(
                    f"{r['claim']}: sampled recipe id missing from the row")
            if got_tier != want_tier:
                problems.append(
                    f"{r['claim']}: arm_key tier={got_tier!r} != dispatch "
                    f"tier={want_tier!r}")
            if got_verif != want_verif:
                problems.append(
                    f"{r['claim']}: arm_key verif={got_verif!r} != "
                    f"effective mode={want_verif!r}")
        passed = rows_checked >= 2 and not problems
        self._result(
            "A4", passed,
            (f"{rows_checked} observation rows carry the effective arm"
             if passed else
             f"{len(problems)} arm-key mismatch(es) across {rows_checked} "
             f"rows: " + "; ".join(problems[:4])),
            rows=rows_checked, problems=problems[:8])

    def _a5_probe(self) -> None:
        import decide_face  # noqa: PLC0415
        import pq_claims  # noqa: PLC0415
        from hypothesis_store import Hypothesis, HypothesisStore  # noqa: PLC0415
        try:
            claim_row = pq_claims.create_claim(
                self.ws, title="v2 field-completeness probe",
                answers_question="pq1", status="OPEN")
        except Exception as exc:  # noqa: BLE001 — report as the probe
            self._result("A5", False,
                         f"probe claim could not be minted: "
                         f"{type(exc).__name__}: {exc}")
            return
        cid = str(claim_row.get("id") or "")
        try:
            HypothesisStore(self.ws / "hypotheses").create(Hypothesis(
                id="H-CB-probe", claim_id=cid, competitor_group="pq-pq1",
                candidates=["probe-a", "probe-b", "probe-c"]))
        except FileExistsError:
            pass
        rc = decide_face.decide_once(self.ws, seed=self.seed)
        pending = _newest_pending(self.ws)
        if str(pending.get("claim") or "") != cid:
            self._result("A5", False,
                         f"probe dispatch not selected by the decision "
                         f"(rc={rc}, pending={pending.get('claim')!r})")
            return
        payload = self._envelope(cid, str(pending.get("family") or ""), 90,
                                 omit="verification_mode", staged=False)
        admit = self._admit(payload)
        row = {}
        warn = (admit.get("wb_err") or "") + (admit.get("dg_err") or "")
        if admit["wb_rc"] == 0 and admit["dg_rc"] == 0:
            rows = self._dispatch_rows(cid)
            row = rows[-1] if rows else {}
        refused = admit["wb_rc"] != 0 or admit["dg_rc"] != 0
        marked = bool(row.get("arm_defaulted"))
        passed = refused or marked
        self._result(
            "A5", passed,
            (f"missing v2 field refused by the battery (wb={admit['wb_rc']}, "
             f"dg={admit['dg_rc']})" if refused else
             "missing v2 field marked arm_defaulted, one warn"
             if marked else
             f"dispatch accepted; the row lacks the arm_defaulted marker "
             f"(warn_seen={'lacks the v2 action' in warn})"),
            probe_claim=cid, wb_rc=admit["wb_rc"], dg_rc=admit["dg_rc"],
            arm_key=row.get("arm_key"), arm_defaulted=marked,
            warn_seen="lacks the v2 action" in warn)

    def _a6(self) -> None:
        from rlvr import dispatch_selection, q_cells  # noqa: PLC0415
        rows = [r for r in q_cells.JSONLQStore(self.ws).observations()
                if r.get("source") in ("settlement", "credit-amendment")]
        with_cost = [r for r in rows
                     if isinstance(r.get("cost_t"), (int, float))
                     and not isinstance(r.get("cost_t"), bool)
                     and float(r.get("cost_t")) >= 0.0]
        positive = [r for r in with_cost if float(r["cost_t"]) > 0.0]
        anchor = q_cells.task_open_signature(self.ws)
        families = sorted({str(r.get("method_family") or "")
                           for r in rows if r.get("method_family")})
        priors = {fam: dispatch_selection.family_cost_prior(
            self.ws, anchor, fam) for fam in families}
        settled = {fam: p for fam, p in priors.items()
                   if p.get("source") == "settled-median"}
        passed = (len(rows) >= 2 and len(with_cost) == len(rows)
                  and bool(positive) and bool(settled))
        self._result(
            "A6", passed,
            (f"{len(with_cost)}/{len(rows)} credited rows carry cost_t; "
             f"{len(settled)} family cost prior(s) are settled-median"
             if passed else
             f"cost writer missing: {len(with_cost)}/{len(rows)} credited "
             f"rows carry cost_t ({len(positive)} positive); "
             f"family_cost_prior sources="
             f"{ {f: p.get('source') for f, p in priors.items()} }"),
            credited_rows=len(rows), with_cost=len(with_cost),
            positive=len(positive), priors=priors)

    def _a7(self) -> None:
        from rlvr import q_cells  # noqa: PLC0415
        rows = [r for r in q_cells.JSONLQStore(self.ws).observations()
                if r.get("credit") is not None
                and r.get("source") in ("settlement", "credit-amendment")]
        arms = sorted({str(r.get("arm_key") or r.get("method_family") or "")
                       for r in rows if (r.get("arm_key")
                                         or r.get("method_family"))})
        credits = sorted({round(float(r.get("credit") or 0.0), 6)
                          for r in rows})
        passed = len(rows) >= 2 and len(arms) >= 2 and len(credits) >= 2
        self._result(
            "A7", passed,
            (f"{len(rows)} credit rows across {len(arms)} arms with "
             f"credit variance {credits}" if passed else
             f"credit density/variance insufficient: rows={len(rows)} "
             f"arms={len(arms)} credits={credits}"),
            rows=len(rows), arms=arms, credits=credits)

    def _a8(self) -> None:
        import event_loop  # noqa: PLC0415
        policy = event_loop.ThompsonPolicy(seed=self.seed)
        before = (dict(policy.alpha), dict(policy.beta))
        observed = 0
        state = event_loop.LoopState(self.ws)
        for event in event_loop.iter_pending(self.ws):
            obs = state.update(event)
            if obs is not None:
                policy.observe(*obs)
                observed += 1
        moved = policy.alpha != before[0] or policy.beta != before[1]
        passed = observed > 0 and moved and policy.observations > 0
        self._result(
            "A8", passed,
            (f"policy observed {observed} settlement credit event(s); "
             f"alpha/beta moved (observations={policy.observations})"
             if passed else
             f"no credit-bearing event reached the policy "
             f"(observations={observed}, posterior_moved={moved}); the "
             f"settle.appended receipt carries no credit/arm"),
            observed=observed, posterior_moved=moved,
            policy_obs=policy.observations)

    def _a9(self) -> None:
        """Credit on a STILL-DISPATCHABLE claim must change the choice.

        The credited row lands on an IN_PROGRESS claim through the
        production MACRO reward face (``observe_reward`` matched to its
        pending dispatch row) — the claim-cell selection feed is the A1
        reward, never the scalar ladder. The control is a second,
        untried dispatchable claim. The same seed is replayed with the
        workspace rows and with ``rows=[]``; the assertion passes only
        when a seed exists where the two choices differ and the
        stripped control is stable across a re-run.
        """
        from rlvr import dispatch_selection, q_cells  # noqa: PLC0415
        import claims_store  # noqa: PLC0415
        import decide_face  # noqa: PLC0415
        import pq_claims  # noqa: PLC0415
        import yaml  # noqa: PLC0415
        try:
            clone = self._from_snapshot(self.root / "a9")
            reg = yaml.safe_load(
                (clone.ws / "claim-register.yaml")
                .read_text(encoding="utf-8")) or {}
            for row in reg.get("claims") or []:
                if str(row.get("status") or "").upper() in ("OPEN",
                                                            "IN_PROGRESS"):
                    claims_store.apply(clone.ws, str(row.get("id")),
                                       "settle_deferred",
                                       actor="closure-bench")
            credited_row = pq_claims.create_claim(
                clone.ws, title="a9 credited claim",
                answers_question="pq1", status="OPEN")
            credited = str(credited_row.get("id") or "")
            decide_face.decide_once(clone.ws, seed=clone.seed)
            pending = _newest_pending(clone.ws)
            family = str(pending.get("family") or "")
            prompt = clone._envelope(
                credited, family, 1,
                staged=False)["tool_input"]["prompt"]
            meta = {"method_family": family, "action_type": "dispatch",
                    "context_recipe": "facts_snapshot",
                    "verification_mode": "static", "tier": 1}
            intent = claims_store.begin_dispatch(
                clone.ws, credited, actor="closure-bench", tier=1,
                prompt=prompt, method_family=family,
                branch_budget={"wall_s": 600, "retries": 1})
            commit = claims_store.commit_dispatch(clone.ws, credited)
            if not (intent.ok and commit.ok):
                self._result(
                    "A9", False,
                    f"credited dispatch transaction refused: "
                    f"{intent.reason} / {commit.reason}")
                return
            observation = q_cells.record_dispatch_observation(
                clone.ws, prompt, envelope_meta=meta, claim=credited,
                dispatch_id=commit.journal_id, tier=1)
            if not observation.get("appended"):
                self._result(
                    "A9", False,
                    f"the credited dispatch left no q-cell row: "
                    f"{observation.get('reason')}")
                return
            dispatch_id = str(commit.journal_id or "")
            bank = q_cells.observe_reward(
                clone.ws, dispatch_id,
                {"completion": 1.0, "milestone_progress": 0.0,
                 "cost_term": 0.0, "r": 1.0},
                rubric_version=1, claim=credited)
            if not bank.get("appended"):
                self._result(
                    "A9", False,
                    f"the settlement credit did not bank on the "
                    f"dispatchable claim: {bank.get('reason')}")
                return
            control_row = pq_claims.create_claim(
                clone.ws, title="a9 untried control",
                answers_question="pq2", status="OPEN")
            control = str(control_row.get("id") or "")
            anchor = q_cells.task_open_signature(clone.ws)
            found = None
            for seed in range(1, 501):
                with_credit = dispatch_selection.select_claims(
                    clone.ws, anchor, family, seed=seed)
                stripped = dispatch_selection.select_claims(
                    clone.ws, anchor, family, seed=seed, rows=[])
                if (with_credit.get("chosen")
                        and stripped.get("chosen")
                        and with_credit.get("chosen")
                        != stripped.get("chosen")):
                    found = (seed, with_credit, stripped)
                    break
            if found is None:
                self._result(
                    "A9", False,
                    "no seed in 1..500 flips the choice between the "
                    "credited and stripped reads")
                return
            seed, with_credit, stripped = found
            stripped_again = dispatch_selection.select_claims(
                clone.ws, anchor, family, seed=seed, rows=[])
            stable = (stripped_again.get("chosen")
                      == stripped.get("chosen"))
            cells_with = {c: v.get("cell") for c, v in
                          (with_credit.get("candidates") or {}).items()}
            cells_stripped = {c: v.get("cell") for c, v in
                              (stripped.get("candidates") or {}).items()}
            credited_mass = float(
                ((cells_with.get(credited) or {}).get("success")) or 0.0)
            passed = stable and credited_mass > 0.0
            self._result(
                "A9", passed,
                (f"credit on the still-dispatchable {credited} changes the "
                 f"DTS choice at seed {seed}: "
                 f"{with_credit.get('chosen')} -> "
                 f"{stripped.get('chosen')} (credited cell alpha="
                 f"{(cells_with.get(credited) or {}).get('alpha')}); "
                 f"stripped replay stable"
                 if passed else
                 f"credit did not move the choice: credited_cell_success="
                 f"{credited_mass} stable={stable} "
                 f"with={with_credit.get('chosen')} "
                 f"stripped={stripped.get('chosen')}"),
                family=family, credited=credited, control=control,
                seed=seed, credited_mass=credited_mass, stable=stable,
                with_credit=with_credit.get("chosen"),
                stripped=stripped.get("chosen"),
                cells={"with": cells_with, "stripped": cells_stripped})
        except Exception as exc:  # noqa: BLE001 — the report is the truth
            self._result("A9", False,
                         f"credited-dispatch scenario failed: "
                         f"{type(exc).__name__}: {exc}")

    def _a10(self) -> None:
        import oracle_cadence  # noqa: PLC0415
        from rlvr import ledger as rl, reward  # noqa: PLC0415
        old = os.getcwd()
        try:
            os.chdir(self.ws)
            cadence = oracle_cadence.run_cadence(self.ws)
        finally:
            os.chdir(old)
        status = _load_json(self.ws / "runs" / "oracle-status.json")
        cases = status.get("cases") or {}
        statuses = [str((c or {}).get("status") or "")
                    for c in cases.values() if isinstance(c, dict)]
        decisive = [s for s in statuses if s in ("pass", "fail")]
        signal = None
        first = next((r for r in self.rounds if r.get("claim")), {})
        if first.get("claim"):
            reward.emit_unified_rows(
                self.ws, str(first["claim"]),
                "PROVEN" if first.get("kind") == "success" else "NEGATIVE",
                lessons_before=set())
            row = rl.fold(self.ws, f"task/{first['claim']}") or {}
            signal = next((s for s in row.get("signals") or []
                           if s.get("type") == "oracle_verdict"), None)
        verdict_word = reward._oracle_verdict(self.ws)
        passed = (cadence.get("fired") is True and cadence.get("ran") is True
                  and bool(decisive) and signal is not None
                  and signal.get("value") == verdict_word)
        self._result(
            "A10", passed,
            (f"cadence ran: {len(decisive)} decisive case status(es), "
             f"oracle_verdict={verdict_word!r} carried by the settlement "
             f"signal" if passed else
             f"oracle cadence did not produce a verdict: "
             f"fired={cadence.get('fired')} ran={cadence.get('ran')} "
             f"reason={cadence.get('reason')!r} statuses={statuses[:6]} "
             f"signal={signal}"),
            cadence={k: cadence.get(k) for k in
                     ("fired", "ran", "reason")},
            statuses=statuses[:8], oracle_verdict=verdict_word,
            signal=signal)

    def _production_score_workspace_callers(self) -> list[str]:
        calls = []
        for base in (ROOT / "scripts", ROOT / "hooks"):
            for path in sorted(base.rglob("*.py")):
                if path.name == "verdict_scorer.py":
                    continue
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                except (OSError, SyntaxError):
                    continue
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    fn = node.func
                    name = (fn.id if isinstance(fn, ast.Name)
                            else fn.attr if isinstance(fn, ast.Attribute)
                            else "")
                    if name == "score_workspace":
                        calls.append(str(path.relative_to(ROOT)))
        return sorted(set(calls))

    def _completion_hook(self):
        import importlib.util  # noqa: PLC0415
        path = ROOT / "hooks" / "completion_gate.py"
        spec = importlib.util.spec_from_file_location(
            "closure_bench_completion_gate", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["closure_bench_completion_gate"] = mod
        spec.loader.exec_module(mod)
        return mod

    def _a11(self) -> None:
        import decide_face  # noqa: PLC0415
        import completion_gate as judge_mod  # noqa: PLC0415 (scripts)
        from rlvr import ledger as rl, reward  # noqa: PLC0415
        callers = self._production_score_workspace_callers()
        rc_decide = decide_face.decide_once(self.ws, seed=self.seed)
        hook_mod = self._completion_hook()
        hook_rc, hook_out, _ = _run_hook(
            lambda: hook_mod.process_event({"cwd": str(self.ws),
                                            "hook_event_name": "Stop"}),
            {"cwd": str(self.ws)})
        verdict_path = self.ws / "evidence" / "verdict.json"
        verdict = _load_json(verdict_path)
        verdict_ok = (verdict.get("_meta", {}).get("source")
                      == "verdict-scorer")
        oracle = _load_yaml(self.ws / "task-oracle.yaml")
        oracle["workspace_path"] = str(self.ws)
        judge_rc, judge_reason = judge_mod.judge(oracle)
        # judge visibility: the judge is invoked on the delivered
        # workspace (same seed/state), so a wired delivery face can hand
        # it the verdict; the direct verdict read itself is the delivery
        # card's contract and is recorded as sub-evidence here.
        judge_sees = verdict_path.is_file() and judge_rc == 0
        first = next((r for r in self.rounds if r.get("claim")), {})
        claim = str(first.get("claim") or "C-004")
        status = "PROVEN" if first.get("kind") == "success" else "NEGATIVE"
        reward.emit_unified_rows(self.ws, claim, status,
                                 lessons_before=set())
        row = rl.fold(self.ws, f"task/{claim}") or {}
        oracle_signal = next((s for s in row.get("signals") or []
                              if s.get("type") == "oracle_verdict"), None)
        passed = bool(callers) and verdict_ok and judge_sees \
            and oracle_signal is not None \
            and oracle_signal.get("value") == "pass"
        self._result(
            "A11", passed,
            (f"production score_workspace caller(s) {callers}; verdict.json "
             f"v11 written; judge rc=0 on the delivered workspace; rollout "
             f"oracle_verdict=pass" if passed else
             f"delivery wiring missing: production callers={callers} "
             f"verdict_written={verdict_path.is_file()} "
             f"verdict_v11={verdict_ok} judge_rc={judge_rc} "
             f"judge_sees={judge_sees} decide_rc={rc_decide} "
             f"hook_rc={hook_rc} rollout_signal={oracle_signal}"),
            callers=callers, verdict_written=verdict_path.is_file(),
            verdict_v11=verdict_ok, judge_sees=judge_sees,
            decide_rc=rc_decide, hook_rc=hook_rc,
            hook_out=hook_out[-600:],
            judge={"rc": judge_rc, "reason": judge_reason},
            judge_visibility="judge invoked on the delivered workspace "
                             "(rc 0); the v11 verdict consumes through "
                             "the delivery card's seam",
            rollout_signal=oracle_signal)

    def _a12(self) -> None:
        try:
            partial = self._from_snapshot(self.root / "stalled")
            import decide_face  # noqa: PLC0415
            import claims_store  # noqa: PLC0415
            import yaml  # noqa: PLC0415
            reg = yaml.safe_load(
                (partial.ws / "claim-register.yaml")
                .read_text(encoding="utf-8")) or {}
            claim = next((str(c.get("id")) for c in reg.get("claims") or []
                          if str(c.get("status") or "").upper() == "OPEN"), "")
            if not claim:
                raise RuntimeError("no OPEN claim in the snapshot")
            # the production dispatch transaction; the subagent never
            # returns, so the step is never settled and no completion,
            # fact or verdict is written.
            begin = claims_store.begin_dispatch(
                partial.ws, claim, actor="closure-bench", tier=1,
                prompt="closure-bench stalled dispatch",
                method_family="static-decompile",
                branch_budget={"wall_s": 600, "retries": 1})
            commit = claims_store.commit_dispatch(partial.ws, claim)
            claims_store.apply(partial.ws, claim, "settle_deferred",
                               actor="closure-bench")
            rc_decide = decide_face.decide_once(partial.ws,
                                                seed=partial.seed)
            hook_mod = partial._completion_hook()
            hook_rc, hook_out, _ = _run_hook(
                lambda: hook_mod.process_event({"cwd": str(partial.ws),
                                                "hook_event_name": "Stop"}),
                {"cwd": str(partial.ws)})
            verdict_path = partial.ws / "evidence" / "verdict.json"
            verdict = _load_json(verdict_path)
            analysis = verdict.get("analysis_verdict") or {}
            partial_marker = ("partial" in json.dumps(verdict).lower()
                              or bool(analysis.get("degraded"))
                              or bool(analysis.get("unresolved")))
            terminal = _load_json(partial.ws / "runs" /
                                  "production-terminal.json")
            loud = (partial_marker
                    or "partial" in json.dumps(terminal).lower()
                    or partial._loud_terminal_event(partial.ws, claim))
            passed = verdict_path.is_file() and partial_marker and loud
            self._result(
                "A12", passed,
                ("the stalled queue ends in a partial-delivery verdict plus "
                 "a loud terminal state" if passed else
                 f"stalled queue ends silently: verdict_written="
                 f"{verdict_path.is_file()} partial_marker={partial_marker} "
                 f"loud={loud} hook_rc={hook_rc}"),
                claim=claim, begin_ok=begin.ok, commit_ok=commit.ok,
                decide_rc=rc_decide, hook_rc=hook_rc,
                hook_out=hook_out[-400:],
                verdict_written=verdict_path.is_file(),
                partial_marker=partial_marker,
                terminal={k: terminal.get(k) for k in ("schema", "status",
                                                       "reason")},
                loud=loud)
        except Exception as exc:  # noqa: BLE001 — the report is the truth
            self._result("A12", False,
                         f"stalled-queue scenario failed: "
                         f"{type(exc).__name__}: {exc}")

    def _loud_terminal_event(self, ws: Path, claim: str) -> bool:
        logs = ws / "runs" / "logs"
        if not logs.is_dir():
            return False
        for path in sorted(logs.glob("kunglao-*.jsonl")):
            try:
                text = path.read_text(encoding="utf-8",
                                      errors="replace").lower()
            except OSError:
                continue
            if "partial" in text and claim.lower() in text:
                return True
        return False

    def _a13(self) -> None:
        import hook_activation  # noqa: PLC0415
        import event_loop  # noqa: PLC0415
        guard = self.root / "guards"
        guard.mkdir(parents=True, exist_ok=True)
        expired = "2026-01-01T00:00:00Z"
        hook_activation.write_state(guard, {
            "active_hooks": ["dispatch_gate", "worker_budget"],
            "paused_hooks": [], "expires_at": expired})
        before = (guard / ".hook_state.json").read_bytes()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            active = hook_activation.is_active_strict(guard, "dispatch_gate")
        after = (guard / ".hook_state.json").read_bytes()
        marker = _load_json(guard / "runs" / ".hook-slept.json")
        expiry_ok = (active is False and marker.get("expired_at") == expired
                     and "WARNING" in err.getvalue() and before == after)
        hook_activation.renew(guard)
        renewed = _load_json(guard / ".hook_state.json").get("expires_at")
        renew_ok = renewed not in (None, expired)
        # one-shot deadline wake: arm -> due -> fire -> consumed once
        wake_ws = self.root / "wake"
        wake_ws.mkdir(parents=True, exist_ok=True)
        event_loop.dispatch_deadline_arm(wake_ws, "roll-1",
                                         deadline_ts=expired)
        due_before = event_loop.timer_wake_due(wake_ws)
        event_loop._fire_due_timer(wake_ws)
        due_after = event_loop.timer_wake_due(wake_ws)
        fired = (wake_ws / "runs" / "rollout-timer-wake.json.fired").is_file()
        events = [e.get("kind") for e in event_loop.iter_pending(wake_ws)]
        wake_ok = (due_before is not None and due_after is None and fired
                   and "worker.reap-window" in events)
        # the production dispatch deadline (captured per round): the
        # loop-relevant payload only — the cron-era contract fields are
        # gone (#1235)
        contract = {}
        for r in self.rounds:
            wake_map = r.get("wake") or {}
            for value in wake_map.values():
                if isinstance(value, dict) and value.get("deadline_ts"):
                    contract = value
                    break
            if contract:
                break
        contract_ok = bool(contract) and bool(contract.get("deadline_ts")) \
            and bool(contract.get("rollout_id")) \
            and "cron" not in contract and "prompt" not in contract \
            and "may_start_rollout" not in contract
        # byte-identical replay of the deterministic decision core
        replay_ok, digest_a, digest_b = self._decision_replay()
        passed = expiry_ok and renew_ok and wake_ok and contract_ok \
            and replay_ok
        self._result(
            "A13", passed,
            (f"expiry loud={expiry_ok}, explicit renew={renew_ok}, "
             f"one-shot wake={wake_ok}, contract={contract_ok}, decision "
             f"replay byte-identical={replay_ok}" if passed else
             f"guard failure: expiry_loud={expiry_ok} renew_ok={renew_ok} "
             f"one_shot_wake={wake_ok} wake_contract={contract_ok} "
             f"replay_identical={replay_ok} "
             f"(digest {digest_a[:16]} vs {digest_b[:16]})"),
            expiry_ok=expiry_ok, renew_ok=renew_ok, wake_ok=wake_ok,
            contract_ok=contract_ok, replay_ok=replay_ok,
            digest_a=digest_a[:16], digest_b=digest_b[:16])

    def _decision_replay(self) -> tuple[bool, str, str]:
        """Replay the deterministic decision core from two identical
        post-bootstrap snapshots (DTS claim + family + selection receipt);
        decision ids and timestamps are normalized out."""
        import decide_face  # noqa: PLC0415
        digests = []
        for tag in ("a", "b"):
            clone = self._from_snapshot(self.root / f"replay-{tag}")
            rc = decide_face.decide_once(clone.ws, seed=clone.seed)
            pending = _newest_pending(clone.ws)
            context = pending.get("decision_context") or {}
            payload = {"rc": rc, "claim": pending.get("claim"),
                       "family": pending.get("family"),
                       "signature": pending.get("signature"),
                       "selection": context.get("selection")}
            normalized = clone._norm_value(payload)
            digests.append(hashlib.sha256(json.dumps(
                normalized, sort_keys=True,
                ensure_ascii=False).encode("utf-8")).hexdigest())
        return (digests[0] == digests[1], digests[0], digests[1])

    def _digest(self, bench) -> str:
        from rlvr import ledger as rl, q_cells  # noqa: PLC0415
        qrows = []
        for r in q_cells.JSONLQStore(bench.ws).observations():
            if r.get("source") in ("dispatch", "settlement",
                                   "credit-amendment"):
                qrows.append({k: r.get(k) for k in
                              ("source", "claim", "method_family", "arm_key",
                               "credit", "confidence_band", "recipe_source",
                               "tier")})
        lrows = []
        for row in rl.settled(bench.ws):
            st = row.get("settlement") or {}
            lrows.append({"kind": row.get("kind"),
                          "anchor": row.get("anchor"),
                          "band": st.get("band"),
                          "rule": st.get("rule_id"),
                          "reward": st.get("reward"),
                          "credit_units": st.get("credit_units")})
        payload = {
            "rounds": [{k: r.get(k) for k in
                        ("round", "kind", "claim", "family", "decide_rc",
                         "rc_post", "rc_close")} for r in bench.rounds],
            "qrows": bench._norm_value(qrows),
            "lrows": bench._norm_value(lrows),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True,
                       ensure_ascii=False).encode("utf-8")).hexdigest()

    def _a14(self) -> None:
        """Reward algebra driven with fixture oracle-status.

        End-to-end oracle arrival is asserted by A10/A11; this face pins
        the red/green mapping itself (pass > 0, fail <= 0, never NEUTRAL
        when the oracle answered)."""
        from rlvr import ledger as rl, reward  # noqa: PLC0415
        probe = self.root / "reward-probe"
        (probe / "runs").mkdir(parents=True, exist_ok=True)
        (probe / "task_spec.yaml").write_text(
            "primary_questions:\n- id: pq1\n  question: probe\n",
            encoding="utf-8")
        results = {}
        for word, status in (("pass", "PROVEN"), ("fail", "NEGATIVE")):
            (probe / "claim-register.yaml").write_text(
                f"claims:\n- id: C-900\n  status: {status}\n",
                encoding="utf-8")
            (probe / "runs" / "oracle-status.json").write_text(
                json.dumps({"schema": "oracle-status/1",
                            "cases": {"c": {"status": word}},
                            "counts": {"red": int(word == "fail"),
                                       "green": int(word == "pass"),
                                       "pending": 0}}),
                encoding="utf-8")
            for name in ("settlement.jsonl", ".settlement.lock"):
                (probe / "runs" / name).unlink(missing_ok=True)
            reward.emit_unified_rows(probe, "C-900", status,
                                     lessons_before=set())
            reward.settle_workspace(probe)
            row = rl.fold(probe, "task/C-900") or {}
            st = row.get("settlement") or {}
            results[word] = {"reward": st.get("reward"),
                             "band": st.get("band"),
                             "rule": st.get("rule_id")}
        pass_r = results["pass"]["reward"]
        fail_r = results["fail"]["reward"]
        passed = (isinstance(pass_r, (int, float)) and float(pass_r) > 0.0
                  and isinstance(fail_r, (int, float))
                  and float(fail_r) <= 0.0
                  and results["pass"].get("band") == "SETTLED_GREEN"
                  and results["fail"].get("band") == "SETTLED_RED")
        self._result(
            "A14", passed,
            (f"task reward aligned: pass={results['pass']} "
             f"fail={results['fail']}" if passed else
             f"task reward misaligned/NEUTRAL: {results}"),
            results=results,
            source="fixture oracle-status (reward algebra; end-to-end "
                   "arrival is A10/A11)")
