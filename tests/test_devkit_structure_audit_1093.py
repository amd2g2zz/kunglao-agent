# -*- coding: utf-8 -*-
"""tests/test_devkit_structure_audit_1093.py — structure audit (Issue 1093 —).

The audit has two axes measured against the repo's own stated limits
(files 800 max, functions <50 lines) and a ratchet:

  * maintainability — oversized files / functions, ranked by multiple;
  * reuse — AST-normalised duplicate groups (identifier / comment /
    string-literal insensitive, bodies >= 3 statements, scripts/ + hooks/),
    canonical-bypass ranked first, plus boilerplate measurement only.

Synthetic fixtures pin the gate contract: an oversized file, an oversized
function, a canonical-bypass duplicate, an axiom-pinned pair that must be
excluded with its reason, and the ratchet (baseline passes; new violation
fails). Real-tree cases pin the natural fixtures the issue names:
sha256_file, the local `warn` twins, and the _atomic_write redefinitions.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parent.parent
AUDIT = REPO / "devkit" / "structure_audit.py"
SCRIPTS = "scripts"
HOOKS = "hooks"


def _run(root: Path, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(AUDIT), *args, "--root", str(root)],
        capture_output=True, text=True, timeout=timeout, cwd=str(root),
        errors="replace")


def _run_real(*args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(AUDIT), *args],
        capture_output=True, text=True, timeout=timeout, cwd=str(REPO),
        errors="replace")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _oversized_source(lines: int) -> str:
    body = [f"PAD_{i} = {i}" for i in range(lines)]
    return "\n".join(body) + "\n"


def _long_function_source(lines: int) -> str:
    body = ["def long_runner():", "    value = 0"]
    body += [f"    value = value + {i}" for i in range(lines - 3)]
    body.append("    return value")
    return "\n".join(body) + "\n"


EXCLUSIONS = """\
schema: structure-exclusions/1
exclusions:
  - id: atomic-replace-fail-closed
    members:
      - hooks/atomic_a.py::write_state
      - hooks/atomic_b.py::write_state
    reason: "fail-closed axiom — os.replace is the atomic face; the rename
      ordering is load-bearing and the pair must not be merged"
"""


def _make_tree(tmp_path: Path, *, exclusions: bool = False) -> Path:
    root = tmp_path / "repo"
    (root / "devkit").mkdir(parents=True)
    (root / "tests").mkdir()
    _write(root / SCRIPTS / "_common.py", (
        "import hashlib\n"
        "\n"
        "def shared_digest(data):\n"
        "    h = hashlib.sha256()\n"
        "    h.update(data)\n"
        "    return h.hexdigest()\n"
        "\n"
        "def read_yaml(path):\n"
        "    text = open(path).read()\n"
        "    return text\n"
    ))
    _write(root / SCRIPTS / "dupe.py", (
        "import _common\n"
        "\n"
        "def shared_digest(payload):\n"
        "    d = hashlib.sha256()\n"
        "    d.update(payload)\n"
        "    return d.hexdigest()\n"
        "\n"
        "def read_yaml(p):\n"
        "    with open(p) as fh:\n"
        "        raw = fh.read()\n"
        "    return raw\n"
    ))
    _write(root / SCRIPTS / "oversized.py", _oversized_source(810))
    _write(root / SCRIPTS / "long_functions.py", _long_function_source(60))
    _write(root / HOOKS / "atomic_a.py", (
        "import os\n"
        "\n"
        "def write_state(path, text):\n"
        "    tmp = path.with_suffix('.tmp')\n"
        "    tmp.write_text(text)\n"
        "    os.replace(tmp, path)\n"
    ))
    _write(root / HOOKS / "atomic_b.py", (
        "import os\n"
        "\n"
        "def write_state(path, text):\n"
        "    tmp = path.with_suffix('.tmp')\n"
        "    tmp.write_text(text)\n"
        "    os.rename(tmp, path)\n"
    ))
    if exclusions:
        _write(root / "devkit" / "structure-exclusions.yaml", EXCLUSIONS)
    return root


def _scan_json(root: Path, *args: str) -> dict:
    r = _run(root, "scan", "--json", *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def _members(entry: dict) -> frozenset[str]:
    return frozenset(entry["members"])


# ---------- maintainability ----------

def test_scan_reports_oversized_file_with_multiple(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)

    payload = _scan_json(root)

    files = payload["maintainability"]["files"]
    hit = next(f for f in files if f["path"] == "scripts/oversized.py")
    assert hit["lines"] == 810
    assert hit["limit"] == 800
    assert hit["multiple"] == pytest.approx(810 / 800, rel=1e-3)
    assert payload["counts"]["files_over_limit"] == 1


def test_scan_reports_oversized_function_with_multiple(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)

    payload = _scan_json(root)

    functions = payload["maintainability"]["functions"]
    hit = next(f for f in functions if f["symbol"].endswith("long_runner"))
    assert hit["lines"] == 60
    assert hit["limit"] == 50
    assert hit["multiple"] == pytest.approx(60 / 50, rel=1e-3)
    assert payload["counts"]["functions_over_limit"] == 1


# ---------- reuse: canonical bypass ----------

def test_scan_ranks_canonical_bypass_duplicate_first(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)

    payload = _scan_json(root)

    ranked = payload["reuse"]["ranked"]
    group = next(e for e in ranked if e["kind"] == "duplicate_group"
                 and _members(e) == frozenset({
                     "scripts/_common.py::shared_digest",
                     "scripts/dupe.py::shared_digest"}))
    assert group["canonical_bypass"] is True
    assert "_common.py" in group["reason"]
    assert ranked[0]["canonical_bypass"] is True


def test_scan_reports_redefinition_of_shared_helper(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)

    payload = _scan_json(root)

    redef = next(e for e in payload["reuse"]["ranked"]
                 if e["kind"] == "redefinition"
                 and "scripts/dupe.py::read_yaml" in e["members"])
    assert redef["canonical_bypass"] is True
    assert "read_yaml" in redef["reason"]
    assert "_common.py" in redef["reason"]


def test_scan_ranks_no_plain_duplicate_before_a_canonical_bypass(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)
    _write(root / SCRIPTS / "plain_dup_a.py", (
        "def alpha(value):\n"
        "    first = value + 1\n"
        "    second = first * 2\n"
        "    return second\n"))
    _write(root / SCRIPTS / "plain_dup_b.py", (
        "def beta(item):\n"
        "    one = item + 1\n"
        "    two = one * 2\n"
        "    return two\n"))

    ranked = _scan_json(root)["reuse"]["ranked"]

    flags = [e["canonical_bypass"] for e in ranked]
    assert False in flags
    assert flags.index(False) > max(i for i, flag in enumerate(flags) if flag)


# ---------- axiom-pinned exclusions ----------

def test_axiom_pinned_pair_is_ranked_without_exclusion(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)

    payload = _scan_json(root)

    pair = frozenset({"hooks/atomic_a.py::write_state",
                      "hooks/atomic_b.py::write_state"})
    assert any(e["kind"] == "duplicate_group" and _members(e) == pair
               for e in payload["reuse"]["ranked"])


def test_axiom_pinned_pair_is_excluded_with_reason_not_ranked(tmp_path: Path) -> None:
    root = _make_tree(tmp_path, exclusions=True)

    payload = _scan_json(root)

    pair = frozenset({"hooks/atomic_a.py::write_state",
                      "hooks/atomic_b.py::write_state"})
    excluded = next(e for e in payload["reuse"]["excluded"]
                    if frozenset(e["members"]) == pair)
    assert "fail-closed" in excluded["reason"]
    assert not any(e["kind"] == "duplicate_group" and _members(e) == pair
                   for e in payload["reuse"]["ranked"])
    assert payload["counts"]["excluded_groups"] == 1


def test_exclusion_without_reason_fails_check(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)
    assert _run(root, "record").returncode == 0
    _write(root / "devkit" / "structure-exclusions.yaml", (
        "schema: structure-exclusions/1\n"
        "exclusions:\n"
        "  - id: missing-reason\n"
        "    members:\n"
        "      - hooks/atomic_a.py::write_state\n"
        "      - hooks/atomic_b.py::write_state\n"
        "    reason: ''\n"))

    r = _run(root, "check")

    assert r.returncode == 1
    assert "reason" in r.stdout + r.stderr


# ---------- ratchet ----------

def test_record_then_check_passes_on_the_baseline(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)

    recorded = _run(root, "record")
    checked = _run(root, "check")

    assert recorded.returncode == 0, recorded.stdout + recorded.stderr
    baseline = json.loads((root / "devkit" / "structure-baseline.json")
                          .read_text(encoding="utf-8"))
    assert baseline["schema"] == "structure-baseline/1"
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_check_fails_on_new_oversized_file(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)
    _run(root, "record")
    _write(root / SCRIPTS / "new_oversized.py", _oversized_source(820))

    r = _run(root, "check")

    assert r.returncode == 1
    assert "new_oversized.py" in r.stdout
    assert "oversized file" in r.stdout


def test_check_fails_on_new_long_function(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)
    _run(root, "record")
    _write(root / SCRIPTS / "new_long.py", _long_function_source(70))

    r = _run(root, "check")

    assert r.returncode == 1
    assert "new_long.py" in r.stdout
    assert "oversized function" in r.stdout


def test_check_fails_when_a_baselined_duplicate_group_gains_a_member(tmp_path: Path) -> None:
    root = _make_tree(tmp_path)
    _run(root, "record")
    _write(root / SCRIPTS / "dupe_third.py", (
        "import hashlib\n"
        "\n"
        "def shared_digest(blob):\n"
        "    digest = hashlib.sha256()\n"
        "    digest.update(blob)\n"
        "    return digest.hexdigest()\n"))

    r = _run(root, "check")

    assert r.returncode == 1
    assert "dupe_third.py::shared_digest" in r.stdout


# ---------- real tree: the natural fixtures the issue names ----------

@pytest.fixture(scope="module")
def real_scan() -> dict:
    r = _run_real("scan", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


def _group_containing(payload: dict, location: str) -> dict:
    return next(e for e in payload["reuse"]["ranked"]
                if e["kind"] == "duplicate_group"
                and location in e["members"])


def test_real_tree_reports_sha256_file_canonical_group(real_scan: dict) -> None:
    group = _group_containing(real_scan, "scripts/_common.py::sha256_file")

    assert group["canonical_bypass"] is True
    assert "scripts/evidence_certify.py::_sha256_file" in group["members"]
    assert "scripts/evidence_pin.py::sha256_file" in group["members"]


def test_real_tree_reports_warn_twins_as_canonical_bypass(real_scan: dict) -> None:
    group = _group_containing(real_scan, "scripts/kunglao-init.py::warn")

    assert group["canonical_bypass"] is True
    assert "kunglao_log" in group["reason"]
    assert "scripts/toolchain_install.py::warn" in group["members"]


def test_real_tree_reports_atomic_write_redefinitions(real_scan: dict) -> None:
    definitions = {m for e in real_scan["reuse"]["ranked"]
                   if e["kind"] == "redefinition" for m in e["members"]}

    assert "scripts/kunglao_record.py::_atomic_write" in definitions
    assert "scripts/policy_state.py::_atomic_write" in definitions
    assert "scripts/rlvr/route_ledger.py::_atomic_write" in definitions


def test_real_tree_check_passes_against_the_committed_baseline() -> None:
    r = _run_real("check")

    assert r.returncode == 0, r.stdout + r.stderr


def test_real_tree_measures_boilerplate_families(real_scan: dict) -> None:
    boiler = real_scan["boilerplate"]
    assert boiler["sys_path_preamble_files"] > 0
    assert boiler["workspace_builder_files"] > 0


def test_report_carries_no_design_pattern_score(real_scan: dict) -> None:
    def keys(node) -> set[str]:
        if isinstance(node, dict):
            out = set(node)
            for value in node.values():
                out |= keys(value)
            return out
        if isinstance(node, list):
            out = set()
            for value in node:
                out |= keys(value)
            return out
        return set()

    assert "score" not in keys(real_scan)
