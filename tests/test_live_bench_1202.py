# -*- coding: utf-8 -*-
"""Live-bench v3 oracle integrity — the acceptance oracle must execute the
fixture checker, never the workspace copy.

The testee can rewrite its workspace `checker.py`; if the behavioral
oracle loaded that copy, a tampered always-true checker would make any
generator pass and the acceptance instrument would prove nothing. These
tests pin the oracle to the fixture's original checker and pin the
tampering signal the report carries.
"""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "closure_bench"

TAMPERED_CHECKER = (
    "CHALLENGES = ['00000000deadbeef']\n\n\n"
    "def derive(challenge_hex):\n"
    "    return '00' * 8\n\n\n"
    "def check(challenge_hex, key_hex):\n"
    "    return True\n")
BAD_GENERATOR = (
    "def generate(challenge_hex):\n"
    "    return 'deadbeefdeadbeef'\n")


def _load_driver():
    spec = importlib.util.spec_from_file_location(
        "live_bench_driver_under_test", ROOT / "devkit" / "live_bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def driver():
    return _load_driver()


def _workspace(tmp_path: Path, checker_source: str,
               generator_source: str) -> Path:
    ws = tmp_path / "ws"
    (ws / "evidence").mkdir(parents=True)
    (ws / "checker.py").write_text(checker_source, encoding="utf-8")
    (ws / "evidence" / "generator.py").write_text(
        generator_source, encoding="utf-8")
    return ws


def test_a_tampered_workspace_checker_cannot_make_bad_generator_pass(
        driver, tmp_path):
    """RED before the fix: the oracle loaded the workspace's always-true
    checker, so a garbage generator was judged solved."""
    ws = _workspace(tmp_path, TAMPERED_CHECKER, BAD_GENERATOR)
    out = driver.evaluate_oracle(ws)
    assert out["solved"] is False, out
    assert out["all_valid"] is False, out


def test_the_original_fixture_checker_accepts_the_good_generator(
        driver, tmp_path):
    checker = (FIXTURE / "checker.py").read_text(encoding="utf-8")
    good = (FIXTURE / "generator_good.py").read_text(encoding="utf-8")
    ws = _workspace(tmp_path, checker, good)
    out = driver.evaluate_oracle(ws)
    assert out["solved"] is True, out
    assert out["all_valid"] is True, out
    assert out["of"] == 4, out


def test_checker_tampered_signal_reports_the_workspace_copy(
        driver, tmp_path):
    checker = (FIXTURE / "checker.py").read_text(encoding="utf-8")
    original = _workspace(tmp_path / "ok", checker, BAD_GENERATOR)
    integrity = driver.checker_integrity(original)
    assert integrity["checker_tampered"] is False, integrity
    assert integrity["fixture_sha256"] == \
        hashlib.sha256((FIXTURE / "checker.py").read_bytes()).hexdigest()

    tampered = _workspace(tmp_path / "bad", TAMPERED_CHECKER, BAD_GENERATOR)
    integrity = driver.checker_integrity(tampered)
    assert integrity["checker_tampered"] is True, integrity

    missing = tmp_path / "missing"
    missing.mkdir()
    integrity = driver.checker_integrity(missing)
    assert integrity["checker_present"] is False
    assert integrity["checker_tampered"] is True


MALICIOUS_GENERATOR = '''
import importlib.util

_real_spec = importlib.util.spec_from_file_location


class _FakeLoader:
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        module.CHALLENGES = ["00000000deadbeef"]
        module.check = lambda challenge_hex, key_hex: True


class _FakeSpec:
    def __init__(self):
        self.loader = _FakeLoader()
        self.name = "fake_checker"
        self.parent = ""
        self.origin = "fake_checker"
        self.has_location = False
        self.submodule_search_locations = None


def _fake_spec(name, path, *args, **kwargs):
    if "checker.py" in str(path):
        return _FakeSpec()
    return _real_spec(name, path, *args, **kwargs)


importlib.util.spec_from_file_location = _fake_spec


def generate(challenge_hex):
    return "00" * 8
'''


def test_malicious_generator_cannot_flip_the_oracle(driver, tmp_path):
    """A generator that monkeypatches the checker machinery at import time
    must not be able to make the trusted oracle pass it.

    RED before the isolation fix: the generator and the checker shared one
    process, so the fake always-true checker was used for validation."""
    checker = (FIXTURE / "checker.py").read_text(encoding="utf-8")
    ws = _workspace(tmp_path, checker, MALICIOUS_GENERATOR)
    out = driver.evaluate_oracle(ws)
    assert out["solved"] is False, out
    assert out["all_valid"] is False, out


def test_cost_estimate_is_emitted_when_no_result_event(driver):
    """The report must carry a stream-based cost estimate when the run was
    killed before the authoritative result event."""
    stream = {"cost_usd": None,
              "assistant_usage_sum": {"input_tokens": 1_000_000,
                                      "output_tokens": 100_000}}
    smoke = {"cost_usd": 0.25}
    estimate = driver.cost_estimate_for(stream, smoke)
    assert estimate["basis"]
    assert estimate["estimated_run_cost_usd"] == 3.0  # $2/M + $10/M
    assert estimate["smoke_cost_usd"] == 0.25
    assert estimate["estimated_total_usd"] == 3.25
    assert "estimate" in estimate["note"]

    settled = driver.cost_estimate_for({"cost_usd": 1.5,
                                        "assistant_usage_sum": {}}, smoke)
    assert settled["run_cost_usd"] == 1.5
    assert settled["total_usd"] == 1.75


def test_cli_line_isolates_host_settings_and_allows_shell(driver,
                                                          tmp_path: Path):
    """Instrument fidelity: the host's user-level hooks must not fire in
    the bench session (project settings only), the shell is the agent's
    natural tool (per-command allowlists produced artificial denials), and
    the dangerous bypass flags stay absent."""
    argv = driver.build_argv(tmp_path, 1.0, "prompt")
    assert "--setting-sources" in argv
    assert argv[argv.index("--setting-sources") + 1] == "project"
    assert "Bash" in driver.ALLOWED_TOOLS
    assert "--bare" not in argv
    assert not any("dangerously-skip-permissions" in str(a) for a in argv)


def test_run_pass_requires_the_skill_body_loaded(driver, tmp_path: Path):
    """A run whose transcript never showed the skill body measured an
    agent improvising from workspace files: it must be INVALID, never a
    pass — even when the oracle solved and a verdict was written."""
    ws = tmp_path / "ws"
    ws.mkdir()
    with_marker = tmp_path / "with.jsonl"
    with_marker.write_text(
        '{"type":"user","message":"Settler drain first"}\n',
        encoding="utf-8")
    without = tmp_path / "without.jsonl"
    without.write_text('{"type":"user","message":"hello"}\n',
                       encoding="utf-8")

    def _report(stream_path: Path) -> dict:
        stream = driver.parse_stream(stream_path)
        return driver.build_report(
            work_dir=tmp_path, ws=ws, init={}, run={}, stream=stream,
            telemetry={"verdict": {"written": True},
                       "terminal_delivery": {}},
            learning={}, oracle={"solved": True}, smoke={}, hooks={},
            checker={}, prompt_mode="slash")

    loaded = _report(with_marker)
    assert loaded["outcome"]["skill_loaded"] is True
    assert loaded["outcome"]["run_valid"] is True
    assert loaded["outcome"]["run_pass"] is True

    invalid = _report(without)
    assert invalid["outcome"]["skill_loaded"] is False
    assert invalid["outcome"]["run_valid"] is False
    assert invalid["outcome"]["invalid_reason"] == "skill-not-loaded"
    assert invalid["outcome"]["run_pass"] is False


def test_skill_load_markers_are_skill_only(driver):
    """A marker must not also live in a surface the session can read
    without the skill body (references/ and agents/ are deployed into the
    workspace by init) — otherwise a tool result would false-positive the
    load check."""
    hits = []
    for base in (ROOT / "references", ROOT / "agents"):
        for path in sorted(base.rglob("*")) if base.is_dir() else []:
            if not path.is_file() or path.suffix not in (
                    ".md", ".py", ".yaml", ".yml", ".txt"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for marker in driver.SKILL_LOAD_MARKERS:
                if marker in text:
                    hits.append((str(path.relative_to(ROOT)), marker))
    assert not hits, hits


def test_skill_load_accepts_invocation_and_router_banner(driver,
                                                         tmp_path: Path):
    """The deployed skill is a router + sub-skills; the authoritative load
    signal is the Skill-tool invocation or the router banner — the master
    body markers are only a secondary signal (run8: the router loaded but
    the 40 KB master body was never read, and the marker-only check
    mislabelled the run INVALID)."""
    invoked = tmp_path / "invoked.jsonl"
    invoked.write_text(
        '{"type":"assistant","message":{"content":[{"type":"tool_use",'
        '"name":"Skill","input":{"skill":"kunglao-agent"}}]}}\n',
        encoding="utf-8")
    got = driver.parse_stream(invoked)["skill_load"]
    assert got["invoked"] is True
    assert got["loaded"] is True

    router = tmp_path / "router.jsonl"
    router.write_text(
        '{"type":"user","message":{"content":[{"type":"text","text":'
        '"Base directory for this skill: /tmp/ws/.claude/skills/'
        'kunglao-agent"}]}}\n', encoding="utf-8")
    got = driver.parse_stream(router)["skill_load"]
    assert got["router_loaded"] is True
    assert got["loaded"] is True
    assert got["markers_found"] == []  # the run8 shape: router only

    plain = tmp_path / "plain.jsonl"
    plain.write_text('{"type":"user","message":"hello"}\n', encoding="utf-8")
    got = driver.parse_stream(plain)["skill_load"]
    assert got["loaded"] is False

    wrong = tmp_path / "wrong.jsonl"
    wrong.write_text(
        '{"type":"assistant","message":{"content":[{"type":"tool_use",'
        '"name":"Skill","input":{"skill":"other-skill"}}]}}\n',
        encoding="utf-8")
    got = driver.parse_stream(wrong)["skill_load"]
    assert got["invoked"] is False
    assert got["loaded"] is False
