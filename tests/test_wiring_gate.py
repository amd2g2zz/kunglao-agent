# -*- coding: utf-8 -*-
"""tests/test_wiring_gate.py — devkit/wiring_gate.py contract.

The gate reconciles the "built but never called" pathology: a new public
top-level function/class under scripts/ or hooks/ must have a caller
chain reaching a declared production entrypoint. Callers under tests/,
scripts/e2e/, experiments/ and scripts/mock_round_harness.py do not count.

Fixtures pin the shapes the issue names plus the degrade posture:
  * mock-only caller (the seed-intake-prior shape) fails;
  * a production caller chain through main()/CLI passes;
  * an attribute-chain call (module.func) passes;
  * tests-only callers fail;
  * classes follow the same rule, and the allowlist requires a
    rationale + issue ref;
  * an unresolvable base emits a recorded WARN instead of a silent pass;
  * staged mode reads the index, not the working tree.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
GATE = REPO_ROOT / "devkit" / "wiring_gate.py"

BASE_EVENT_LOOP = """\
def dispatch():
    return None


def main():
    return dispatch()


if __name__ == "__main__":
    main()
"""


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, check=check, errors="replace")


def _init_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    return root


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit_base(root: Path) -> None:
    _write(root, "scripts/event_loop.py", BASE_EVENT_LOOP)
    _write(root, "scripts/mock_round_harness.py", "def replay():\n    return None\n")
    _write(root, "scripts/e2e/checkpoints.py", "def checkpoint():\n    return None\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("KUNGLAO_DIFF_BASE", None)
    return subprocess.run(
        [sys.executable, str(GATE), "check", "--root", str(root), *args],
        capture_output=True, text=True, timeout=120, cwd=str(root),
        errors="replace", env=env)


def _out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (r.stderr or "")


def _mock_only_tree(root: Path) -> None:
    _write(root, "scripts/rlvr/priors.py", (
        "def seed_intake_prior(workspace):\n"
        "    return workspace\n"
    ))
    _write(root, "scripts/mock_round_harness.py", (
        "from rlvr.priors import seed_intake_prior\n"
        "\n"
        "def replay():\n"
        "    return seed_intake_prior(None)\n"
    ))


def test_mock_only_caller_does_not_satisfy_wiring(tmp_path: Path) -> None:
    """The seed-intake-prior shape: the only caller is the mock harness."""
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 1, _out(r)
    text = _out(r)
    assert "seed_intake_prior" in text
    assert "no production caller chain" in text


def test_production_caller_chain_passes(tmp_path: Path) -> None:
    """A chain through event_loop main() reaches a declared entrypoint."""
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    _write(root, "scripts/event_loop.py", (
        "from rlvr.priors import seed_intake_prior\n"
        "\n"
        "def dispatch():\n"
        "    return seed_intake_prior(None)\n"
        "\n"
        "def main():\n"
        "    return dispatch()\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    main()\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 0, _out(r)
    assert "[ok]" in _out(r) and "seed_intake_prior" in _out(r)


def test_attribute_call_chain_passes(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    _write(root, "scripts/event_loop.py", (
        "from rlvr import priors\n"
        "\n"
        "def dispatch():\n"
        "    return priors.seed_intake_prior(None)\n"
        "\n"
        "def main():\n"
        "    return dispatch()\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    main()\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 0, _out(r)


def test_tests_only_caller_does_not_count(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    _write(root, "tests/test_priors.py", (
        "from rlvr.priors import seed_intake_prior\n"
        "\n"
        "def test_seed():\n"
        "    assert seed_intake_prior(None) is None\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 1, _out(r)


def test_e2e_caller_does_not_count(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    _write(root, "scripts/e2e/checkpoints.py", (
        "from rlvr.priors import seed_intake_prior\n"
        "\n"
        "def checkpoint():\n"
        "    return seed_intake_prior(None)\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 1, _out(r)


def test_class_construction_follows_the_same_rule(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _write(root, "scripts/engine.py", (
        "class Engine:\n"
        "    def run(self):\n"
        "        return None\n"
    ))
    _write(root, "scripts/mock_round_harness.py", (
        "from engine import Engine\n"
        "\n"
        "def replay():\n"
        "    return Engine()\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 1, _out(r)
    assert "Engine" in _out(r)


def test_allowlist_entry_needs_rationale_and_issue_ref(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _write(root, "scripts/engine.py", (
        "class Engine:\n"
        "    def run(self):\n"
        "        return None\n"
    ))
    _write(root, "scripts/mock_round_harness.py", (
        "from engine import Engine\n"
        "\n"
        "def replay():\n"
        "    return Engine()\n"
    ))
    _write(root, "devkit/wiring-allowlist.json", json.dumps({
        "schema": "wiring-allowlist/1",
        "entries": [{
            "symbol": "scripts/engine.py::Engine",
            "rationale": "constructed by the runtime action map",
            "issue": "#999",
        }],
    }, indent=2))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 0, _out(r)
    assert "[allow]" in _out(r)

    _write(root, "devkit/wiring-allowlist.json", json.dumps({
        "schema": "wiring-allowlist/1",
        "entries": [{"symbol": "scripts/engine.py::Engine"}],
    }, indent=2))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 1, _out(r)
    assert "rationale" in _out(r)


def test_unresolvable_base_is_a_recorded_warn(tmp_path: Path) -> None:
    """No staged diff, no env base, no origin/dev -> WARN, never silent-pass."""
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    r = _run(root)
    assert r.returncode == 0, _out(r)
    text = _out(r)
    assert "[warn]" in text
    assert "did not run" in text


def test_staged_diff_is_the_default_base(tmp_path: Path) -> None:
    """With a staged change the gate reads the index even without origin/dev."""
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    _write(root, "tests/test_priors.py", (
        "from rlvr.priors import seed_intake_prior\n"
        "\n"
        "def test_seed():\n"
        "    assert seed_intake_prior(None) is None\n"
    ))
    _git(root, "add", "-A")
    r = _run(root)
    assert r.returncode == 1, _out(r)
    assert "seed_intake_prior" in _out(r)


def test_private_and_old_symbols_are_not_checked(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _write(root, "scripts/event_loop.py", (
        BASE_EVENT_LOOP
        + "\n\ndef _hidden_helper():\n"
        + "    return None\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 0, _out(r)


def test_new_cli_file_is_an_entrypoint(tmp_path: Path) -> None:
    """A new script with a __main__ guard is a production CLI face."""
    root = _init_repo(tmp_path)
    _commit_base(root)
    _write(root, "scripts/engine.py", (
        "def run_batch():\n"
        "    return None\n"
    ))
    _write(root, "scripts/batch_cli.py", (
        "from engine import run_batch\n"
        "\n"
        "def main():\n"
        "    return run_batch()\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    main()\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 0, _out(r)


def test_chain_through_an_intermediate_helper_passes(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    _commit_base(root)
    _mock_only_tree(root)
    _write(root, "scripts/event_loop.py", (
        "from rlvr.priors import seed_intake_prior\n"
        "\n"
        "def _call_prior():\n"
        "    return seed_intake_prior(None)\n"
        "\n"
        "def dispatch():\n"
        "    return _call_prior()\n"
        "\n"
        "def main():\n"
        "    return dispatch()\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    main()\n"
    ))
    r = _run(root, "--base", "HEAD")
    assert r.returncode == 0, _out(r)
