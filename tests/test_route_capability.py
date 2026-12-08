# -*- coding: utf-8 -*-
"""tests/test_route_capability.py — issue #278 P4-b: scripts/route_capability.py contract.

Deterministic feature→capability router (same family as priority.py /
feature_probe.py / tool-search.py). Inputs: feature_probe JSON (via
--features-file or inline --features), claim context (--claim <id> [--register]
or --claim-text), optional --workspace for state reads. Output: JSON/text
{recommendation: {chain, confidence, alternatives}, rationale}. The router
creates NO new state files (#352 removed the --list-recipes catalog surface —
zero runtime consumers).

rollout-worker-topology (#1135): specialist claim routing is RETIRED — the
router emits NO worker recommendation (agent_type None for every claim and
feature set; kunglao-worker is the single rollout-chain executor, and the five
stage specialists are references/methods/ playbooks, never dispatchable
agents). Role agents are excluded from the specialist table even when their
frontmatter still carries a #310 triggers block.

Confidence formula (documented in the script docstring): max fired rule
strength + 0.05 per claim/feature corroboration, capped 0.95; exact-signal
0.9, structural 0.7-0.8, weak 0.6, tool-search fallback fixed 0.4.

Exit codes: 0 ok, 2 usage, 3 missing inputs.

All features fixtures are synthetic dicts in feature_probe output shape —
no binary fixtures on disk (same approach as test_feature_probe.py).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "route_capability.py"

X86 = {"machine": "AMD64", "overlay": False, "entropy": 5.0,
       "string_density": 0.2, "import_hints": []}
ARM = {"machine": "ARM64", "overlay": False, "entropy": 3.0,
       "string_density": 0.1, "import_hints": []}
NEUTRAL = {"machine": "ARM64", "overlay": False, "entropy": 1.0,
           "string_density": 0.0, "import_hints": []}


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace",
    )


def route_json(*args):
    r = run_cli(*args)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def write_register(tmp_path: Path, statement: str) -> Path:
    p = tmp_path / "claim-register.yaml"
    p.write_text(
        "claims:\n- id: C-1\n  status: OPEN\n"
        f"  statement: {statement}\n",
        encoding="utf-8",
    )
    return p


# ---------------------------------------------------------------------------
# routing rules
# ---------------------------------------------------------------------------

def test_x86_decrypt_claim_routes_crypto_decode():
    out = route_json("--features", json.dumps(X86),
                     "--claim-text", "decrypt the payload layer", "--json")
    chain = out["recommendation"]["chain"]
    assert "crypto-tool" in chain
    assert out["recommendation"]["confidence"] >= 0.6
    assert out["rationale"]


def test_go_markers_and_iat_intent():
    feats = dict(ARM, import_hints=["go.buildinfo", "runtime.main"])
    out = route_json("--features", json.dumps(feats),
                     "--claim-text", "recover iat", "--json")
    chain = out["recommendation"]["chain"]
    assert "languages:go" in chain
    assert any("iat" in r for r in out["rationale"])


def test_no_signals_falls_back_to_tool_search():
    out = route_json("--features", json.dumps(NEUTRAL),
                     "--claim-text", "analyze the file", "--json")
    assert out["recommendation"]["confidence"] == 0.4
    assert any("fallback" in r for r in out["rationale"])


def test_deterministic_two_runs_identical():
    args = ["--features", json.dumps(X86), "--claim-text", "decrypt", "--json"]
    a = run_cli(*args)
    b = run_cli(*args)
    assert a.returncode == b.returncode == 0
    assert a.stdout == b.stdout


# ---------------------------------------------------------------------------
# input plumbing
# ---------------------------------------------------------------------------

def test_features_file_input(tmp_path):
    p = tmp_path / "features.json"
    p.write_text(json.dumps(X86), encoding="utf-8")
    out = route_json("--features-file", str(p), "--claim-text", "decrypt",
                     "--json")
    assert "crypto-tool" in out["recommendation"]["chain"]


def test_claim_from_register(tmp_path):
    reg = write_register(tmp_path, "decrypt the payload")
    out = route_json("--features", json.dumps(X86), "--claim", "C-1",
                     "--register", str(reg), "--json")
    assert "crypto-tool" in out["recommendation"]["chain"]


# ---------------------------------------------------------------------------
# exit codes
# ---------------------------------------------------------------------------

def test_usage_conflicting_claim_inputs_exit_2():
    r = run_cli("--features", json.dumps(X86), "--claim", "C-1",
                "--claim-text", "decrypt")
    assert r.returncode == 2


def test_usage_missing_features_exit_2():
    r = run_cli("--claim-text", "decrypt")
    assert r.returncode == 2


def test_usage_invalid_inline_json_exit_2():
    r = run_cli("--features", "{not json", "--claim-text", "decrypt")
    assert r.returncode == 2


def test_missing_features_file_exit_3(tmp_path):
    r = run_cli("--features-file", str(tmp_path / "nope.json"),
                "--claim-text", "decrypt")
    assert r.returncode == 3


def test_missing_register_exit_3(tmp_path):
    r = run_cli("--features", json.dumps(X86), "--claim", "C-1",
                "--register", str(tmp_path / "nope.yaml"))
    assert r.returncode == 3


def test_unknown_claim_exit_3(tmp_path):
    reg = write_register(tmp_path, "decrypt")
    r = run_cli("--features", json.dumps(X86), "--claim", "C-99",
                "--register", str(reg))
    assert r.returncode == 3


# ---------------------------------------------------------------------------
# rollout-worker-topology (#1135): specialist claim routing RETIRED
# ---------------------------------------------------------------------------
# The five stage specialists are method playbooks under references/methods/
# (never dispatchable agents); the router emits NO worker recommendation —
# agent_type None for every claim and feature set. kunglao-worker is the
# single rollout-chain executor; role agents (kunglao-redteam /
# kunglao-settler / kunglao-init-worker / verdict-scorer) are excluded from
# the specialist table even when their frontmatter carries a triggers block.

# (features, claim_text) — every combo must yield agent_type None: the router
# recommends no worker whatever the specialist-shaped signals look like.
ROUTING_CASES = [
    (dict(ARM, import_hints=["go.buildinfo", "runtime.main"]),
     "analyze the binary"),
    ({"language": "Go"}, "identify functions"),
    (X86, "decompile and disassemble main"),
    (X86, "extract strings from the sample"),
    (dict(ARM, import_hints=["upx0", "upx1"]), "analyze the file"),
    (X86, "produce the final verdict"),
    (X86, "decompile the .NET assembly"),
    ({}, "定位页面 js 里 webhook 的签名参数生成逻辑"),
    (X86, "verify Authenticode 证书链"),
]


def test_the_router_recommends_no_worker_for_any_claim():
    for feats, claim_text in ROUTING_CASES:
        out = route_json("--features", json.dumps(feats),
                         "--claim-text", claim_text, "--json")
        assert out["agent_type"] is None, (
            f"features={feats!r} claim={claim_text!r} → "
            f"{out['agent_type']!r} — specialist claim routing is retired "
            f"(rollout-worker-topology: the router emits no worker "
            f"recommendation)")


def test_agent_type_no_signal_is_null():
    out = route_json("--features", json.dumps(NEUTRAL),
                     "--claim-text", "analyze the file", "--json")
    assert out["agent_type"] is None


def test_the_real_specialist_table_is_empty():
    """The repo's own agents/ yields NO specialist table: the five analysis
    specialists moved to references/methods/ playbooks and the role agents
    are excluded by name — the agenttype gate has nothing to enforce."""
    import route_capability
    table = route_capability.load_specialist_table(ROOT / "agents")
    assert table == [], (
        f"the specialist table must be empty after the retirement, got "
        f"{[e['name'] for e in table]}")


def test_role_agents_are_excluded_even_with_triggers(tmp_path):
    """The exclusion is BY NAME, not by the presence of a triggers block:
    a role-agent-named definition carrying a #310 triggers block stays out
    of the table (verdict-scorer keeps its historical block), while the
    mechanical parser keeps serving non-role fixture tables (the #751
    fixture tests depend on that)."""
    import route_capability
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "kunglao-redteam.md").write_text(
        "---\nname: kunglao-redteam\ntriggers:\n"
        "  pipeline_order: 1\n  intent:\n    must_any:\n    - decompile\n"
        "---\n# redteam\n", encoding="utf-8")
    (agents / "verdict-scorer.md").write_text(
        "---\nname: verdict-scorer\ntriggers:\n"
        "  pipeline_order: 9\n  intent:\n    must_any:\n    - verdict\n"
        "---\n# verdict\n", encoding="utf-8")
    (agents / "fixture-specialist.md").write_text(
        "---\nname: fixture-specialist\ntriggers:\n"
        "  pipeline_order: 2\n  intent:\n    must_any:\n    - unpack\n"
        "---\n# fixture\n", encoding="utf-8")
    table = route_capability.load_specialist_table(agents)
    names = [e["name"] for e in table]
    assert names == ["fixture-specialist"], (
        f"role agents must be excluded by name, got {names}")


# ---------------------------------------------------------------------------
# #352: --list-recipes catalog surface removed (absence guard)
# ---------------------------------------------------------------------------

def test_list_recipes_flag_removed():
    """#352: the recipe catalog surface is gone — the flag must not exist."""
    r = run_cli("--list-recipes", "--json")
    assert r.returncode == 2  # argparse: unrecognized argument
