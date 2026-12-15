# -*- coding: utf-8 -*-
"""tests/_closure_bench_seams_b.py — rc6 closure-bench seam assertions
A20-A25 (K8, K11, K20, K21, K25, K26).

  A20  K8  A1/signed-step credit rows drive event-loop policy
           observation; legacy ladder rows do not.
  A21  K11 the worker dispatch receives the pending decision's brief via
           PreToolUse updatedInput; verifier-role dispatches get no
           brief and leave the pending decision unconsumed.
  A22  K20 the dispatch row carries the sampled route
           (context_recipe/verification_mode) + propensities + recipe
           arm; settled credit folds the sampled route arm.
  A23  K21 skill arm draw + propensity + settlement attribution; a
           failed skill reuse demotes; an unreproduced step banks no
           mass.
  A24  K25 the stop face flushes late facts/*.md into facts/_INDEX.md
           (idempotent; malformed fact fails open loud).
  A25  K26 unchanged state reuses the pending chain decision (same
           decision_id, no supersede, one chain_decision row); changed
           state mints a new decision superseding the old.

Each case is pinned to fail on the pre-fix (dev 53a13b8c) semantics.
"""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

from _closure_bench_core import _load_json, _newest_pending, _run_hook
from _closure_bench_seams_base import SeamAssertionBase


class SeamAssertionMixinB(SeamAssertionBase):
    # -- A20 (K8): A1/signed credit -> policy; ladder excluded ------
    def _a20(self) -> None:
        try:
            import event_loop  # noqa: PLC0415
            from rlvr import q_cells as qc  # noqa: PLC0415
            b = self._seam_clone("rc6-a20")
            _, claim, family, _ = self._seam_decide(b)
            if not claim:
                self._result("A20", False, "no pending decision")
                return
            admit = self._seam_admit(b, b._envelope(claim, family, 1))
            if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0:
                self._result("A20", False, f"admission failed: {admit}")
                return
            accepted = admit.get("updated_input") or \
                b._envelope(claim, family, 1)["tool_input"]
            res = b._scripted_executor(claim, family, "success", 1,
                                       accepted_input=accepted)
            if (res.get("transition") or {}).get("to") != "PROVEN":
                self._result("A20", False,
                             f"scripted round did not prove: {res}")
                return
            ev_doc = _load_json(b.ws / "runs" / ".event-loop.json")
            events = list(ev_doc.get("events") or [])
            state = event_loop.LoopState(b.ws)
            observed = []
            for event in events:
                obs = state.update(event)
                if obs is not None:
                    observed.append((event, obs))
            obs_kinds = []
            for event, obs in observed:
                if event.get("kind") in ("settle.appended",
                                         "settle.amended"):
                    row = (event.get("detail") or {}).get("row") or {}
                    obs_kinds.append((str(row.get("credit_kind") or ""),
                                      float(row.get("credit") or 0.0),
                                      obs))
            signed = [k for k in obs_kinds if k[0] == "signed_step"]
            a1 = [k for k in obs_kinds if k[0] == "a1_reward"]
            policy = event_loop.ThompsonPolicy(seed=self.seed)
            for _event, obs in observed:
                policy.observe(*obs)
            moved = (any(v != 1.0 for v in policy.alpha.values())
                     or any(v != 1.0 for v in policy.beta.values()))
            legacy_out = qc.observe_settlement(
                b.ws, claim, 1.0, reason="closure-bench-legacy-probe")
            ev_doc2 = _load_json(b.ws / "runs" / ".event-loop.json")
            legacy_events = [
                e for e in (ev_doc2.get("events") or [])
                if e.get("kind") == "settle.appended"
                and ((e.get("detail") or {}).get("row") or {}).get(
                    "reason") == "closure-bench-legacy-probe"]
            legacy_row = (
                ((legacy_events[0].get("detail") or {}).get("row") or {})
                if legacy_events else {})
            legacy_obs = (
                event_loop._observation_of(legacy_events[0].get("kind", ""),
                                           legacy_events[0].get("detail")
                                           or {})
                if legacy_events else ("missing",))
            legacy_state = event_loop.LoopState(b.ws)
            legacy_update = (legacy_state.update(legacy_events[0])
                             if legacy_events else None)
            its_legacy = (
                bool(legacy_events) and legacy_row.get("credit") == 1.0
                and not legacy_row.get("credit_kind")
                and str(legacy_row.get("source") or "") != "a1")
            passed = (bool(signed) and bool(a1)
                      and bool(legacy_out.get("appended"))
                      and its_legacy and legacy_obs is None
                      and legacy_update is None
                      and moved and policy.observations > 0)
            self._result(
                "A20", passed,
                (f"policy observed {len(observed)} credit events "
                 f"(signed_step={len(signed)}, a1_reward={len(a1)}); the "
                 f"legacy ladder row is excluded" if passed else
                 f"policy-observation seam failed: observed={len(observed)} "
                 f"signed={len(signed)} a1={len(a1)} moved={moved} "
                 f"legacy_event={its_legacy} legacy_obs={legacy_obs!r} "
                 f"legacy_update={legacy_update!r}"),
                observed=len(observed),
                signed_step_rows=len(signed), a1_rows=len(a1),
                policy_observations=policy.observations, moved=moved,
                legacy_event=its_legacy, legacy_observation=legacy_obs,
                legacy_row_source=legacy_row.get("source"),
                legacy_row_credit_kind=legacy_row.get("credit_kind"))
        except Exception as exc:  # noqa: BLE001
            self._result("A20", False,
                         f"K8 policy-observation seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A21 (K11): worker brief via updatedInput; verifier control --
    def _a21(self) -> None:
        try:
            b = self._seam_clone("rc6-a21-worker")
            _, claim, family, pend = self._seam_decide(b)
            if not claim:
                self._result("A21", False, "no pending decision")
                return
            payload = b._envelope(claim, family, 1)
            admit = self._seam_admit(b, payload)
            updated = admit.get("updated_input") or {}
            prompt = str(updated.get("prompt") or "")
            block = {}
            brief_ok = False
            if "KUNGLAO_DISPATCH_CONTEXT" in prompt and "```json" in prompt:
                start = prompt.index("```json") + len("```json")
                end = prompt.index("```", start)
                try:
                    block = json.loads(prompt[start:end])
                    sig = block.get("signal_binding") or {}
                    brief_ok = (
                        block.get("claim_id") == claim
                        and sig.get("schema") == "prompt-binding/1"
                        and str((sig.get("prompt_fields") or {}).get(
                            "family") or "") == family)
                except ValueError:
                    block = {}
            doc_p = b.ws / "runs" / ".chain-decisions" / f"pending-{claim}.json"
            consumed = str(_load_json(doc_p).get("consumed_by") or "")
            worker_ok = (
                admit.get("wb_rc") == 0 and admit.get("dg_rc") == 0
                and bool(updated) and prompt.startswith(
                    payload["tool_input"]["prompt"])
                and brief_ok and bool(consumed))

            bv = self._seam_clone("rc6-a21-verifier")
            _, vclaim, _vfamily, _vpend = self._seam_decide(bv)
            vpayload = self._seam_verifier_payload(bv, vclaim)
            import worker_budget_sinks  # noqa: PLC0415
            vrc, vout, verr = _run_hook(
                lambda: worker_budget_sinks.pre_check(vpayload,
                                                      bv._paths()),
                vpayload)
            vdoc_p = (bv.ws / "runs" / ".chain-decisions"
                      / f"pending-{vclaim}.json")
            vdoc = _load_json(vdoc_p) if vdoc_p.is_file() else {}
            verifier_ok = (
                vrc == 0 and "updatedInput" not in vout
                and not vdoc.get("consumed_by")
                and not vdoc.get("stale"))
            passed = worker_ok and verifier_ok
            self._result(
                "A21", passed,
                (f"worker dispatch received the brief via updatedInput "
                 f"(claim {claim}, pending consumed by {consumed}); "
                 f"verifier dispatch got no brief and left pending "
                 f"unconsumed" if passed else
                 f"worker-brief seam failed: worker_ok={worker_ok} "
                 f"admit={ {k: admit.get(k) for k in ('wb_rc', 'dg_rc')} } "
                 f"updated={bool(updated)} left={brief_ok} consumed="
                 f"{consumed!r} verifier_ok={verifier_ok} vrc={vrc} "
                 f"verr={str(verr)[:300]} vdoc={vdoc.get('claim')!r}/"
                 f"{vdoc.get('consumed_by')!r}"),
                claim=claim, worker_consumed_by=consumed,
                updated_input=bool(updated), brief_parsed=brief_ok,
                verifier_rc=vrc,
                verifier_updated="updatedInput" in vout,
                verifier_consumed_by=vdoc.get("consumed_by"),
                verifier_stale=vdoc.get("stale"))
        except Exception as exc:  # noqa: BLE001
            self._result("A21", False,
                         f"K11 worker-brief seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A22 (K20): route arms draw + dispatch row + fold -----------
    def _a22(self) -> None:
        try:
            import yaml  # noqa: PLC0415
            from rlvr import route_arms  # noqa: PLC0415
            b = self._seam_clone("rc6-a22")
            _, claim, family, pend = self._seam_decide(b)
            if not claim:
                self._result("A22", False, "no pending decision")
                return
            route = pend.get("route_arms") or {}
            expected = route_arms.sample_route(
                b.ws, family, claim=claim, seed=b.seed)
            route_ok = (
                isinstance(route, dict)
                and route.get("context_recipe") in
                route_arms.CONTEXT_RECIPE_ARMS
                and route.get("verification_mode") in
                route_arms.VERIFICATION_ARMS
                and 0.0 < float(route.get("context_recipe_propensity")
                                or 0.0) <= 1.0
                and 0.0 < float(route.get("verification_propensity")
                                or 0.0) <= 1.0
                and bool(route.get("recipe_id"))
                and expected == route)
            plan = yaml.safe_load(
                (b.ws / str(pend.get("chain_plan_file") or "")).read_text(
                    encoding="utf-8")) if pend.get("chain_plan_file") else {}
            env = ((plan.get("actions") or [{}])[0] or {}).get(
                "envelope") or {}
            env_ok = (
                env.get("context_recipe") == route.get("context_recipe")
                and env.get("verification_mode")
                == route.get("verification_mode")
                and env.get("context_recipe_propensity")
                == route.get("context_recipe_propensity")
                and env.get("verification_propensity")
                == route.get("verification_propensity")
                and env.get("recipe_id") == route.get("recipe_id")
                and env.get("agent") == "kunglao-worker")
            payload = self._seam_plan_payload(b, pend, 1)
            admit = self._seam_admit(b, payload)
            if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0:
                self._result("A22", False,
                             f"dispatch admission failed: {admit}")
                return
            accepted = admit.get("updated_input") or payload["tool_input"]
            res = b._scripted_executor(claim, family, "success", 1,
                                       accepted_input=accepted)
            obs = res.get("observation") or {}
            arm_parts = str(obs.get("arm_key") or "").split("|")
            row_ok = (
                str(obs.get("agent") or "") == "kunglao-worker"
                and len(arm_parts) >= 4
                and arm_parts[1] == route.get("context_recipe")
                and arm_parts[2] == route.get("verification_mode")
                and abs(float(obs.get("context_recipe_propensity") or 0.0)
                        - float(route.get("context_recipe_propensity") or 0.0))
                < 1e-6
                and abs(float(obs.get("verification_propensity") or 0.0)
                        - float(route.get("verification_propensity") or 0.0))
                < 1e-6
                and obs.get("recipe_id") == route.get("recipe_id")
                and obs.get("recipe_source") == "sampled"
                and abs(float(obs.get("recipe_propensity") or 0.0)
                        - float(route.get("recipe_propensity") or 0.0))
                < 1e-6)
            fold = route_arms.route_fold(b.ws).get(family) or {}
            cr_cell = ((fold.get("context_recipe") or {}).get(
                route.get("context_recipe")) or {})
            vm_cell = ((fold.get("verification_mode") or {}).get(
                route.get("verification_mode")) or {})
            fold_ok = (
                int(cr_cell.get("rows") or 0) >= 1
                and float(cr_cell.get("success") or 0.0) > 0.0
                and int(vm_cell.get("rows") or 0) >= 1
                and float(vm_cell.get("success") or 0.0) > 0.0)
            transition = res.get("transition") or {}
            passed = (route_ok and env_ok and row_ok and fold_ok
                      and transition.get("to") == "PROVEN")
            self._result(
                "A22", passed,
                (f"route {route.get('context_recipe')}/"
                 f"{route.get('verification_mode')} sampled with "
                 f"propensities, recorded on the dispatch row + chain-plan, "
                 f"and folded on settlement" if passed else
                 f"route-arms seam failed: route_ok={route_ok} "
                 f"env_ok={env_ok} row_ok={row_ok} fold_ok={fold_ok} "
                 f"transition={transition} route={route} row="
                 f"{ {k: obs.get(k) for k in ('agent', 'arm_key', 'context_recipe_propensity', 'verification_propensity', 'recipe_id', 'recipe_propensity', 'recipe_source')} } "
                 f"fold={fold}"),
                claim=claim, family=family,
                route={k: route.get(k) for k in (
                    "context_recipe", "verification_mode",
                    "context_recipe_propensity", "verification_propensity",
                    "recipe_id", "recipe_propensity")},
                dispatch_row={
                    "agent": obs.get("agent"),
                    "arm_key": obs.get("arm_key"),
                    "context_recipe_propensity":
                        obs.get("context_recipe_propensity"),
                    "verification_propensity":
                        obs.get("verification_propensity"),
                    "recipe_id": obs.get("recipe_id"),
                    "recipe_source": obs.get("recipe_source")},
                fold={"context_recipe": cr_cell,
                      "verification_mode": vm_cell})
        except Exception as exc:  # noqa: BLE001
            self._result("A22", False,
                         f"K20 route-arms seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A23 (K21): skill arms, demotion, unreproduced step ---------
    def _seam_make_skill(self, ws: Path, name: str = "probe-skill") -> None:
        d = Path(ws) / ".claude" / "skills" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            "---\n"
            f"name: {name}\n"
            "description: probe skill\n"
            "cue:\n"
            "  check: \"true\"\n"
            "  timeout: 5\n"
            "---\n\n# probe skill\n", encoding="utf-8")

    def _a23(self) -> None:
        try:
            import yaml  # noqa: PLC0415
            from rlvr import q_cells as qc  # noqa: PLC0415
            from rlvr import skill_arms  # noqa: PLC0415
            from rlvr import skill_store as store  # noqa: PLC0415
            skill = "probe-skill"
            use_arm = "use_skill:" + skill

            # (a) success path: sampled skill arm -> brief -> attributed
            b = self._seam_clone("rc6-a23-ok")
            self._seam_make_skill(b.ws, skill)
            seed = next((s for s in range(128)
                         if skill_arms.sample_skill_arm(
                             b.ws, seed=s)["arm"] == use_arm), None)
            if seed is None:
                self._result("A23", False,
                             "no seed sampled the use_skill arm")
                return
            _, claim, family, pend = self._seam_decide(b, seed=seed)
            arm_doc = pend.get("skill_arm") or {}
            plan = yaml.safe_load(
                (b.ws / str(pend.get("chain_plan_file") or "")).read_text(
                    encoding="utf-8")) if pend.get("chain_plan_file") else {}
            env = ((plan.get("actions") or [{}])[0] or {}).get(
                "envelope") or {}
            payload = self._seam_plan_payload(b, pend, 1)
            admit = self._seam_admit(b, payload)
            accepted = admit.get("updated_input") or payload["tool_input"]
            prompt_u = str((accepted or {}).get("prompt") or "")
            brief_block = {}
            if "KUNGLAO_DISPATCH_CONTEXT" in prompt_u \
                    and "```json" in prompt_u:
                start = prompt_u.index("```json") + len("```json")
                end = prompt_u.index("```", start)
                try:
                    brief_block = json.loads(prompt_u[start:end])
                except ValueError:
                    brief_block = {}
            fields = ((brief_block.get("signal_binding") or {})
                      .get("prompt_fields") or {})
            brief_has = (
                brief_block.get("claim_id") == claim
                and fields.get("skill_arm") == use_arm
                and float(fields.get("skill_arm_propensity") or 0.0) > 0.0)
            store.record_outcome(b.ws, skill, claim=claim,
                                 verdict=store.OUTCOME_PENDING)
            res_ok = b._scripted_executor(claim, family, "success", 1,
                                          accepted_input=accepted)
            rows_ok = store.list_outcomes(b.ws, skill)
            counts_ok = store.outcome_counts(b.ws, skill)
            attributed_ok = any(
                r.get("verdict") == store.OUTCOME_VERIFIED
                and r.get("attributed") is True
                and str(r.get("claim") or "") == claim
                for r in rows_ok)
            signed_rows = [
                r for r in qc.JSONLQStore(b.ws).observations()
                if str(r.get("claim") or "") == claim
                and r.get("credit_kind") == "signed_step"
                and float(r.get("credit") or 0.0) > 0.0]
            draw_ok = (
                arm_doc.get("arm") == use_arm
                and 0.0 < float(arm_doc.get("propensity") or 0.0) <= 1.0
                and env.get("skill_arm") == use_arm
                and brief_has
                and admit.get("wb_rc") == 0
                and admit.get("dg_rc") == 0
                and (res_ok.get("transition") or {}).get("to") == "PROVEN"
                and attributed_ok
                and counts_ok == (1.0, 0.0)
                and bool(signed_rows))

            # (b) failed reuse demotes the active skill
            bf = self._seam_clone("rc6-a23-fail")
            self._seam_make_skill(bf.ws, skill)
            _, fclaim, ffamily, fpend = self._seam_decide(bf, seed=seed)
            fpayload = self._seam_plan_payload(bf, fpend, 1)
            fadmit = self._seam_admit(bf, fpayload)
            faccepted = fadmit.get("updated_input") or \
                fpayload["tool_input"]
            store.record_outcome(bf.ws, skill, claim=fclaim,
                                 verdict=store.OUTCOME_PENDING)
            res_fail = bf._scripted_executor(
                fclaim, ffamily, "failure", 1,
                accepted_input=faccepted)
            active = store.list_active(bf.ws)
            staged = (bf.ws / ".claude" / "skill-staging" / skill
                      / "SKILL.md").is_file()
            tombs = store.tombstones(bf.ws)
            fail_counts = store.outcome_counts(bf.ws, skill)
            fail_rows = store.list_outcomes(bf.ws, skill)
            demote_ok = (
                (res_fail.get("transition") or {}).get("to") == "NEGATIVE"
                and skill not in active and staged
                and any(str(t.get("claim") or "") == fclaim
                        and str(t.get("verdict") or "") in
                        ("failed", "refuted") for t in tombs)
                and fail_counts == (0.0, 1.0)
                and any(r.get("attributed") is True
                        and str(r.get("claim") or "") == fclaim
                        and str(r.get("verdict") or "") in
                        ("failed", "refuted") for r in fail_rows))

            # (c) an unreproduced step banks no mass
            bu = self._seam_clone("rc6-a23-unrepro")
            _, uclaim, ufamily, _ = self._seam_decide(bu)
            upayload = bu._envelope(uclaim, ufamily, 1)
            uadmit, _, urc_post = self._seam_admit_post(bu, upayload)
            if uadmit.get("wb_rc") != 0 or uadmit.get("dg_rc") != 0 \
                    or urc_post != 0:
                raise RuntimeError(f"unrepro dispatch failed: {uadmit}")
            self._seam_write_artifact(bu, uclaim)
            self._seam_write_fact(bu, uclaim, verify_status="pending",
                                  reproduce=None, slug="unrepro")
            self._seam_record_steps(bu, uclaim)
            from datetime import datetime, timezone  # noqa: PLC0415
            from rlvr import step_credit  # noqa: PLC0415
            stamp = str(_load_json(
                bu.ws / "runs" / f"dispatch-launch-{uclaim}.json").get(
                    "ts") or "")
            window = step_credit.evidence_in_window(
                bu.ws, claim=uclaim, since_ts=stamp,
                until=datetime.now(timezone.utc)) if stamp else []
            import round_closure  # noqa: PLC0415
            receipt = round_closure._kernel_faces(
                bu.ws, session_id="kunglao-worker",
                agent_id="") or {}
            unrep_obs = [
                r for r in qc.JSONLQStore(bu.ws).observations()
                if str(r.get("claim") or "") == uclaim
                and r.get("credit_kind") in ("signed_step", "step")
                and float(r.get("credit") or 0.0) != 0.0]
            unrepro_ok = (
                bool(window)
                and receipt.get("step_credit") == 0.0
                and receipt.get("credit_banked") is False
                and not unrep_obs)
            passed = draw_ok and demote_ok and unrepro_ok
            self._result(
                "A23", passed,
                (f"skill arm {use_arm} sampled (propensity "
                 f"{arm_doc.get('propensity')}), attributed on PROVEN "
                 f"settlement, demoted on failed reuse; unreproduced step "
                 f"banked no mass" if passed else
                 f"skill-arm seam failed: draw_ok={draw_ok} "
                 f"demote_ok={demote_ok} unrepro_ok={unrepro_ok} "
                 f"arm={arm_doc.get('arm')!r} brief={brief_has} "
                 f"attributed={attributed_ok} counts={counts_ok} "
                 f"signed_rows={len(signed_rows)} active={active} "
                 f"staged={staged} tombs={tombs} fail_counts={fail_counts} "
                 f"receipt={ {k: receipt.get(k) for k in ('step_credit', 'credit_banked')} }"),
                seed=seed, skill_arm=arm_doc.get("arm"),
                skill_propensity=arm_doc.get("propensity"),
                brief_has_skill=brief_has,
                success_counts=counts_ok,
                signed_step_rows=len(signed_rows),
                demote={"active": active, "staged": staged,
                        "tombstones": len(tombs),
                        "counts": fail_counts},
                unreproduced={
                    "window_items": len(window),
                    "step_credit": receipt.get("step_credit"),
                    "credit_banked": receipt.get("credit_banked"),
                    "nonzero_rows": len(unrep_obs)})
        except Exception as exc:  # noqa: BLE001
            self._result("A23", False,
                         f"K21 skill-arms seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A24 (K25): late-fact index flush at stop -------------------
    def _a24(self) -> None:
        try:
            import round_closure  # noqa: PLC0415
            b = self._seam_clone("rc6-a24")
            facts = b.ws / "facts"
            facts.mkdir(parents=True, exist_ok=True)
            index = facts / "_INDEX.md"
            index.write_text("# _INDEX\nF001 | PROVEN | C-001 | old row\n",
                             encoding="utf-8")
            (facts / "F099-late.md").write_text(
                "---\nid: F099-late\ntype: fact\ntitle: late conclusion\n"
                "status: VERIFIED\nclaim_id: C-004\n---\n\nbody\n",
                encoding="utf-8")
            rc1 = round_closure.main_with_payload(
                {"cwd": str(b.ws), "session_id": "kunglao-worker"})
            text1 = index.read_text(encoding="utf-8")
            flush_ok = (
                rc1 == 0
                and "F001 | PROVEN | C-001 | old row" in text1.splitlines()
                and "F099-late | VERIFIED | C-004 | late conclusion"
                in text1.splitlines())
            rc2 = round_closure.main_with_payload(
                {"cwd": str(b.ws), "session_id": "kunglao-worker"})
            idem = rc2 == 0 and index.read_text(encoding="utf-8") == text1
            (facts / "F060-bad.md").write_text("no frontmatter here\n",
                                               encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc3 = round_closure.main_with_payload(
                    {"cwd": str(b.ws), "session_id": "kunglao-worker"})
            text3 = index.read_text(encoding="utf-8")
            bad_err = err.getvalue()
            bad_ok = (rc3 == 0 and "F060-bad |" not in text3
                      and "F060-bad" in bad_err and "WARN" in bad_err)
            passed = flush_ok and idem and bad_ok
            self._result(
                "A24", passed,
                (f"stop face indexed the late fact (existing row intact), "
                 f"idempotent on re-run, malformed fact failed open loud"
                 if passed else
                 f"late-fact flush seam failed: flush={flush_ok} "
                 f"idempotent={idem} malformed_fail_open={bad_ok} "
                 f"rc={rc1}/{rc2}/{rc3} index={text3!r}"),
                rc=[rc1, rc2, rc3], indexed_late=flush_ok,
                idempotent=idem, malformed_fail_open=bad_ok)
        except Exception as exc:  # noqa: BLE001
            self._result("A24", False,
                         f"K25 late-fact seam failed: "
                         f"{type(exc).__name__}: {exc}")

    # -- A25 (K26): decision reuse on unchanged state ---------------
    def _a25(self) -> None:
        try:
            import decide_face  # noqa: PLC0415
            b = self._seam_clone("rc6-a25")
            rc1 = decide_face.decide_once(b.ws, seed=b.seed)
            pend = _newest_pending(b.ws)
            claim = str(pend.get("claim") or "")
            if not claim:
                self._result("A25", False, "no pending decision")
                return
            pfile = b.ws / "runs" / ".chain-decisions" / f"pending-{claim}.json"
            doc1 = _load_json(pfile)
            rc2 = decide_face.decide_once(b.ws, seed=b.seed)
            doc2 = _load_json(pfile)

            def _rows() -> int:
                total = 0
                for p in (b.ws / "runs" / "logs").glob("kunglao-*.jsonl"):
                    for ln in p.read_text(encoding="utf-8").splitlines():
                        try:
                            row = json.loads(ln)
                        except ValueError:
                            continue
                        if isinstance(row, dict) \
                                and row.get("action") == "chain_decision":
                            total += 1
                return total
            rows_after_two = _rows()
            reuse_ok = (
                rc1 == 0 and rc2 == 0
                and doc1.get("decision_id") == doc2.get("decision_id")
                and not doc2.get("supersedes")
                and rows_after_two == 1)
            (b.ws / "facts" / "F088-new.md").write_text(
                "---\nid: F088-new\ntype: fact\ntitle: new evidence\n"
                "status: PROVEN\nclaim_id: C-004\n---\n\nbody\n",
                encoding="utf-8")
            rc3 = decide_face.decide_once(b.ws, seed=b.seed)
            doc3 = _load_json(pfile)
            rows_after_three = _rows()
            changed_ok = (
                rc3 == 0
                and doc3.get("decision_id") != doc1.get("decision_id")
                and doc3.get("supersedes") == doc1.get("decision_id")
                and rows_after_three == 2)
            passed = reuse_ok and changed_ok
            self._result(
                "A25", passed,
                (f"unchanged state reused decision "
                 f"{doc1.get('decision_id')} (one chain_decision row); "
                 f"changed state minted a new decision superseding it"
                 if passed else
                 f"decision-reuse seam failed: reuse={reuse_ok} "
                 f"changed={changed_ok} ids={doc1.get('decision_id')!r}/"
                 f"{doc2.get('decision_id')!r}/{doc3.get('decision_id')!r} "
                 f"supersedes={doc3.get('supersedes')!r} rows="
                 f"{rows_after_two}/{rows_after_three}"),
                claim=claim,
                first_id=doc1.get("decision_id"),
                second_id=doc2.get("decision_id"),
                third_id=doc3.get("decision_id"),
                supersedes=doc3.get("supersedes"),
                chain_decision_rows=[rows_after_two, rows_after_three])
        except Exception as exc:  # noqa: BLE001
            self._result("A25", False,
                         f"K26 decision-reuse seam failed: "
                         f"{type(exc).__name__}: {exc}")
