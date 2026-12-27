# -*- coding: utf-8 -*-
"""env governance segment contract (rc7 s0d).

Five pinned properties:

  1. the five weight-override env paths are gone: the registry no longer
     declares KUNGLAO_META_W_* and knobs() returns the documented policy
     constants regardless of the environment (the learning-layer
     autonomy axiom — weights come only from the learning faces);
  2. the premise expiry horizon is wall-clock: the tick switch is
     undeclared, the minute switch drives the sweep, and the persisted
     state is timestamp-based (schema 2);
  3. the dev-gate dial is folded into the registry (declared, documented,
     owned by the githooks face that reads it);
  4. the generated env reference doc is byte-current against the
     registry (the doc <-> registry CI pin) and covers every declared
     switch;
  5. the active-overrides observability face lists every env-steered
     non-default switch at startup/status (silence = empty list, never
     a missing section).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

import runtime_switches as rs  # noqa: E402  # pytest.ini pythonpath = scripts

WEIGHT_OVERRIDES = (
    "KUNGLAO_META_W_REWARD", "KUNGLAO_META_W_COST",
    "KUNGLAO_META_W_PRIOR", "KUNGLAO_META_W_CITATION",
    "KUNGLAO_META_W_RETRIEVAL",
)


# --------------------------------------- 1. weight overrides are gone

@pytest.mark.parametrize("name", WEIGHT_OVERRIDES)
def test_weight_override_switches_are_undeclared(name):
    with pytest.raises(ValueError, match="unknown runtime switch"):
        rs.spec(name)


def test_shrink_constant_switch_is_undeclared():
    """The shrinkage strength lives in the weight constants too; its
    declaration has no reader left (zero call sites -> deleted)."""
    with pytest.raises(ValueError, match="unknown runtime switch"):
        rs.spec("KUNGLAO_META_N_SHRINK")


def test_knobs_constants_ignore_the_environment(monkeypatch):
    from rlvr import meta_policy as mp

    for name in WEIGHT_OVERRIDES + ("KUNGLAO_META_N_SHRINK",):
        monkeypatch.setenv(name, "9.9")
    knobs = mp.knobs()
    assert knobs["w_reward"] == 1.0
    assert knobs["w_cost"] == 0.5
    assert knobs["w_prior"] == 1.0
    assert knobs["n_shrink"] == 4.0
    assert knobs["w_citation"] == 2.0
    assert knobs["w_retrieval"] == 1.0
    # the retrieval budget faces stay declared operator switches
    assert knobs["retrieve_max"] == 3
    assert knobs["min_utility"] == 0.0


def test_knobs_values_are_the_documented_constants():
    """The constants must match the former registry defaults byte-for-byte
    (a silent re-tuning of the policy constants is not this segment's
    authority)."""
    from rlvr import meta_policy as mp

    assert mp.knobs() == {
        "w_reward": 1.0, "w_cost": 0.5, "w_prior": 1.0, "n_shrink": 4.0,
        "w_citation": 2.0, "w_retrieval": 1.0,
        "retrieve_max": 3, "min_utility": 0.0,
    }


def test_weight_override_names_gone_from_production_tree():
    """Raw census pin: the deleted names must not reappear anywhere in
    the production trees (registry, readers, comments, docstrings)."""
    offenders: list[str] = []
    for base in ("scripts", "hooks", "devkit", "tools"):
        for path in sorted((ROOT / base).rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            for name in WEIGHT_OVERRIDES:
                if name in text:
                    offenders.append(f"{path.relative_to(ROOT)}: {name}")
    assert not offenders, "\n".join(offenders)


# --------------------------------- 2. premise expiry is wall-clock

def test_premise_tick_switch_undeclared_and_minute_switch_declared():
    with pytest.raises(ValueError, match="unknown runtime switch"):
        rs.spec("KUNGLAO_PREMISE_EXPIRY_TICKS")
    spec = rs.spec("KUNGLAO_PREMISE_EXPIRY_MIN")
    assert spec.type == "float" and spec.default == 60.0
    assert spec.direction == "protection"
    assert spec.owner == "scripts/premise_gate.py"


_BLOCKER_TMPL = (
    "---\n"
    "claim_id: {stem}\n"
    "blocker_type: B1b\n"
    'reason: "spawn fails with permission-flavored stderr"\n'
    "created: 2026-09-22\n"
    'observed: "adb shell su -c id -> su: not found"\n'
    'attributed: "device has no root, frida unusable"\n'
    'probe_evidence: "su -c id -> su: not found (rc 1)"\n'
    "expires: {expires}\n"
    "---\n"
    "\n# Blocker\n\n- missing: frida spawn\n")


def _write_blocker(ws, *, expires="30"):
    ws = Path(ws)
    (ws / "blockers").mkdir(parents=True, exist_ok=True)
    p = ws / "blockers" / "C-1.md"
    p.write_text(_BLOCKER_TMPL.format(stem="C-1", expires=expires),
                 encoding="utf-8")
    return p


def test_premise_expiry_uses_wall_clock_horizon(tmp_path, monkeypatch):
    import datetime as dt

    import premise_gate as pg

    ws = tmp_path / "ws"
    _write_blocker(ws)
    monkeypatch.setenv("KUNGLAO_PREMISE_EXPIRY_MIN", "30")
    t0 = dt.datetime(2026, 12, 26, 12, 0, 0, tzinfo=dt.timezone.utc)
    pg.expire_stale(ws, now=t0)
    pg.expire_stale(ws, now=t0 + dt.timedelta(minutes=10))
    assert "INVALIDATED(stale)" not in \
        (ws / "blockers" / "C-1.md").read_text(encoding="utf-8")
    pg.expire_stale(ws, now=t0 + dt.timedelta(minutes=31))
    text = (ws / "blockers" / "C-1.md").read_text(encoding="utf-8")
    assert "INVALIDATED(stale)" in text
    assert "31 min without probe-evidence refresh" in text


def test_premise_expiry_state_is_timestamp_based(tmp_path):
    import datetime as dt

    import premise_gate as pg

    ws = tmp_path / "ws"
    _write_blocker(ws)
    pg.expire_stale(ws, now=dt.datetime(2026, 12, 26, tzinfo=dt.timezone.utc))
    state = json.loads((ws / "runs" / ".premise-expiry.json").read_text(
        encoding="utf-8"))
    assert state["schema"] == 2
    assert state["last_sweep_ts"]
    st = state["blockers"]["C-1"]
    assert st["first_seen_ts"].endswith("Z")
    assert "tick" not in json.dumps(state)


# ------------------------- 3. the dev-gate dial is folded into the registry

def test_dev_gate_dial_is_declared_and_documented():
    spec = rs.spec("KUNGLAO_DEV_GATE2")
    assert spec.type == "bool" and spec.default is False
    assert spec.direction == "ops"
    assert (ROOT / spec.owner).is_file()
    assert spec.doc.strip()


# -------------------- 4. the generated env reference doc is byte-current

def test_env_reference_doc_is_byte_current():
    from devkit.env_doc import EnvDocGenerator

    registry_src = (ROOT / "scripts" / "runtime_switches.py").read_text(
        encoding="utf-8")
    if "__mutmut" in registry_src:
        return  # mutation sandbox: the mutated registry would render a
        # different doc — the byte pin is attestable only against the
        # pristine tree (mutation physics)
    doc_path = ROOT / "docs" / "env-switches.md"
    assert doc_path.is_file(), "docs/env-switches.md missing — run "
    "uv run python devkit/env_doc.py --write"
    generator = EnvDocGenerator()
    assert generator.render() == doc_path.read_text(encoding="utf-8")


def test_env_reference_doc_covers_every_switch():
    from devkit.env_doc import EnvDocGenerator

    text = EnvDocGenerator().render()
    for name in rs.SWITCHES:
        assert name in text, name


def test_env_reference_doc_renders_deterministically():
    from devkit.env_doc import EnvDocGenerator

    gen = EnvDocGenerator()
    assert gen.render() == gen.render()


# ------------------- 5. active-overrides observability face (test-pinned)

def _clean_observer_env(monkeypatch):
    for name in rs.SWITCHES:
        monkeypatch.delenv(name, raising=False)


def test_observer_silent_env_is_empty(monkeypatch):
    _clean_observer_env(monkeypatch)
    observer = rs.OverridesObserver()
    assert len(observer) == 0
    records = observer.records()
    assert records == ()
    assert not observer.active()


def test_observer_lists_env_steered_non_default_switches(monkeypatch):
    _clean_observer_env(monkeypatch)
    monkeypatch.setenv("KUNGLAO_CHANNEL", "ssh")
    monkeypatch.setenv("KUNGLAO_VERIFY_STALE_MINUTES", "15")
    monkeypatch.setenv("KUNGLAO_RECALL", "0")
    observer = rs.OverridesObserver()
    names = {rec.name for rec in observer.records()}
    assert names == {"KUNGLAO_CHANNEL", "KUNGLAO_VERIFY_STALE_MINUTES",
                     "KUNGLAO_RECALL"}
    by_name = {rec.name: rec for rec in observer.records()}
    assert by_name["KUNGLAO_CHANNEL"].value == "ssh"
    assert by_name["KUNGLAO_CHANNEL"].default == "local"
    assert by_name["KUNGLAO_RECALL"].value is False


def test_observer_env_equal_to_default_is_not_an_override(monkeypatch):
    _clean_observer_env(monkeypatch)
    monkeypatch.setenv("KUNGLAO_CHANNEL", "local")
    observer = rs.OverridesObserver()
    assert len(observer) == 0


def test_observer_unparseable_bool_fails_loud(monkeypatch):
    _clean_observer_env(monkeypatch)
    monkeypatch.setenv("KUNGLAO_RECALL", "sometimes")
    with pytest.raises(ValueError, match="KUNGLAO_RECALL"):
        rs.OverridesObserver().records()


def test_observer_render_is_deterministic_and_names_values(monkeypatch):
    _clean_observer_env(monkeypatch)
    monkeypatch.setenv("KUNGLAO_CHANNEL", "ssh")
    monkeypatch.setenv("KUNGLAO_VERIFY_STALE_MINUTES", "15")
    observer = rs.OverridesObserver()
    text = observer.render()
    assert text == observer.render()
    assert "KUNGLAO_CHANNEL=ssh" in text
    assert "KUNGLAO_VERIFY_STALE_MINUTES=15.0" in text
    assert "default" in text


def test_observer_accepts_injected_mapping():
    observer = rs.OverridesObserver(mapping={"KUNGLAO_CHANNEL": "docker"})
    names = {rec.name for rec in observer.records()}
    assert names == {"KUNGLAO_CHANNEL"}
    assert observer.records()[0].value == "docker"


def test_host_fact_mirrors_are_never_overrides():
    """PATH/TEMP/... are declared host mirrors, not steering dials: a
    set host fact never appears in the overrides face."""
    observer = rs.OverridesObserver(mapping={
        "PATH": "/usr/bin:/bin", "VIRTUAL_ENV": "/some/venv"})
    assert observer.records() == ()
    assert rs.SWITCHES["PATH"].host_fact is True
    assert rs.SWITCHES["KUNGLAO_CHANNEL"].host_fact is False


def test_status_panel_carries_the_overrides_section(tmp_path, monkeypatch):
    import kunglao_status

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(
        "claims:\n- id: C-001\n  status: OPEN\n", encoding="utf-8")
    _clean_observer_env(monkeypatch)
    plain = kunglao_status.render_status(ws, color=False)
    assert "runtime overrides" in plain
    assert "(none — all switches at declared defaults)" in plain
    monkeypatch.setenv("KUNGLAO_CHANNEL", "ssh")
    steered = kunglao_status.render_status(ws, color=False)
    assert "KUNGLAO_CHANNEL=ssh" in steered


def test_event_loop_startup_prints_the_override_face(tmp_path, monkeypatch,
                                                      capsys):
    import event_loop

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "runs").mkdir()
    _clean_observer_env(monkeypatch)
    monkeypatch.setenv("KUNGLAO_CHANNEL", "ssh")
    ws = event_loop._print_startup_overrides(ws)
    out = capsys.readouterr().out
    assert ws == ws.resolve()
    assert "runtime overrides:" in out
    assert "KUNGLAO_CHANNEL=ssh" in out


# ------------------------------------- 6. dead env-name references are gone

# KUNGLAO_DEVKIT_ROOT (bare, no dunders) stays: the install_git_hooks
# anti-forgery docstring names it as the forged-commit-env threat example —
# a docstring illustration, never an env read (false positive).
@pytest.mark.parametrize("stale_name", [
    "KUNGLAO_HOOK_ENTRIES",
    "KUNGLAO_META_RETRIEVAL",
    "KUNGLAO_META_VALUE_TABLE",
    "KUNGLAO_META_ATTRIBUTION",
    "KUNGLAO_ROOT",
])
def test_stale_env_names_gone_from_production_tree(stale_name):
    offenders: list[str] = []
    for base in ("scripts", "hooks", "devkit", "tools"):
        for path in sorted((ROOT / base).rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            # the init-template dunder placeholders are template markers,
            # not env names — excluded from the census
            text = text.replace("__KUNGLAO_DEVKIT_ROOT__", "") \
                       .replace("__KUNGLAO_REVIEW_KEY__", "") \
                       .replace("__KUNGLAO_SKILL_ROOT__", "")
            if stale_name in text:
                offenders.append(
                    f"{path.relative_to(ROOT)}: {stale_name}")
    assert not offenders, "\n".join(offenders)


# ------------------------------- 7. the dst scenario face (deliverable 3)

def test_env_overrides_scenario_is_pinned_green():
    from devkit.testsuites.scenario import list_scenarios

    docs = [d for d in list_scenarios()
            if d.scenario_id == "env-overrides-nonempty"]
    assert len(docs) == 1, "env-overrides scenario missing from library"
    doc = docs[0]
    assert doc.kind == "green" and doc.expect == "green"


# ------------------------------- 8. env_doc generator edge cases

def _env_doc_mod():
    import devkit.env_doc as env_doc
    return env_doc


def test_env_doc_fmt_escapes_pipes_and_newlines():
    gen = _env_doc_mod().EnvDocGenerator()
    assert gen._fmt("a|b\nc") == "a\\|b c"
    assert gen._fmt(60.0) == "60.0"
    assert gen._fmt(True) == "True"


def test_env_doc_render_names_sections_and_counts():
    from devkit.env_doc import EnvDocGenerator

    text = EnvDocGenerator().render()
    assert "Declared switches: " in text
    assert "## supply — knowledge/context supply faces" in text
    assert "## protection — guards and bounds" in text
    assert "## learning — learning-state and ablation faces" in text
    assert "## ops — timeouts, paths, host configuration" in text
    assert "## Host environment facts" in text
    assert "## Raw-read allowlist" in text
    assert "GENERATED FILE — do not edit." in text
    assert "scripts/runtime_switches.py" in text
    assert ("| `KUNGLAO_DEV_GATE2` | bool | `False` | operator | "
            "`devkit/githooks/pre-commit` |") in text
    assert "| `KUNGLAO_RECALL` | bool | `True` | arm |" in text
    assert ("| `GITHUB_SHA` | str | `scripts/release_receipt.py` | "
            "CI tarball-runner revision fallback |") in text


def test_env_doc_render_omits_empty_sections():
    from devkit.env_doc import EnvDocGenerator

    gen = EnvDocGenerator()
    switches = {k: v for k, v in rs.SWITCHES.items()
                if v.direction != "learning" and not v.host_fact}
    gen._registry = rs.EnvRegistry(switches)
    text = gen.render()
    assert "## learning" not in text
    assert "## Host environment facts" not in text
    assert "## ops" in text


def test_env_doc_is_current_and_write_roundtrip(tmp_path, monkeypatch):
    env_doc = _env_doc_mod()
    doc_path = tmp_path / "env-switches.md"
    monkeypatch.setattr(env_doc, "DOC_PATH", doc_path)
    gen = env_doc.EnvDocGenerator()
    assert gen.is_current() is False
    written = gen.write()
    assert written == doc_path
    assert doc_path.read_text(encoding="utf-8") == gen.render()
    assert gen.is_current() is True
    doc_path.write_text("tampered\n", encoding="utf-8")
    assert gen.is_current() is False
    assert not list(tmp_path.glob("*.tmp"))


def test_env_doc_main_check_and_write(tmp_path, monkeypatch, capsys):
    env_doc = _env_doc_mod()
    doc_path = tmp_path / "env-switches.md"
    monkeypatch.setattr(env_doc, "DOC_PATH", doc_path)
    assert env_doc.main(["--write"]) == 0
    assert "wrote" in capsys.readouterr().out
    assert env_doc.main(["--check"]) == 0
    assert "byte-current" in capsys.readouterr().out
    doc_path.write_text("stale\n", encoding="utf-8")
    assert env_doc.main(["--check"]) == 1
    assert "STALE" in capsys.readouterr().err


# ------------------- 9. registry/observer edge cases (deliverable 3)

def test_env_registry_object_faces_are_copies():
    registry = rs.EnvRegistry()
    switches = registry.switches()
    assert set(switches) == set(rs.SWITCHES)
    switches.clear()
    assert set(registry.switches()) == set(rs.SWITCHES)
    assert registry.names() == tuple(rs.SWITCHES)
    grouped = registry.by_direction()
    assert set(grouped) == set(rs.DIRECTIONS)
    for direction, rows in grouped.items():
        assert all(s.direction == direction for s in rows)
    assert grouped["supply"] == [rs.SWITCHES["KUNGLAO_RECALL"]]
    allow = registry.allowlisted()
    assert allow == rs.ALLOWLIST_SITES
    allow.clear()
    assert registry.allowlisted() == rs.ALLOWLIST_SITES


def test_env_registry_custom_switches_and_empty_direction():
    custom = rs.EnvRegistry({"KUNGLAO_X": rs.Switch(
        "KUNGLAO_X", "bool", False, "ops", "operator", "scripts/x.py",
        "x")})
    assert custom.names() == ("KUNGLAO_X",)
    assert custom.by_direction()["supply"] == []
    assert [s.name for s in custom.by_direction()["ops"]] == ["KUNGLAO_X"]


def test_observer_edge_values_are_not_overrides():
    assert rs.OverridesObserver(mapping={"KUNGLAO_CHANNEL": ""}).records() \
        == ()
    assert rs.OverridesObserver(mapping={
        "KUNGLAO_INIT_REPORT_KEEP": "abc",
        "KUNGLAO_VERIFY_STALE_MINUTES": "abc"}).records() == ()
    assert rs.OverridesObserver(mapping={"KUNGLAO_RECALL": "yes"}).records() \
        == ()
    obs = rs.OverridesObserver(mapping={"KUNGLAO_RECALL": "off"})
    assert obs.active() is True and len(obs) == 1
    rec = obs.records()[0]
    assert rec.name == "KUNGLAO_RECALL" and rec.value is False
    assert rec.default is True
    assert obs.compact() == "KUNGLAO_RECALL=False"
    assert obs.render() == ("KUNGLAO_RECALL=False (default True, supply, "
                            "owner hooks/recall_inject.py)")


def test_observer_snapshot_is_isolated_from_the_caller_mapping():
    mapping = {"KUNGLAO_CHANNEL": "ssh"}
    obs = rs.OverridesObserver(mapping=mapping)
    mapping.clear()
    assert [r.name for r in obs.records()] == ["KUNGLAO_CHANNEL"]


def test_observer_compact_none_sentence_and_multi_listing():
    assert rs.OverridesObserver(mapping={}).compact() == \
        "(none — all switches at declared defaults)"
    assert rs.OverridesObserver(mapping={}).render() == \
        "(none — all switches at declared defaults)"
    obs = rs.OverridesObserver(mapping={"KUNGLAO_CHANNEL": "ssh",
                                        "KUNGLAO_RECALL": "0"})
    assert obs.compact() == "KUNGLAO_RECALL=False, KUNGLAO_CHANNEL=ssh"


def test_observer_render_orders_by_registry_declaration():
    obs = rs.OverridesObserver(mapping={"KUNGLAO_CHANNEL": "ssh",
                                        "KUNGLAO_RECALL": "0"})
    lines = obs.render().splitlines()
    assert lines[0].startswith("KUNGLAO_RECALL=False")
    assert lines[1].startswith("KUNGLAO_CHANNEL=ssh")


def test_typed_helper_refuses_a_type_mismatch():
    with pytest.raises(ValueError, match="declared as"):
        rs.get_bool("KUNGLAO_INIT_REPORT_KEEP")
    with pytest.raises(ValueError, match="declared as"):
        rs.get_int("KUNGLAO_CHANNEL")


def test_path_parser_shapes(monkeypatch):
    spec = rs.Switch("KUNGLAO_TEST_PATH", "path", "", "ops", "operator",
                     "scripts/x.py", "test path switch")
    monkeypatch.setitem(rs.SWITCHES, "KUNGLAO_TEST_PATH", spec)
    assert rs.get("KUNGLAO_TEST_PATH", mapping={
        "KUNGLAO_TEST_PATH": "/tmp/x"}) == Path("/tmp/x")
    assert rs.get("KUNGLAO_TEST_PATH", mapping={}) is None


def test_numeric_and_bool_parsers_edge_values():
    assert rs._parse_float("X", "nan", 1.5) == 1.5
    assert rs._parse_float("X", "2.5", 1.5) == 2.5
    assert rs._parse_float("X", "", 1.5) == 1.5
    assert rs._parse_int("X", "7", 4) == 7
    assert rs._parse_int("X", "x", 4) == 4
    assert rs._parse_bool("X", " TRUE ", False) is True
    assert rs._parse_bool("X", "Off", True) is False
    assert rs._parse_bool("X", "", True) is True


# ------------------- 10. env_overrides_probe op (deliverable 3)

def _mini_harness(tmp_path):
    from devkit.testsuites.dst_harness import DstHarness
    from devkit.testsuites.scenario import load_scenario

    p = tmp_path / "mini.yaml"
    p.write_text(
        "schema: dst-scenario/1\nid: mini\nkind: green\nexpect: green\n"
        "properties: []\nops:\n  - {op: advance_clock}\n",
        encoding="utf-8")
    h = DstHarness(load_scenario(p), root=tmp_path / "root")
    h.deploy_hooks()
    return h


def test_env_overrides_probe_reports_steered_switches(tmp_path, monkeypatch):
    h = _mini_harness(tmp_path)
    monkeypatch.delenv("KUNGLAO_CHANNEL", raising=False)
    detail = h.runner.op_env_overrides_probe({
        "set": {"KUNGLAO_CHANNEL": "ssh"},
        "expect_names": ["KUNGLAO_CHANNEL"]})
    assert "KUNGLAO_CHANNEL" in detail["observed"]
    assert detail["render_nonempty"] is True
    assert h.vars["env_overrides_observed"] == detail["observed"]
    assert "KUNGLAO_CHANNEL" not in os.environ


def test_env_overrides_probe_requires_expectations(tmp_path):
    from devkit.testsuites.machinery import HarnessError

    h = _mini_harness(tmp_path)
    with pytest.raises(HarnessError, match="expect_names is required"):
        h.runner.op_env_overrides_probe({"set": {"KUNGLAO_CHANNEL": "ssh"}})


def test_env_overrides_probe_refuses_undeclared_switches(tmp_path):
    from devkit.testsuites.machinery import HarnessError

    h = _mini_harness(tmp_path)
    with pytest.raises(HarnessError, match="undeclared switch"):
        h.runner.op_env_overrides_probe({
            "set": {"KUNGLAO_NOT_REAL": "1"},
            "expect_names": ["KUNGLAO_CHANNEL"]})
    with pytest.raises(HarnessError, match="undeclared switch"):
        h.runner.op_env_overrides_probe({
            "set": {}, "expect_names": ["KUNGLAO_NOT_REAL"]})


def test_env_overrides_probe_missing_overrides_is_a_failure(tmp_path,
                                                            monkeypatch):
    from devkit.testsuites.machinery import HarnessError

    h = _mini_harness(tmp_path)
    monkeypatch.delenv("KUNGLAO_CHANNEL", raising=False)
    with pytest.raises(HarnessError, match="did not report"):
        h.runner.op_env_overrides_probe({
            "set": {"KUNGLAO_CHANNEL": "local"},  # equals the default
            "expect_names": ["KUNGLAO_CHANNEL"]})


def test_env_overrides_scenario_runs_green():
    from devkit.testsuites.dst_harness import DstHarness
    from devkit.testsuites.scenario import list_scenarios

    doc = next(d for d in list_scenarios()
               if d.scenario_id == "env-overrides-nonempty")
    result = DstHarness(doc).run()
    assert result.verdict == "green"
    assert result.verdict_class == "intended-green"


# ------------------------------- 11. env_doc mutant-strength exact faces

def test_env_doc_generator_pins_scripts_on_path():
    import sys

    env_doc = _env_doc_mod()
    saved = list(sys.path)
    try:
        sys.path[:] = [p for p in sys.path if p != str(ROOT / "scripts")]
        sys.path.insert(0, "/sentinel-not-the-scripts-dir")
        env_doc.EnvDocGenerator()
        assert sys.path[0] == str(ROOT / "scripts")
    finally:
        sys.path[:] = saved


def test_env_doc_write_nested_parents_and_tmp_replace(tmp_path, monkeypatch):
    env_doc = _env_doc_mod()
    doc_path = tmp_path / "a" / "b" / "env-switches.md"
    monkeypatch.setattr(env_doc, "DOC_PATH", doc_path)
    gen = env_doc.EnvDocGenerator()
    replaced: list[tuple[str, str]] = []
    real_replace = Path.replace

    def spy_replace(self, target):
        replaced.append((self.name, str(target)))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", spy_replace)
    assert gen.write() == doc_path
    assert doc_path.is_file()
    assert gen.write() == doc_path
    assert replaced == [("env-switches.md.tmp", str(doc_path)),
                        ("env-switches.md.tmp", str(doc_path))]
    assert sorted(p.name for p in doc_path.parent.iterdir()) == [
        "env-switches.md"]


def test_env_doc_encoding_arguments(tmp_path, monkeypatch):
    env_doc = _env_doc_mod()
    doc_path = tmp_path / "env-switches.md"
    monkeypatch.setattr(env_doc, "DOC_PATH", doc_path)
    gen = env_doc.EnvDocGenerator()
    writes: list = []
    real_write = Path.write_text

    def spy_write(self, data, *args, **kwargs):
        writes.append(kwargs.get("encoding", args[0] if args else None))
        return real_write(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", spy_write)
    gen.write()
    assert writes == ["utf-8"]
    current = doc_path.read_text(encoding="utf-8")
    assert current == gen.render()
    reads: list = []
    real_read = Path.read_text

    def spy_read(self, *args, **kwargs):
        reads.append(kwargs.get("encoding", args[0] if args else None))
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read)
    assert gen.is_current() is True
    assert reads == ["utf-8"]


def test_env_doc_render_synthetic_exact(monkeypatch):
    from devkit.env_doc import EnvDocGenerator

    gen = EnvDocGenerator()
    gen._registry = rs.EnvRegistry({
        "S_ONE": rs.Switch("S_ONE", "bool", True, "supply", "arm",
                           "hooks/x.py", "supply doc"),
        "P_ONE": rs.Switch("P_ONE", "int", 3, "protection", "operator",
                           "scripts/y.py", "protect doc"),
        "L_ONE": rs.Switch("L_ONE", "float", 0.5, "learning", "operator",
                           "scripts/z.py", "learn doc"),
        "O_ONE": rs.Switch("O_ONE", "str", "v", "ops", "operator",
                           "scripts/w.py", "ops | pipe\ndoc"),
        "H_ONE": rs.Switch("H_ONE", "str", "", "ops", "operator",
                           "scripts/h.py", "host doc", host_fact=True),
    })
    monkeypatch.setattr(rs, "ALLOWLIST_SITES", {})
    expected = "\n".join([
        "<!--",
        "GENERATED FILE — do not edit.",
        "Source: scripts/runtime_switches.py (the runtime-switch registry, "
        "the single source of",
        "truth). Regenerate with:",
        "  uv run python devkit/env_doc.py --write",
        "A registry change without a doc regen is a red test",
        "(tests/test_env_governance_1274.py, the doc <-> registry CI pin).",
        "-->",
        "# Environment variable reference",
        "",
        "Every declared runtime switch with its semantics, default, owning "
        "face",
        "and safety direction. Effective values may be steered per run; the",
        "`kunglao-status` panel and the loop startup line print the switches "
        "a",
        "run actually steers (the active-overrides face). Raw reads outside "
        "the",
        "registry are allowlisted below; anything else fails closed.",
        "",
        "Declared switches: 5 (1 host environment facts, 0 raw-read "
        "allowlist names).",
        "",
        "## supply — knowledge/context supply faces",
        "",
        "silence defaults ON: a missing supply face silently starves every "
        "rollout",
        "",
        "| Name | Type | Default | Declared | Owner | Semantics |",
        "|---|---|---|---|---|---|",
        "| `S_ONE` | bool | `True` | arm | `hooks/x.py` | supply doc |",
        "",
        "## protection — guards and bounds",
        "",
        "silence defaults ON: a missing guard is the failure it exists to "
        "prevent",
        "",
        "| Name | Type | Default | Declared | Owner | Semantics |",
        "|---|---|---|---|---|---|",
        "| `P_ONE` | int | `3` | operator | `scripts/y.py` | protect doc |",
        "",
        "## learning — learning-state and ablation faces",
        "",
        "silence defaults OFF: an arm that forgets to declare a learning "
        "switch would silently learn (or silently ablate) and contaminate "
        "every comparison read",
        "",
        "| Name | Type | Default | Declared | Owner | Semantics |",
        "|---|---|---|---|---|---|",
        "| `L_ONE` | float | `0.5` | operator | `scripts/z.py` | learn "
        "doc |",
        "",
        "## ops — timeouts, paths, host configuration",
        "",
        "no polarity rule; the default is documented per switch",
        "",
        "| Name | Type | Default | Declared | Owner | Semantics |",
        "|---|---|---|---|---|---|",
        "| `O_ONE` | str | `v` | operator | `scripts/w.py` | ops \\| pipe "
        "doc |",
        "",
        "## Host environment facts",
        "",
        "Declared so the raw-read scanner can prove the name is declared; "
        "the code MIRRORS the host environment through them — they are not "
        "operator steering dials and the overrides observer never lists "
        "them.",
        "",
        "| Name | Type | Owner | Semantics |",
        "|---|---|---|---|",
        "| `H_ONE` | str | `scripts/h.py` | host doc |",
        "",
        "## Raw-read allowlist",
        "",
        "Environment snapshots deliberately not routed through the "
        "registry; each call site owns its fallback semantics.",
        "",
        "| Name | Call sites | Reason |",
        "|---|---|---|",
        "",
    ])
    assert gen.render() == expected + "\n"


def test_env_doc_main_exact_messages(tmp_path, monkeypatch, capsys):
    env_doc = _env_doc_mod()
    doc_path = tmp_path / "env-switches.md"
    monkeypatch.setattr(env_doc, "DOC_PATH", doc_path)
    assert env_doc.main(["--write"]) == 0
    assert capsys.readouterr().out == f"env_doc: wrote {doc_path}\n"
    assert env_doc.main(["--check"]) == 0
    assert capsys.readouterr().out == (
        "env_doc: docs/env-switches.md is byte-current\n")
    doc_path.write_text("stale\n", encoding="utf-8")
    assert env_doc.main(["--check"]) == 1
    assert capsys.readouterr().err == (
        "env_doc: docs/env-switches.md is STALE — run "
        "uv run python devkit/env_doc.py --write\n")


def test_env_doc_main_help_and_required_flags(monkeypatch, capsys):
    env_doc = _env_doc_mod()
    monkeypatch.setenv("COLUMNS", "500")
    with pytest.raises(SystemExit) as ei:
        env_doc.main(["--help"])
    assert ei.value.code == 0
    out = capsys.readouterr().out
    assert ("regenerate/check the generated env reference doc "
            "(source: scripts/runtime_switches.py)") in out
    assert "regenerate docs/env-switches.md" in out
    assert ("exit 0 when the committed doc is byte-current, 1 when stale"
            ) in out
    with pytest.raises(SystemExit) as ei:
        env_doc.main([])
    assert ei.value.code == 2
    with pytest.raises(SystemExit) as ei:
        env_doc.main(["--write", "--check"])
    assert ei.value.code == 2
