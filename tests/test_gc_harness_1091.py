# -*- coding: utf-8 -*-
"""tests/test_gc_harness_1091.py — the gc-harness acceptance faces (Issue 1091 —).

Subprocess-fixture suite over devkit/gc/ (the test_gc_harness_735 pattern): a
tmp git repo carries the subject tree, and each leg is invoked through its own
CLI. Pins the four remaining faces:

  - index freshness: missing / stale / fresh index metadata is LABELLED on the
    report and a non-fresh index can never clear a symbol (downgrade, never an
    unlabelled verdict);
  - spec lifecycle: a change dir whose issue is CLOSED and which sits
    unarchived is reported, report-only (never moved, not even on --apply);
  - reconciliation: event kinds without producers, config keys without
    readers, and declared consumers whose file does not exist each report,
    while the wired counterparts stay silent;
  - semantic staleness: a prohibition / negative-ruling line is kept, never
    emitted as a deletion candidate.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HARNESS = REPO / "devkit" / "gc"


def _clean_git_env() -> dict:
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    return env


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, env=_clean_git_env(), check=check,
    )


def _harness(tmp_repo: Path, module: str, *args: str) -> subprocess.CompletedProcess:
    """Run devkit/gc/<module>.py with cwd inside tmp_repo."""
    return subprocess.run(
        [sys.executable, str(HARNESS / f"{module}.py"), *args],
        cwd=str(tmp_repo), capture_output=True, text=True,
        env=_clean_git_env(), timeout=180,
    )


def _write(repo: Path, rel: str, text: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _new_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "dev")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    return repo


def _code_repo(tmp_path: Path) -> Path:
    """One dispatch-witnessed module with exactly one zero-caller symbol."""
    repo = _new_repo(tmp_path)
    _write(repo, "scripts/subject.py",
           "def lonely(ws):\n    return ws\n")
    _write(repo, "skills/re/SKILL.md",
           "# fixture skill\n\nRun `scripts/subject.py`.\n")
    _commit(repo, "base")
    return repo


def _write_index_meta(repo: Path, commit: str) -> None:
    _write(repo, ".gitnexus/meta.json",
           json.dumps({"lastCommit": commit, "indexedAt": "2026-01-01T00:00:00Z"}))


def _snapshot(repo: Path) -> dict:
    out = {}
    for p in sorted(repo.rglob("*")):
        if ".git" in p.parts or not p.is_file():
            continue
        out[p.relative_to(repo).as_posix()] = hashlib.sha256(
            p.read_bytes()).hexdigest()
    return out


# ---------- face 1: index freshness gate ----------

def test_code_scan_labels_missing_index_metadata(tmp_path: Path) -> None:
    """No .gitnexus metadata for the scanned tree -> the report says so."""
    repo = _code_repo(tmp_path)

    r = _harness(repo, "code_gc", "scan", "--json")

    payload = json.loads(r.stdout)
    assert payload["index"]["status"] == "missing", payload["index"]
    assert "missing" in payload["index"]["label"]


def test_code_scan_labels_stale_index_with_behind_count(tmp_path: Path) -> None:
    """The index commit is a strict ancestor of HEAD -> stale + behind count."""
    repo = _code_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _write(repo, "scripts/later.py", "VALUE = 1\n")
    head = _commit(repo, "later")
    _write_index_meta(repo, base)

    r = _harness(repo, "code_gc", "scan", "--json")

    payload = json.loads(r.stdout)
    assert payload["index"]["status"] == "stale", payload["index"]
    assert payload["index"]["behind"] == 1
    assert payload["index"]["head"] == head
    assert payload["index"]["indexed_commit"] == base
    assert "stale" in payload["index"]["label"]


def test_code_scan_labels_fresh_index(tmp_path: Path) -> None:
    """Indexed commit == HEAD -> fresh; the label names both sides."""
    repo = _code_repo(tmp_path)
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _write_index_meta(repo, head)

    r = _harness(repo, "code_gc", "scan", "--json")

    payload = json.loads(r.stdout)
    assert payload["index"]["status"] == "fresh", payload["index"]
    assert payload["index"]["behind"] == 0
    assert "fresh" in payload["index"]["label"]


def test_stale_index_downgrades_gitnexus_evidence_on_every_verdict(tmp_path: Path) -> None:
    """A stale index may label evidence, never clear a symbol: the dead
    candidate carries gitnexus=skipped, never gitnexus=witness."""
    repo = _code_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _write(repo, "scripts/later.py", "VALUE = 1\n")
    _commit(repo, "later")
    _write_index_meta(repo, base)
    # a runner that WOULD witness, if the gate ever executed it
    sentinel = repo / ".probe-ran"
    _write(repo, ".gitnexus/run.cjs",
           "require('fs').writeFileSync(%r, 'x');"
           "console.log('1 incoming call');\n" % str(sentinel))

    r = _harness(repo, "code_gc", "scan", "--json")

    payload = json.loads(r.stdout)
    dead = [c for c in payload["candidates"] if c["symbol"] == "lonely"]
    assert dead, payload["candidates"]
    assert "gitnexus=skipped (index stale)" in dead[0]["evidence"]
    assert "gitnexus=witness" not in r.stdout
    assert not sentinel.exists(), "stale index probe was executed"


def test_class_a_gates_the_gitnexus_observer_on_freshness(tmp_path: Path) -> None:
    """Direct behavior pin: probe runs only on a fresh index; a witness from
    a stale index would otherwise clear a zero-caller symbol."""
    sys.path.insert(0, str(HARNESS))
    try:
        import code_gc as gc
    finally:
        sys.path.pop(0)
    facts = {"scripts/m.py": {"imports": set(), "names": set(),
                              "symbols": [("lonely", 1)]}}
    live = {"scripts/m.py": ("dispatch_surface", "skills/re/SKILL.md")}
    calls: list[str] = []

    def fake_probe(root, name):
        calls.append(name)
        return "witness", "a" * 40

    original = gc._gitnexus_probe
    gc._gitnexus_probe = fake_probe
    try:
        stale_cands, _ok, stale_tally, stale_notes = gc.class_a(
            tmp_path, live, facts, set(), {"status": "stale"})
        fresh_cands, _ok2, fresh_tally, _notes2 = gc.class_a(
            tmp_path, live, facts, set(), {"status": "fresh"})
    finally:
        gc._gitnexus_probe = original

    assert stale_cands and calls == ["lonely"]       # fresh pass probed once
    assert fresh_cands == []
    assert stale_tally["gitnexus"] == 0 and fresh_tally["gitnexus"] == 1
    assert "gitnexus=skipped (index stale)" in stale_cands[0]["evidence"]
    assert any("index stale" in n for n in stale_notes)


# ---------- face 2: spec lifecycle ----------

def _spec_repo(tmp_path: Path) -> Path:
    repo = _new_repo(tmp_path)
    _write(repo, "openspec/changes/issue-42-closed/proposal.md", "# closed\n")
    _write(repo, "openspec/changes/issue-43-open/proposal.md", "# open\n")
    _write(repo, "openspec/changes/no-number/proposal.md", "# unlinked\n")
    _commit(repo, "specs")
    return repo


def _states_file(tmp_path: Path, states: dict) -> Path:
    p = tmp_path / "issue-states.json"
    p.write_text(json.dumps(states), encoding="utf-8")
    return p


def test_spec_closed_issue_unarchived_change_is_lifecycle_candidate(tmp_path: Path) -> None:
    """CLOSED issue + change still in openspec/changes -> LIFECYCLE line."""
    repo = _spec_repo(tmp_path)
    states = _states_file(tmp_path, {"42": "CLOSED", "43": "OPEN"})

    r = _harness(repo, "spec_gc", "scan", "--issue-states", str(states))

    assert "LIFECYCLE: openspec/changes/issue-42-closed" in r.stdout, r.stdout
    assert "issue-43-open" not in r.stdout
    assert "no-number" not in r.stdout


def test_spec_open_issue_is_not_lifecycle_candidate(tmp_path: Path) -> None:
    """An OPEN issue is live work: no lifecycle line for its change."""
    repo = _spec_repo(tmp_path)
    states = _states_file(tmp_path, {"42": "OPEN", "43": "OPEN"})

    r = _harness(repo, "spec_gc", "scan", "--issue-states", str(states))

    assert "LIFECYCLE" not in r.stdout, r.stdout


def test_spec_lifecycle_never_moves_change_dirs_even_on_apply(tmp_path: Path) -> None:
    """Lifecycle is a report signal, not an archive action."""
    repo = _spec_repo(tmp_path)
    states = _states_file(tmp_path, {"42": "CLOSED", "43": "OPEN"})
    before = _snapshot(repo)

    r = _harness(repo, "spec_gc", "scan", "--apply", "--issue-states", str(states))

    assert "LIFECYCLE: openspec/changes/issue-42-closed" in r.stdout
    assert (repo / "openspec/changes/issue-42-closed/proposal.md").is_file()
    assert not (repo / "openspec/changes/archive/issue-42-closed").exists()
    assert _snapshot(repo) == before


# ---------- face 3: declaration <-> producer/consumer reconciliation ----------

RECON_TAXONOMY = '''EVENTS: dict[str, dict] = {
    "ok.event": {"severity": "info", "payload_schema": [],
                 "producer": "scripts/producer.py", "description": "wired"},
    "orphan.event": {"severity": "info", "payload_schema": [],
                     "producer": "scripts/producer.py",
                     "description": "declared, never emitted"},
    "pending.event": {"severity": "warn", "payload_schema": [],
                      "producer": "pending (no stage-1 emitter)",
                      "description": "declared pending"},
}
'''

RECON_PRODUCER = '''def emit(ws, kind, detail):
    return None


def run(ws):
    emit(ws, "ok.event", {})
'''

RECON_RUNNER = '''def run(doc):
    warm = doc.get("warm_up") or {}
    return warm.get("store_mode", "per-run")
'''

RECON_ARMS = '''schema: ws5-fixture/1
warm_up:
  store_mode: per-run
  store_file: posterior-store.jsonl
'''

RECON_MECHANISMS = '''schema: kunglao.mechanisms/1
mechanisms:
  - name: live
    entry: scripts/producer.py
    owner: scripts/producer.py
  - name: wake_gate
    entry: scripts/heartbeat_wake_gate.py
    owner: scripts/heartbeat_wake_gate.py
'''

RECON_WIRING = '''WIRE_UP_HOOK_WIRING = (
    ("PreToolUse", "Bash", "present_hook.py"),
    ("Stop", "", "missing_hook.py"),
)
'''


def _reconcile_repo(tmp_path: Path) -> Path:
    repo = _new_repo(tmp_path)
    _write(repo, "scripts/event_loop.py", RECON_TAXONOMY)
    _write(repo, "scripts/producer.py", RECON_PRODUCER)
    _write(repo, "scripts/eval_matrix_runner.py", RECON_RUNNER)
    _write(repo, "scripts/mechanisms.yaml", RECON_MECHANISMS)
    _write(repo, "scripts/wire_up_settings.py", RECON_WIRING)
    _write(repo, "docs/design/arms.yaml", RECON_ARMS)
    _write(repo, "hooks/present_hook.py", "VALUE = 1\n")
    _commit(repo, "reconcile fixture")
    return repo


def _reconcile_candidates(repo: Path) -> list[dict]:
    r = _harness(repo, "reconcile_gc", "scan", "--json")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["candidates"]


def test_reconcile_reports_event_kind_without_producer(tmp_path: Path) -> None:
    """A declared event kind no production file emits is reported; a wired
    kind stays silent."""
    repo = _reconcile_repo(tmp_path)

    cands = _reconcile_candidates(repo)

    orphans = [c for c in cands if c["class"] == "event_no_producer"]
    symbols = {c["symbol"] for c in orphans}
    assert {"orphan.event", "pending.event"} <= symbols, orphans
    assert "ok.event" not in symbols


def test_reconcile_reports_config_key_without_reader(tmp_path: Path) -> None:
    """A declared YAML leaf no production module reads is reported; the read
    sibling stays silent."""
    repo = _reconcile_repo(tmp_path)

    cands = _reconcile_candidates(repo)

    unread = [c for c in cands if c["class"] == "config_key_unread"]
    assert [c["symbol"] for c in unread] == ["warm_up.store_file"], unread
    assert "docs/design/arms.yaml" in unread[0]["path"]


def test_reconcile_reports_declared_consumer_that_does_not_exist(tmp_path: Path) -> None:
    """A mechanism entry / hook wiring row naming a missing file is reported;
    the resolvable row stays silent."""
    repo = _reconcile_repo(tmp_path)

    cands = _reconcile_candidates(repo)

    missing = [c for c in cands if c["class"] == "declared_consumer_missing"]
    names = " ".join(c["evidence"] for c in missing)
    assert "scripts/heartbeat_wake_gate.py" in names, missing
    assert "missing_hook.py" in names, missing
    assert "present_hook.py" not in names, missing
    assert not [c for c in missing if "scripts/producer.py" in c["evidence"]]


def test_reconcile_is_report_only(tmp_path: Path) -> None:
    """The leg has no --apply flag and writes nothing."""
    repo = _reconcile_repo(tmp_path)
    before = _snapshot(repo)

    r = _harness(repo, "reconcile_gc", "scan", "--json")

    assert r.returncode == 0, r.stderr
    assert _snapshot(repo) == before
    help_text = _harness(repo, "reconcile_gc", "scan", "--help")
    assert "--apply" not in help_text.stdout + help_text.stderr


# ---------- face 4: semantic staleness without keyword deletion ----------

SEMANTIC_DOC = """# ruling fixture

- critic 出局（不具备条件）。
- ε-greedy 只活在实验面，不加 critic。
critic drives the policy gradient update.
ε-greedy selects the next arm at runtime.
"""


def _semantic_repo(tmp_path: Path) -> Path:
    repo = _new_repo(tmp_path)
    _write(repo, "docs/design/ruling.md", SEMANTIC_DOC)
    _commit(repo, "semantic fixture")
    return repo


def test_semantic_keeps_prohibition_lines_out_of_candidates(tmp_path: Path) -> None:
    """A negative ruling mentioning a term is classified keep and never
    appears in the candidate list."""
    repo = _semantic_repo(tmp_path)

    r = _harness(repo, "semantic_gc", "scan", "--json")

    payload = json.loads(r.stdout)
    kept_lines = {k["line"] for k in payload["kept"]}
    candidate_lines = {c["line"] for c in payload["candidates"]}
    assert kept_lines == {3, 4}, payload
    assert candidate_lines == {5, 6}, payload
    assert all(k["classification"] == "prohibition" for k in payload["kept"])


def test_semantic_never_proposes_deleting_a_prohibition_line(tmp_path: Path) -> None:
    """No output path may suggest deletion; stale mentions are review-only."""
    repo = _semantic_repo(tmp_path)

    r = _harness(repo, "semantic_gc", "scan", "--json")

    payload = json.loads(r.stdout)
    assert all("delete" not in c["disposition"].lower()
               for c in payload["candidates"])
    assert all("review" in c["disposition"].lower()
               for c in payload["candidates"])
    text = _harness(repo, "semantic_gc", "scan")
    assert "delete" not in text.stdout.lower()
    help_text = _harness(repo, "semantic_gc", "scan", "--help")
    assert "--apply" not in help_text.stdout + help_text.stderr


def test_semantic_is_report_only(tmp_path: Path) -> None:
    """scan writes nothing."""
    repo = _semantic_repo(tmp_path)
    before = _snapshot(repo)

    r = _harness(repo, "semantic_gc", "scan", "--json")

    assert r.returncode == 0, r.stderr
    assert _snapshot(repo) == before


# ---------- the harvest umbrella carries the freshness label ----------

def test_harvest_reports_the_code_leg_index_status(tmp_path: Path) -> None:
    """The umbrella aggregate cannot hide a stale/missing index: the code
    leg's index block rides at the top level too."""
    repo = _code_repo(tmp_path)

    r = _harness(repo, "harvest", "--legs", "code")

    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload["index"]["status"] == "missing", payload.get("index")
