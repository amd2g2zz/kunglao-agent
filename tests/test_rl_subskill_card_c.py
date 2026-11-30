#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_rl_subskill_card_c.py — Card C, the learnable rollout
sub-skill.

scripts/rlvr/subskill_store.py (NEW: the per-FAMILY sub-skill store,
schema rollout-subskill/1) plus the additive contract extension of
scripts/rlvr/playbook_distill.py and the runner wiring. The loop being
pinned: each rollout terminal -> ONE frozen-model call (the existing
playbook_distill budget, NOT a second call — the distillation
FREQUENCY restraint is HARD) -> the output array may carry optional
"target" fields ("playbook" default, or "subskill"); the shares are
gated separately (each share addresses ITS OWN store's sections) and
the sub-skill share additionally passes the #1105 minimal admission
funnel (>= MIN_INDEPENDENT_OBSERVATIONS independent settled
observations of the family; a new file only when no file covers the
family — the family grain IS the dedup).

  S1  the sub-skill store: round-trip byte stability, tolerant parse,
      family-name sanitation, line accounting, root switch declared
  S2  budget culling: lowest-evidence-count first, later-position
      tie-break, header kept, always terminates
  S3  the injection face: labeled whole-file block, absent file -> "",
      hostile family -> "", oversized -> skipped with one loud warn
  O   the observation ledger: one row per (family, workspace) —
      independent observations; dedup; per-family count face;
      fail-closed on a hostile family
  F   the admission funnel: below the floor -> every gate-clean op
      HELD (below-admission-floor), store untouched; at the floor ->
      the file is created; an EXISTING file takes modify/retire/add
      adjustments without re-passing the floor; culling applies; the
      floor constant is the SAME fixed constant the #1105 minimal
      funnel uses elsewhere (compose.CARD_MIN_BACKING_ROWS)
  D   the dual-target distill: ONE call total (calls == 1) even with
      both shares in the output; the shares gate against their OWN
      docs (a sub-skill modify addresses a sub-skill-only section);
      pre-C outputs (no target fields) behave exactly as before with
      the sub-skill key purely additive; fail-closed matrix (executor
      fault / parse fault) leaves BOTH stores byte-untouched while the
      terminal observation is still recorded (the terminal was
      settled); the prompt contract advertises the target field;
      the legacy (flag-less) call shape is unchanged
  W   the wiring: the terminal face arms the sub-skill face (env on ->
      observation + both shares land, ONE executor invocation — the
      frequency pin; env off -> zero calls zero observations); the
      injection block appends the sub-skill section additively under
      the SAME switch and stays byte-identical when no sub-skill file
      exists; the version read face for the display consumers

stdlib + pytest only (house eval-script rule).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import family_playbook as fpb  # noqa: E402
from rlvr import playbook_distill as pd  # noqa: E402
from rlvr import subskill_store as ss  # noqa: E402

import eval_loop_runner as lr  # noqa: E402

FAMILY = "tf-hardwall-beacon"


@pytest.fixture(autouse=True)
def _store_env(monkeypatch, tmp_path):
    """Isolated playbook + sub-skill roots, injection OFF (tests opt IN
    explicitly)."""
    monkeypatch.setenv("KUNGLAO_PLAYBOOK_ROOT", str(tmp_path / "pbooks"))
    monkeypatch.setenv(ss.ENV_SUBSKILL_ROOT, str(tmp_path / "subs"))
    monkeypatch.delenv(lr.ENV_PLAYBOOK, raising=False)


def _seed_ws(tmp: Path) -> Path:
    """A minimal terminal workspace: one fact + one probe reading."""
    (tmp / "facts").mkdir(parents=True, exist_ok=True)
    (tmp / "evidence").mkdir(parents=True, exist_ok=True)
    (tmp / "facts" / "F001-headless-cgevent.md").write_text(
        "F001 the hardwall beacon fires before the KDF loop\n",
        encoding="utf-8")
    (tmp / "evidence" / "probe-001.json").write_text(
        json.dumps({"schema": "kunglao-probe-reading/1", "scalar": 0.5}),
        encoding="utf-8")
    return tmp


def _stub_executor(prompts: list[str], patch=None):
    def _exec(prompt: str) -> str:
        prompts.append(prompt)
        if isinstance(patch, str):
            return patch
        return json.dumps(patch if patch is not None else _BOTH_PATCH)
    return _exec


_ADD_PB = {"op": "add", "section": "when the beacon pre-fires",
           "text": "read the beacon latch before arming the KDF arm",
           "evidence_refs": ["facts/F001-headless-cgevent.md"]}

_ADD_SS = {"op": "add", "section": "when arming the KDF arm",
           "text": "check the beacon state first — it pre-fires on "
                   "headless launches",
           "evidence_refs": ["facts/F001-headless-cgevent.md"],
           "target": "subskill"}

_BOTH_PATCH = [_ADD_PB, _ADD_SS]


# ---- S1: the sub-skill store schema -----------------------------------------
class TestStoreSchema:
    def test_round_trip_is_byte_stable_and_canonical(self):
        doc = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                             entries=(
                                 ss.PlaybookEntry(
                                     situation="when arming the KDF arm",
                                     lines=("check the beacon state first",),
                                     evidence=("facts/F001.md",)),
                                 ss.PlaybookEntry(
                                     situation="when the latch is hot",
                                     lines=("cool the latch", "then arm"),
                                     evidence=("facts/F002.md",
                                               "evidence/probe-1.json")),
                             ))
        first = ss.serialize(doc)
        assert first.startswith(f"# subskill: {FAMILY}\n")
        assert ss.SCHEMA_COMMENT.split()[1].rstrip(";") == \
            "kunglao-rollout-subskill/1"
        second = ss.serialize(ss.parse(first, family=FAMILY))
        assert second == first
        third = ss.serialize(ss.parse(second, family=FAMILY))
        assert third == second

    def test_tolerant_parse_drops_noise_keeps_entries(self):
        text = ("preamble line\n\n"
                "<!-- stray comment -->\n\n"
                f"# subskill: {FAMILY}\n"
                f"{ss.SCHEMA_COMMENT}\n"
                "\n"
                "### when arming\n"
                "check the beacon\n"
                "\n"
                "### empty tail\n")
        doc = ss.parse(text, family=FAMILY)
        assert [e.situation for e in doc.entries] == \
            ["when arming", "empty tail"]
        assert doc.entries[0].lines == ("check the beacon",)
        assert doc.entries[0].evidence == ()

    def test_entry_line_accounting(self):
        entry = ss.PlaybookEntry(situation="s", lines=("l1", "l2"),
                                 evidence=("e1",))
        assert ss.entry_line_count(entry) == 4  # heading + 2 + evidence

    def test_hostile_family_has_no_store_path(self):
        assert ss.subskill_path("../evil") is None
        assert ss.subskill_path("") is None
        assert ss.subskill_path("   ") is None
        path = ss.subskill_path("ok-name_1.2")
        assert path is not None and path.name == "ok-name_1.2.md"

    def test_call_time_root_resolution(self, tmp_path):
        assert ss.subskill_root() == Path(tmp_path / "subs")

    def test_registry_declares_the_root_switch(self):
        import runtime_switches  # noqa: PLC0415
        assert ss.ENV_SUBSKILL_ROOT in runtime_switches.SWITCHES


# ---- S2: budget culling ------------------------------------------------------
class TestBudgetCulling:
    def test_culls_lowest_evidence_first_later_position_tie_break(self):
        entries = (
            ss.PlaybookEntry("s-rich", ("rich line",),
                             ("e1", "e2", "e3")),
            ss.PlaybookEntry("s-early", ("early line",), ("e1",)),
            ss.PlaybookEntry("s-late", ("late line",), ("e1",)),
        )
        doc = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                             entries=entries)
        fitted, culled = ss.fit_budget(doc, budget=10)
        assert culled == 1
        assert [e.situation for e in fitted.entries] == \
            ["s-rich", "s-early"]

    def test_header_survives_empty_result_terminates(self):
        doc = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                             entries=(ss.PlaybookEntry("s", ("l",),
                                                       ("e",)),))
        fitted, culled = ss.fit_budget(doc, budget=2)
        assert fitted.entries == () and culled == 1
        assert ss.serialize(fitted).startswith(f"# subskill: {FAMILY}\n")


# ---- S3: the injection face --------------------------------------------------
class TestInjectionFace:
    def test_absent_file_empty_block(self):
        assert ss.session_block(FAMILY) == ""

    def test_hostile_family_empty_block(self):
        assert ss.session_block("../evil") == ""

    def test_labeled_whole_file_block(self):
        doc = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                             entries=(ss.PlaybookEntry(
                                 "when arming", ("check beacon",),
                                 ("facts/F001.md",)),))
        ss.save(doc, ss.subskill_path(FAMILY))
        block = ss.session_block(FAMILY)
        assert block.startswith(ss.BLOCK_LABEL)
        assert "### when arming" in block
        assert ss.serialize(doc).rstrip("\n") in block

    def test_oversized_file_skipped_at_injection(self, capsys):
        lines = [f"### s{i}" for i in range(60)]
        text = (f"# subskill: {FAMILY}\n{ss.SCHEMA_COMMENT}\n\n"
                + "\n".join(lines) + "\n")
        path = ss.subskill_path(FAMILY)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        assert ss.session_block(FAMILY) == ""
        cap = capsys.readouterr()
        assert "subskill" in cap.err, "the loud injection-skip warn fired"


# ---- O: the observation ledger ----------------------------------------------
class TestObservationLedger:
    def test_one_row_per_family_workspace_pair(self, tmp_path):
        ws_a, ws_b = tmp_path / "a", tmp_path / "b"
        assert ss.record_observation(FAMILY, ws_a) is True
        assert ss.record_observation(FAMILY, ws_a) is False  # dedup
        assert ss.record_observation(FAMILY, ws_b) is True
        assert ss.observation_count(FAMILY) == 2

    def test_count_is_per_family(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "a")
        ss.record_observation("other-fam", tmp_path / "b")
        assert ss.observation_count(FAMILY) == 1
        assert ss.observation_count("other-fam") == 1

    def test_hostile_family_records_nothing(self, tmp_path):
        assert ss.record_observation("../evil", tmp_path / "a") is False
        assert not ss.observations_path().exists()

    def test_ledger_rows_carry_the_terminal_shape(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "a")
        rows = [json.loads(line) for line in
                ss.observations_path().read_text(encoding="utf-8")
                .splitlines() if line.strip()]
        assert rows == [{"family": FAMILY,
                         "ws": str((tmp_path / "a").resolve()),
                         "ts": rows[0]["ts"]}]
        assert rows[0]["ts"].endswith("Z")


# ---- F: the admission funnel -------------------------------------------------
class TestAdmissionFunnel:
    def test_floor_is_the_1105_fixed_constant(self):
        from rlvr import compose  # noqa: PLC0415
        assert ss.MIN_INDEPENDENT_OBSERVATIONS == \
            compose.CARD_MIN_BACKING_ROWS == 2

    OPS = [{"op": "add", "section": "when arming", "text": "check beacon",
            "evidence_refs": ["facts/F001.md"]}]

    def test_below_floor_every_gate_clean_op_is_held(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "ws1")
        out = ss.apply_admitted(self.OPS, FAMILY)
        assert out["applied"] is False
        assert out["patch"] == []
        assert out["held"] == "below-admission-floor"
        assert out["observations"] == 1
        path = ss.subskill_path(FAMILY)
        assert path is not None and not path.exists()

    def test_at_floor_the_file_is_created(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "ws1")
        ss.record_observation(FAMILY, tmp_path / "ws2")
        out = ss.apply_admitted(self.OPS, FAMILY)
        assert out["applied"] is True
        assert out["held"] == ""
        assert out["observations"] == 2
        doc = ss.load_family(FAMILY)
        assert doc is not None
        assert [e.situation for e in doc.entries] == ["when arming"]

    def test_existing_file_takes_adjustments_without_new_floor(
            self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "ws1")
        ss.record_observation(FAMILY, tmp_path / "ws2")
        ss.apply_admitted(self.OPS, FAMILY)
        # the file already covers the family: a gate-clean modify rides
        # the adjustment door — no NEW observation floor
        out = ss.apply_admitted(
            [{"op": "modify", "section": "when arming",
              "text": "check beacon, then cool the latch",
              "evidence_refs": ["facts/F002.md"]}], FAMILY)
        assert out["applied"] is True
        doc = ss.load_family(FAMILY)
        assert doc.entries[0].lines == \
            ("check beacon, then cool the latch",)
        assert doc.entries[0].evidence == \
            ("facts/F001.md", "facts/F002.md")  # union, old first

    def test_existing_file_add_appends_new_entry(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "ws1")
        ss.record_observation(FAMILY, tmp_path / "ws2")
        ss.apply_admitted(self.OPS, FAMILY)
        out = ss.apply_admitted(
            [{"op": "add", "section": "second entry", "text": "do b",
              "evidence_refs": ["facts/F001.md"]}], FAMILY)
        assert out["applied"] is True
        assert [e.situation for e in ss.load_family(FAMILY).entries] == \
            ["when arming", "second entry"]

    def test_culling_applies_on_admitted_writes(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "ws1")
        ss.record_observation(FAMILY, tmp_path / "ws2")
        ss.apply_admitted(self.OPS, FAMILY)  # creates the file
        out = ss.apply_admitted([{"op": "add", "section": "big",
                                  "text": "\n".join(f"line{i}"
                                                    for i in range(58)),
                                  "evidence_refs": ["facts/F001.md"]}],
                                FAMILY)
        assert out["applied"] is True
        doc = ss.load_family(FAMILY)
        assert ss.line_count(doc) <= ss.SUBSKILL_LINE_BUDGET
        # the big entry lost the eviction race (same evidence count,
        # later position) — the long-survived head entry stays
        assert [e.situation for e in doc.entries] == ["when arming"]

    def test_empty_ops_noop(self, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "ws1")
        ss.record_observation(FAMILY, tmp_path / "ws2")
        assert ss.apply_admitted([], FAMILY)["applied"] is False


# ---- D: the dual-target distill ---------------------------------------------
class TestDualTargetDistill:
    def test_one_call_both_shares_land_each_store(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setattr(pd, "default_executor",
                            _stub_executor(prompts))
        summary = pd.distill(ws, FAMILY, subskill=True)
        assert summary["calls"] == 1
        assert len(prompts) == 1
        assert summary["applied"] is True          # the playbook share
        sub = summary["subskill"]
        assert sub["armed"] is True
        assert sub["applied"] is True
        assert sub["observations"] == 3  # prior1 + prior2 + THIS ws
        assert [e.situation for e in fpb.load_family(FAMILY).entries] \
            == ["when the beacon pre-fires"]
        assert [e.situation for e in ss.load_family(FAMILY).entries] \
            == ["when arming the KDF arm"]
        assert sub["patch"] == [{"op": "add",
                                 "section": "when arming the KDF arm",
                                 "text": _ADD_SS["text"],
                                 "evidence_refs":
                                 ["facts/F001-headless-cgevent.md"]}]

    def test_shares_gate_against_their_own_docs(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        doc = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                             entries=(ss.PlaybookEntry(
                                 "when arming the KDF arm",
                                 ("check beacon",),
                                 ("facts/old.md",)),))
        ss.save(doc, ss.subskill_path(FAMILY))
        monkeypatch.setattr(pd, "default_executor", _stub_executor(
            prompts, [{"op": "modify", "section": "when arming the KDF arm",
                       "text": "check beacon FIRST",
                       "evidence_refs":
                       ["facts/F001-headless-cgevent.md"],
                       "target": "subskill"}]))
        summary = pd.distill(ws, FAMILY, subskill=True)
        sub = summary["subskill"]
        assert sub["applied"] is True
        assert ss.load_family(FAMILY).entries[0].lines == \
            ("check beacon FIRST",)
        assert summary["applied"] is False, "no pb ops -> no pb write"
        assert summary["reason"] == "", "no fault — just no pb share"
        assert sub["patch"][0]["op"] == "modify"

    def test_pre_c_output_additive_key_only(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(
            prompts, [_ADD_PB]))
        summary = pd.distill(ws, FAMILY, subskill=True)
        assert summary["applied"] is True
        assert summary["patch"] == [
            {"op": "add", "section": "when the beacon pre-fires",
             "text": _ADD_PB["text"],
             "evidence_refs": ["facts/F001-headless-cgevent.md"]}]
        assert summary["reason"] == ""
        assert summary["calls"] == 1
        sub = summary["subskill"]
        assert sub["armed"] is True and sub["applied"] is False
        assert sub["patch"] == []
        assert sub["observations"] == 1  # THIS terminal only
        assert fpb.load_family(FAMILY) is not None
        assert ss.load_family(FAMILY) is None

    def test_below_floor_holds_at_the_distill_layer(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(
            prompts, [_ADD_SS]))
        summary = pd.distill(ws, FAMILY, subskill=True)
        sub = summary["subskill"]
        assert sub["held"] == "below-admission-floor"
        assert sub["applied"] is False
        assert sub["observations"] == 1
        assert ss.load_family(FAMILY) is None
        assert summary["applied"] is False and summary["reason"] == ""

    def test_gate_drop_of_case_specific_ss_op(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(
            prompts, [{"op": "add", "section": "case-specific",
                       "text": "the sha256 constant is 0x67452301",
                       "evidence_refs": ["facts/NOSUCH.md"],
                       "target": "subskill"}]))
        summary = pd.distill(ws, FAMILY, subskill=True)
        sub = summary["subskill"]
        assert sub["applied"] is False
        assert sub["dropped"] == 1
        assert sub["held"] == ""
        assert ss.load_family(FAMILY) is None
        assert summary["calls"] == 1

    def test_executor_fault_fail_closed_both_stores(
            self, monkeypatch, tmp_path):
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        pb_path = fpb.playbook_path(FAMILY)
        pb_path.parent.mkdir(parents=True, exist_ok=True)
        pb_path.write_text(f"# playbook: {FAMILY}\n", encoding="utf-8")
        ss_path = ss.subskill_path(FAMILY)
        ss_path.parent.mkdir(parents=True, exist_ok=True)
        ss_path.write_text(f"# subskill: {FAMILY}\n", encoding="utf-8")
        pb_before = pb_path.read_bytes()
        ss_before = ss_path.read_bytes()

        def boom(_prompt: str) -> str:
            raise pd.DistillExecutorError("distill-call rc=1: boom")

        monkeypatch.setattr(pd, "default_executor", boom)
        summary = pd.distill(ws, FAMILY, subskill=True)
        assert summary["calls"] == 1
        assert summary["applied"] is False
        assert summary["patch"] == []
        assert summary["reason"].startswith("executor-fault")
        assert pb_path.read_bytes() == pb_before
        assert ss_path.read_bytes() == ss_before
        # the terminal WAS settled: prior1 + prior2 + THIS ws
        assert ss.observation_count(FAMILY) == 3
        sub = summary["subskill"]
        assert sub["armed"] is True
        assert sub["applied"] is False
        assert sub["held"] == ""
        assert sub["dropped"] == 0

    def test_parse_fault_fail_closed(self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(
            prompts, patch="not json at all"))
        summary = pd.distill(ws, FAMILY, subskill=True)
        assert summary["applied"] is False
        assert summary["reason"].startswith("parse-fault")
        assert ss.load_family(FAMILY) is None
        sub = summary["subskill"]
        assert sub["armed"] is True
        assert sub["held"] == ""
        assert sub["dropped"] == 0

    def test_prompt_contract_advertises_the_target_field(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setattr(pd, "default_executor",
                            _stub_executor(prompts, []))
        pd.distill(ws, FAMILY, subskill=True)
        assert "target" in prompts[0]
        assert "subskill" in prompts[0]
        assert f"'{FAMILY}'" in prompts[0]
        assert "--- facts/F001-headless-cgevent.md ---" in prompts[0]

    def test_legacy_call_shape_unchanged(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(
            prompts, [_ADD_PB]))
        summary = pd.distill(ws, FAMILY)
        assert summary["applied"] is True
        assert "subskill" not in summary
        assert ss.observation_count(FAMILY) == 0


# ---- W: the wiring -----------------------------------------------------------
class TestWiring:
    def test_face_arms_subskill_one_call_both_stores(
            self, monkeypatch, tmp_path, capsys):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setenv(lr.ENV_PLAYBOOK, "1")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(prompts))
        summary = lr.playbook_distill_face(ws, FAMILY)
        assert summary is not None
        assert summary["calls"] == 1
        assert len(prompts) == 1, \
            "the FREQUENCY restraint: ONE call per terminal total"
        assert fpb.load_family(FAMILY) is not None
        assert ss.load_family(FAMILY) is not None
        assert summary["subskill"]["observations"] >= 2
        cap = capsys.readouterr()
        assert cap.out == "", "no stdout pollution"
        assert f"family={FAMILY}" in cap.err

    def test_env_off_zero_calls_zero_observations(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(prompts))
        assert lr.playbook_distill_face(ws, FAMILY) is None
        assert prompts == []
        assert ss.observation_count(FAMILY) == 0

    def test_admitted_write_emits_the_telemetry_row(
            self, monkeypatch, tmp_path):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setenv(lr.ENV_PLAYBOOK, "1")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(prompts))
        summary = lr.playbook_distill_face(ws, FAMILY)
        assert summary["subskill"]["applied"] is True
        rows = [json.loads(line) for line in
                (ws / "runs" / "telemetry.jsonl")
                .read_text(encoding="utf-8").splitlines() if line.strip()]
        hits = [r for r in rows if r.get("schema") == ss.SCHEMA]
        assert len(hits) == 1
        assert hits[0]["family"] == FAMILY
        assert hits[0]["observations"] == 3  # prior1+prior2+this ws
        assert len(hits[0]["version"]) == 12
        # the fingerprint grammar reads THIS row class: schema-only filter
        assert hits[0]["schema"] == "rollout-subskill-distill/1"

    def test_audit_stamp_registered_in_native_schemas(self):
        from rlvr import consolidated_ledger as cl  # noqa: PLC0415
        assert ss.SCHEMA in cl.NATIVE_SCHEMAS["telemetry"]

    def test_audit_row_fail_open(self, monkeypatch, tmp_path, capsys):
        prompts: list[str] = []
        ws = _seed_ws(tmp_path / "ws")
        ss.record_observation(FAMILY, tmp_path / "prior1")
        ss.record_observation(FAMILY, tmp_path / "prior2")
        monkeypatch.setenv(lr.ENV_PLAYBOOK, "1")
        monkeypatch.setattr(pd, "default_executor", _stub_executor(prompts))

        def explode(_ws, _family, _row):
            raise OSError("ledger exploded")

        monkeypatch.setattr("rlvr.consolidated_ledger.append", explode)
        summary = lr.playbook_distill_face(ws, FAMILY)
        assert summary is not None
        assert summary["subskill"]["applied"] is True
        cap = capsys.readouterr()
        assert "_boot WARN (fail-open): subskill_distill_row" in cap.err

    def test_liveness_fingerprint_joins_the_audit_row(self):
        fp_doc = json.loads((ROOT / "devkit" / "liveness_fingerprints.json")
                            .read_text(encoding="utf-8"))
        fps = [fp for fp in fp_doc["fingerprints"]
               if fp["id"] == "subskill-bank-admitted"]
        assert len(fps) == 1
        assert fps[0]["check"]["all_of"]["schema"] == ss.SCHEMA
        assert fps[0]["ledger"] == "runs/telemetry.jsonl"

    def test_injection_additive_section_same_switch(
            self, monkeypatch, tmp_path):
        ss.record_observation(FAMILY, tmp_path / "p1")
        ss.record_observation(FAMILY, tmp_path / "p2")
        ss.apply_admitted([{"op": "add", "section": "when arming",
                            "text": "check beacon",
                            "evidence_refs": ["facts/F001.md"]}], FAMILY)
        monkeypatch.setenv(lr.ENV_PLAYBOOK, "1")
        doc = fpb.PlaybookDoc(family=FAMILY, title=f"# playbook: {FAMILY}",
                              entries=(fpb.PlaybookEntry(
                                  "when beacon", ("read latch",),
                                  ("facts/F001.md",)),))
        fpb.save(doc, fpb.playbook_path(FAMILY))
        block = lr.playbook_injection_block(FAMILY)
        assert block.startswith(fpb.BLOCK_LABEL)
        assert ss.BLOCK_LABEL in block
        assert "### when arming" in block
        assert block.index(fpb.BLOCK_LABEL) < block.index(ss.BLOCK_LABEL)
        assert "### when beacon" in block

    def test_injection_without_subskill_file_is_byte_identical(
            self, monkeypatch, tmp_path):
        monkeypatch.setenv(lr.ENV_PLAYBOOK, "1")
        doc = fpb.PlaybookDoc(family=FAMILY, title=f"# playbook: {FAMILY}",
                              entries=(fpb.PlaybookEntry(
                                  "when beacon", ("read latch",),
                                  ("facts/F001.md",)),))
        fpb.save(doc, fpb.playbook_path(FAMILY))
        block = lr.playbook_injection_block(FAMILY)
        pre_c = fpb.session_block(FAMILY)
        assert block == pre_c

    def test_injection_env_off_empty(self, monkeypatch):
        monkeypatch.delenv(lr.ENV_PLAYBOOK, raising=False)
        assert lr.playbook_injection_block(FAMILY) == ""
        # even with an admitted sub-skill file, the switch stays the ONE
        # gate — the block stays empty
        ss.record_observation(FAMILY, Path("/tmp/ss-c-x1"))
        ss.record_observation(FAMILY, Path("/tmp/ss-c-x2"))
        ss.apply_admitted([{"op": "add", "section": "s", "text": "t",
                            "evidence_refs": ["facts/a.md"]}], FAMILY)
        assert lr.playbook_injection_block(FAMILY) == ""

    def test_version_face_for_b2(self, tmp_path):
        assert ss.version(FAMILY) == ""
        doc = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                             entries=(ss.PlaybookEntry(
                                 "s", ("l",), ("e",)),))
        path = ss.save(doc, ss.subskill_path(FAMILY))
        v1 = ss.version(FAMILY)
        assert len(v1) == 12
        int(v1, 16)  # a hex token
        assert v1 == hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        doc2 = ss.PlaybookDoc(family=FAMILY, title=f"# subskill: {FAMILY}",
                              entries=(ss.PlaybookEntry(
                                  "s2", ("l",), ("e",)),))
        ss.save(doc2, ss.subskill_path(FAMILY))
        assert ss.version(FAMILY) != v1
        ss.save(doc2, ss.subskill_path(FAMILY))
        assert ss.version(FAMILY) == hashlib.sha256(
            ss.subskill_path(FAMILY).read_bytes()).hexdigest()[:12]
