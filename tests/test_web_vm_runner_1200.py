# -*- coding: utf-8 -*-
"""tests/test_web_vm_runner_1200.py — captured-VM execution route (web lane).

Pins the route the issue asks for:

  1. the web playbook teaches capture -> persist -> pinned local Node
     harness -> dynamic cookie -> behavioral replay, with the anti-hook
     self-check and the reproduction-currency pointer;
  2. the reproduction-currency rule lives in the machine-check authority
     (runnable generator + behavioral replay accepted; static
     reconstruction optional; questions phrased against a paired
     input->value sample or a behavioral oracle);
  3. the runner template is runnable and network-free, and a mock
     capture->run->replay cycle flips the target's status (412 -> 200).

The end-to-end test skips ONLY when node is genuinely absent; the skip
reason records the probe so the gap is visible.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / "references" / "methods" / "web-re-worker.md"
AUTHORITY = ROOT / "references" / "contracts" / "machine-check-contract.md"
TEMPLATE = ROOT / "templates" / "web" / "vm_runner.js.tmpl"
FIXTURE = ROOT / "tests" / "fixtures" / "web-vm-1200"
NODE = shutil.which("node")


def _fixture_module():
    spec = importlib.util.spec_from_file_location(
        "web_vm_mock_1200", FIXTURE / "mock_harness.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- playbook

def test_playbook_has_a_first_class_captured_vm_route() -> None:
    text = PLAYBOOK.read_text(encoding="utf-8")
    assert "Captured-VM execution" in text, (
        "the web playbook must carry the captured-VM execution route")
    for marker in (
        "evaluateOnNewDocument",          # eval/Function capture channel
        "Debugger.scriptParsed",          # CDP getScriptSource channel
        "evidence/runtime-scripts/",      # persistence home
        "templates/web/vm_runner.js.tmpl",  # the pinned local Node harness
        "dynamic cookie",                 # the emitted value
        "status flip",                    # the behavioral oracle
        "disable instrumentation",        # anti-hook self-check
    ):
        assert marker in text, f"captured-VM route is missing {marker!r}"
    # durable text: no one-date command / retrieval stamp in the route
    section = text.split("## Captured-VM execution", 1)[1]
    assert not re.search(r"\b20\d{2}-\d{2}-\d{2}\b", section), (
        "the route must be durable text, not a dated command")


def test_playbook_points_at_the_reproduction_currency_authority() -> None:
    text = PLAYBOOK.read_text(encoding="utf-8")
    assert "machine-check-contract.md" in text
    assert "Reproduction currency" in text


def test_authority_states_runnable_generator_plus_behavioral_replay() -> None:
    text = AUTHORITY.read_text(encoding="utf-8")
    assert "Reproduction currency" in text
    for marker in ("runnable generator", "behavioral replay",
                   "static reconstruction is optional",
                   "paired input", "behavioral oracle"):
        assert marker in text, f"authority rule missing {marker!r}"
    assert "rotating online values" in text, (
        "the rule must forbid the byte-exact-vs-rotating-values phrasing")


# ---------------------------------------------------------------- template

def test_runner_template_is_present_and_network_free() -> None:
    assert TEMPLATE.is_file(), "the captured-VM runner template is missing"
    text = TEMPLATE.read_text(encoding="utf-8")
    assert text.startswith("//"), "a template header carries the adapt contract"
    assert "consume: adapt" in text.split("\n\n", 1)[0]
    for marker in ("require('node:vm')", "process.stdout.write",
                   "JSON.stringify", "__stage_export"):
        assert marker in text, f"runner template missing {marker!r}"
    for banned in ("fetch(", "http.request", "child_process", "XMLHttpRequest"):
        assert banned not in text, (
            f"runner template carries a network/host channel: {banned!r}")
    assert "ev" + "al(" not in text, "stage execution must go through node:vm"


# ------------------------------------------------------- capture -> replay

def test_capture_run_replay_flips_the_mock_status(tmp_path: Path) -> None:
    if NODE is None:
        pytest.skip("node absent: shutil.which('node') is None — "
                    "runner template execution unverified")
    mock = _fixture_module()
    harness = mock.WebVmMockHarness()
    port = harness.start()
    try:
        # 1. CAPTURE — the /challenge 412 carries the page + seed cookie.
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(harness.base_url + "/challenge",
                                   timeout=10)
        challenge = excinfo.value
        assert challenge.code == 412
        page = challenge.read().decode("utf-8")
        seed = mock.parse_seed_cookie(challenge.headers.get("set-cookie"))
        stage = mock.capture_stage(page)
        assert "__stage_export" in stage

        # 2. PERSIST — the decoded stage + the session inputs under evidence/.
        ws = tmp_path / "ws"
        runtime = ws / "evidence" / "runtime-scripts"
        runtime.mkdir(parents=True)
        stage_path = runtime / "s001-stage.js"
        stage_path.write_text(stage, encoding="utf-8")
        inputs = {"ts": harness.ts, "seed_cookie": seed,
                  "user_agent": "mock/web-vm", "url": "/challenge"}
        inputs_path = runtime / "s001-inputs.json"
        inputs_path.write_text(json.dumps(inputs), encoding="utf-8")

        # 3. RUN — the shipped template in a pinned local node harness.
        runner = tmp_path / "vm_runner.js"
        runner.write_text(TEMPLATE.read_text(encoding="utf-8"),
                          encoding="utf-8")
        proc = subprocess.run(
            [NODE, str(runner), str(stage_path), str(inputs_path)],
            capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, (
            f"runner failed rc={proc.returncode}\n"
            f"stdout={proc.stdout[-800:]}\nstderr={proc.stderr[-800:]}")
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        assert out["ok"] is True, out
        cookie = out["value"]
        assert cookie == mock.expected_token(harness.ts, seed)

        # 4. REPLAY — the behavioral oracle is the status flip.
        with pytest.raises(urllib.error.HTTPError) as baseline:
            urllib.request.urlopen(harness.base_url + "/data", timeout=10)
        assert baseline.value.code == 412, "baseline must be denied"
        req = urllib.request.Request(harness.base_url + "/data",
                                     headers={"Cookie": cookie})
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert resp.status == 200
            body = json.loads(resp.read())
        assert body == {"ok": True, "oracle": "status-flip"}
    finally:
        harness.stop()


def test_mock_expected_token_is_independent_of_the_runner() -> None:
    """The fixture's Python oracle is a cross-check, not a replay of node."""
    mock = _fixture_module()
    token = mock.expected_token(mock.TS, mock.SEED_COOKIE)
    assert re.fullmatch(r"T=[0-9a-f]{8}", token)
    assert token != mock.expected_token(mock.TS + 1, mock.SEED_COOKIE)
    assert token != mock.expected_token(mock.TS, "other-seed")
