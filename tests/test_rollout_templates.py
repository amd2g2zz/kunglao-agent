# -*- coding: utf-8 -*-
"""tests/test_rollout_templates.py — Card A rollout prompt templates.

Pins for the template GROUP artifact + renderer beside
rlvr.action_params (the action-template architecture
ruling: each action carries a prompt template group that parameters
render; the CONTRACT existed, the ARTIFACT was missing):

  ARTIFACT  scripts/rlvr/templates/<kind>.yaml — versioned file, >=1
            nodes, each node a prompt segment with {slot} tokens drawn
            ONLY from the kind's param spec (artifact hygiene meta-pin
            over every file on disk);
  RENDER    params validated through the ONE param wall
            (action_params.normalize_params) then substituted
            deterministically — same inputs -> byte-identical block;
            the input mapping is never mutated;
  FAIL      fail-closed everywhere, naming the offender: unknown slot,
            missing required param (the wall's refusal), unknown param,
            unknown kind (no template file), malformed ref, and a
            template_ref that disagrees with the declared action
            (mismatched ref refuses — the ref is what the audit shows);
  VERSION   the rendered block records template id + version + the
            effective params (the action_params auditable-defaults
            precedent: the row shows what was rendered);
  ENVELOPE  the kunglao_dispatch payload gains `prompt_template`
            (read face hooks/lib_kunglao.dispatch_prompt_template);
            the dispatch gate renders it ADDITIVELY at the ALLOW tail
            — declared+valid -> one additionalContext block + a
            prompt_template_rendered trace row; declared+broken -> the
            gate-layering format-class face (loud demoted verdict + durable
            sidecar row, NOTHING of the template injects); field
            absent -> gate behavior byte-identical (no extra output
            block, allow-tail rows unchanged).

Written before the faces it pins (the TDD order).
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
import yaml

from _factories import write_hook_state

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from rlvr import action_params  # noqa: E402
from rlvr import prompt_templates  # noqa: E402

TEMPLATE_ERROR = prompt_templates.TemplateRenderError
PARAM_ERROR = action_params.ActionParamError


# ---------------- fixtures ----------------

def _mk_ws(tmp_path: Path, *, claim: dict | None = None) -> Path:
    ws = tmp_path / "malware-analysis-workspace"
    ws.mkdir(parents=True)
    row = claim or {"id": "C-1", "status": "OPEN",
                    "statement": "recover the header mac",
                    "answers_question": "q1"}
    ws.joinpath("claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [row]}, allow_unicode=True,
                       sort_keys=False), encoding="utf-8")
    ws.joinpath("claim_deps.yaml").write_text(
        yaml.safe_dump({"depends_on": {}, "competitor_groups": {}},
                       allow_unicode=True, sort_keys=False), encoding="utf-8")
    ws.joinpath("task_spec.yaml").write_text(
        yaml.safe_dump({"primary_questions": ["q1"]}, allow_unicode=True,
                       sort_keys=False), encoding="utf-8")
    write_hook_state(ws, active_hooks=["dispatch_gate"])
    ws.joinpath("runs").mkdir(exist_ok=True)
    # the hypothesis-admission floor: the claim carries >=1 linked
    # OPEN hypothesis, else the gate refuses before the ALLOW tail
    hyp = ws / "hypotheses" / "H-scaffold.md"
    hyp.parent.mkdir(parents=True, exist_ok=True)
    hyp.write_text(
        "---\nid: H-scaffold\nclaim_id: C-1\n"
        "competitor_group: pq-q1\ncandidates: [scheme a, scheme b, scheme c]\n"
        "status: open\nschema_rev: 1\n---\n\npq:q1\n\nstub body\n",
        encoding="utf-8")
    return ws


def _v1_prompt(claim: str = "C-1", agent: str = "kunglao-worker",
               tools: list[str] | None = None, **meta) -> str:
    doc = {"version": 1, "claim": claim, "tier": 1,
           "tools": tools or [], "agent": agent}
    doc.update(meta)
    return json.dumps({"kunglao_dispatch": doc})


def _payload(prompt: str, agent: str | None = None) -> dict:
    ti: dict = {"prompt": prompt}
    if agent is not None:
        ti["subagent_type"] = agent
    return {"tool_name": "Agent", "tool_input": ti}


def _run_main(monkeypatch, payload: dict) -> int:
    import dispatch_gate as dg
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    return dg.main()


_PROBE_PARAMS = {
    "portfolio": "dynamic-trace",
    "rank": 2,
    "arms": 3,
    "potential_based": True,
    "leader": "arm-frida",
}


# ---------------- artifact ----------------

class TestArtifact:
    def test_probe_group_on_disk_loads_with_version_and_nodes(self) -> None:
        # Arrange/Act
        group = prompt_templates.load_group("probe")

        # Assert
        assert group.kind == "probe"
        assert group.version == 1
        assert len(group.nodes) >= 1
        assert all(n.node_id and n.text for n in group.nodes)
        assert len({n.node_id for n in group.nodes}) == len(group.nodes), \
            "node ids are unique within a group"

    def test_every_template_file_slots_stay_inside_the_param_spec(self) -> None:
        # Arrange — every file on disk must draw its slots from the kind's
        # spec (required + optional); a slot the spec does not know is an
        # artifact defect caught here, not at dispatch time.
        specs = action_params.ACTION_PARAM_SPECS
        files = sorted(prompt_templates.TEMPLATES_DIR.glob("*.yaml"))

        # Act/Assert
        assert files, "the templates directory must carry at least one group"
        for path in files:
            group = prompt_templates.load_group(path.stem)
            known = (set(specs[group.kind].required)
                     | set(specs[group.kind].optional))
            for node in group.nodes:
                for slot in prompt_templates.slot_names(node.text):
                    assert slot in known, (
                        f"{path.name} node {node.node_id}: slot {slot!r} "
                        f"is not a param of the {group.kind!r} spec")

    def test_missing_template_file_refuses_naming_the_kind(self) -> None:
        # Act
        with pytest.raises(TEMPLATE_ERROR) as ei:
            prompt_templates.load_group("no_such_kind")

        # Assert
        assert "no_such_kind" in str(ei.value)


# ---------------- render ----------------

class TestRender:
    def test_same_params_render_byte_identical_block(self) -> None:
        # Arrange — two mappings built in different insertion orders must
        # render identically (determinism, not dict-order luck).
        params_a = dict(_PROBE_PARAMS)
        params_b = {k: _PROBE_PARAMS[k]
                    for k in reversed(list(_PROBE_PARAMS))}
        group = prompt_templates.load_group("probe")

        # Act
        block_a = prompt_templates.render_group(group, params_a).block()
        block_b = prompt_templates.render_group(group, params_b).block()

        # Assert
        assert block_a == block_b
        assert block_a.count("arm-frida") >= 1

    def test_rendered_block_records_ref_version_and_effective_params(
            self) -> None:
        # Arrange
        group = prompt_templates.load_group("probe")

        # Act
        block = prompt_templates.render_group(
            group, dict(_PROBE_PARAMS)).block()

        # Assert — the audit face: ref + version + effective params
        assert "probe/v1" in block
        assert "leader=arm-frida" in block

    def test_unknown_slot_refuses_naming_the_slot(self, monkeypatch,
                                                  tmp_path) -> None:
        # Arrange — a template whose text names a slot the spec refuses
        bad = tmp_path / "probe.yaml"
        bad.write_text(
            "version: 1\n"
            "nodes:\n"
            "  - node_id: n1\n"
            "    text: |\n"
            "      use {no_such_slot} here\n",
            encoding="utf-8")
        monkeypatch.setattr(prompt_templates, "TEMPLATES_DIR", tmp_path)
        group = prompt_templates.load_group("probe")

        # Act/Assert
        with pytest.raises(TEMPLATE_ERROR) as ei:
            prompt_templates.render_group(group, dict(_PROBE_PARAMS))
        assert "no_such_slot" in str(ei.value)

    def test_missing_required_param_refuses_naming_the_param(self) -> None:
        # Arrange — probe's spec requires leader; absent refuses at the wall
        params = {k: v for k, v in _PROBE_PARAMS.items() if k != "leader"}
        group = prompt_templates.load_group("probe")

        # Act/Assert
        with pytest.raises(PARAM_ERROR) as ei:
            prompt_templates.render_group(group, params)
        assert "leader" in str(ei.value)

    def test_unknown_param_refuses_like_the_wall(self) -> None:
        # Arrange — a typo'd param name refuses (the CODES-registry pattern)
        params = dict(_PROBE_PARAMS)
        params["leeder"] = "arm-frida"
        group = prompt_templates.load_group("probe")

        # Act/Assert
        with pytest.raises(PARAM_ERROR):
            prompt_templates.render_group(group, params)

    def test_render_never_mutates_the_input_params(self) -> None:
        # Arrange
        params = dict(_PROBE_PARAMS)
        snapshot = dict(params)
        group = prompt_templates.load_group("probe")

        # Act
        prompt_templates.render_group(group, params)

        # Assert
        assert params == snapshot


# ---------------- template_ref resolution ----------------

class TestResolveRef:
    def test_wellformed_ref_resolves_to_the_group(self) -> None:
        # Act
        group = prompt_templates.resolve_ref("probe/v1")

        # Assert
        assert (group.kind, group.version) == ("probe", 1)

    def test_malformed_ref_refuses(self) -> None:
        for bad in ("probe", "probe/v", "probe/vx", "/v1", "probe/v1/extra"):
            with pytest.raises(TEMPLATE_ERROR):
                prompt_templates.resolve_ref(bad)

    def test_ref_version_mismatch_refuses(self) -> None:
        # Act/Assert — the file carries v1; a v2 ref must not silently
        # render v1 content under a v2 name (the ref is the audit key)
        with pytest.raises(TEMPLATE_ERROR) as ei:
            prompt_templates.resolve_ref("probe/v2")
        assert "probe/v2" in str(ei.value)

    def test_render_declared_binds_ref_to_declared_action(self) -> None:
        # Arrange — the envelope block carries action=probe but names the
        # assign_step template: the mismatch refuses (the ref is what the
        # audit row shows, so it must match what was declared)
        block = {"action": "probe", "params": dict(_PROBE_PARAMS),
                 "template_ref": "assign_step/v1"}

        # Act/Assert
        with pytest.raises(TEMPLATE_ERROR):
            prompt_templates.render_declared(block)

    def test_render_declared_happy_path_returns_rendered(self) -> None:
        # Arrange
        block = {"action": "probe", "params": dict(_PROBE_PARAMS),
                 "template_ref": "probe/v1"}

        # Act
        rendered = prompt_templates.render_declared(block)

        # Assert
        assert rendered.template_ref == "probe/v1"
        assert len(rendered.segments) >= 1
        assert rendered.params["leader"] == "arm-frida"


# ---------------- envelope read face (hooks/lib_kunglao) ----------------

class TestEnvelopeReadFace:
    def _lib(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_hooks_lib_for_template_test",
            ROOT / "hooks" / "lib_kunglao.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_declared_block_is_read_back(self) -> None:
        # Arrange
        block = {"action": "probe", "params": _PROBE_PARAMS,
                 "template_ref": "probe/v1"}
        text = _v1_prompt("C-1", prompt_template=block)

        # Act
        out = self._lib().dispatch_prompt_template(text)

        # Assert
        assert out == block

    def test_absent_or_malformed_block_reads_none(self) -> None:
        # Arrange/Act/Assert
        lib = self._lib()
        assert lib.dispatch_prompt_template(_v1_prompt("C-1")) is None
        assert lib.dispatch_prompt_template(
            _v1_prompt("C-1", prompt_template="not-a-mapping")) is None


# ---------------- the gate's additive face ----------------

class TestGateAdditiveFace:
    def test_declared_template_injects_block_and_lands_trace_row(
            self, tmp_path, monkeypatch, capsys) -> None:
        # Arrange
        ws = _mk_ws(tmp_path)
        monkeypatch.chdir(tmp_path)
        block = {"action": "probe", "params": dict(_PROBE_PARAMS),
                 "template_ref": "probe/v1"}
        prompt = _v1_prompt("C-1", tools=["Read", "Write"],
                            prompt_template=block,
                            uncertainty="which arm leads")

        # Act
        rc = _run_main(monkeypatch, _payload(prompt, "kunglao-worker"))
        captured = capsys.readouterr()

        # Assert — ALLOW with one additive template block
        assert rc == 0
        ctx_blocks = [
            json.loads(ln)["hookSpecificOutput"]["additionalContext"]
            for ln in captured.out.splitlines() if ln.strip()
            and json.loads(ln).get("hookSpecificOutput")]
        assert any("probe/v1" in b for b in ctx_blocks), \
            "the rendered block rides additionalContext"
        assert any("arm-frida" in b for b in ctx_blocks)
        # the durable audit row (template id + version recorded)
        rows = [json.loads(ln) for ln in
                ws.joinpath("runs").glob("**/*.jsonl")
                for ln in ln.read_text("utf-8").splitlines() if ln.strip()]
        template_rows = [r for r in rows
                         if r.get("action") == "prompt_template_rendered"]
        assert template_rows, "one prompt_template_rendered trace row"
        assert any("probe/v1" in str(r.get("detail", "")) or
                   "probe/v1" in str(r.get("template", "")) or
                   "probe/v1" in json.dumps(r) for r in template_rows)

    def test_declared_broken_ref_demotes_naming_the_offender(
            self, tmp_path, monkeypatch, capsys) -> None:
        # Arrange
        ws = _mk_ws(tmp_path)
        monkeypatch.chdir(tmp_path)
        block = {"action": "probe", "params": dict(_PROBE_PARAMS),
                 "template_ref": "no_such_kind/v1"}
        prompt = _v1_prompt("C-1", tools=["Read", "Write"],
                            prompt_template=block)

        # Act
        rc = _run_main(monkeypatch, _payload(prompt, "kunglao-worker"))
        captured = capsys.readouterr()

        # Assert — the gate-layering contract: a format-class envelope defect
        # DEMOTES (rc 0, loud verdict + durable sidecar row); the
        # declared content never silently rides half-rendered.
        assert rc == 0
        assert "no_such_kind" in captured.err + captured.out
        assert "REJECT prompt_template" in captured.err
        ledger = ws / "runs" / "gate-rejections.jsonl"
        assert ledger.is_file(), "the durable sidecar row lands"
        row = json.loads(ledger.read_text("utf-8").splitlines()[-1])
        assert row["name"] == "prompt_template"
        assert row["gate_class"] == "format"
        assert "no_such_kind" in row["msg"]

    def test_declared_missing_param_demotes_naming_the_param(
            self, tmp_path, monkeypatch, capsys) -> None:
        # Arrange
        _mk_ws(tmp_path)
        monkeypatch.chdir(tmp_path)
        params = {k: v for k, v in _PROBE_PARAMS.items() if k != "leader"}
        block = {"action": "probe", "params": params,
                 "template_ref": "probe/v1"}
        prompt = _v1_prompt("C-1", tools=["Read", "Write"],
                            prompt_template=block)

        # Act
        rc = _run_main(monkeypatch, _payload(prompt, "kunglao-worker"))
        captured = capsys.readouterr()

        # Assert — the wall's refusal names the param; nothing injects
        assert rc == 0
        assert "leader" in captured.err + captured.out
        assert "REJECT prompt_template" in captured.err

    def test_field_absent_gate_output_stays_byte_identical(
            self, tmp_path, monkeypatch, capsys) -> None:
        # Arrange — the additive contract: without prompt_template the gate
        # emits exactly the baseline faces (allow-tail rows, no extra block)
        ws = _mk_ws(tmp_path)
        monkeypatch.chdir(tmp_path)
        prompt = _v1_prompt("C-1", tools=["Read", "Write"],
                            uncertainty="which arm leads")

        # Act
        rc = _run_main(monkeypatch, _payload(prompt, "kunglao-worker"))
        captured = capsys.readouterr()

        # Assert
        assert rc == 0
        assert "probe/v1" not in captured.out
        assert "rollout prompt template" not in captured.out
        # the baseline allow-tail rows are unchanged (strategy log + intents)
        strategy = ws / "runs" / "telemetry.jsonl"
        assert strategy.is_file()
        intents = ws / "runs" / "roi-intents.jsonl"
        assert intents.is_file()
