#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_devkit_gitnexus_audit.py — GitNexus handoff/acceptance audit.

Pins the audit face (devkit/gitnexus_audit.py): diff-range and staged
symbol extraction, upstream caller / process blast radius from fixture
client JSON, caller-drift and symbol-not-found warnings, explicit
unavailable / stale-index degradation verdicts, worktree fallback to the
main-checkout index, Gate 5 receipt block presence (advisory first), and
the Gate 11 advisory leg.

Client fixtures mirror the captured CLI JSON shapes; no GitNexus CLI or
network is invoked by the audit tests (the client is injected).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEVKIT = ROOT / "devkit"
GC_DIR = DEVKIT / "gc"
for entry in (str(DEVKIT), str(GC_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import gitnexus_audit as ga  # noqa: E402
import gitnexus_client as gn  # noqa: E402
import quality_gates as qg  # noqa: E402
import subagent_review as sr  # noqa: E402


# --------------------------------------------------------------- fixtures

IMPACT_OK_JSON = """{
  "target": {"id": "Function:scripts/a.py:helper", "name": "helper",
             "type": "Function", "filePath": "scripts/a.py"},
  "direction": "upstream",
  "impactedCount": 2,
  "risk": "MEDIUM",
  "epistemic": "exact",
  "summary": {"direct": 2, "processes_affected": 1, "modules_affected": 1},
  "affected_processes": [
    {"id": "Process:RunFlow", "name": "RunFlow", "processType": "execution",
     "stepCount": 4}
  ],
  "byDepth": {
    "1": [
      {"depth": 1, "id": "Function:scripts/b.py:caller", "name": "caller",
       "filePath": "scripts/b.py", "relationType": "CALLS",
       "confidence": 0.9, "processes": []},
      {"depth": 1, "id": "Function:scripts/c.py:other", "name": "other",
       "filePath": "scripts/c.py", "relationType": "CALLS",
       "confidence": 0.8, "processes": []}
    ],
    "2": [
      {"depth": 2, "id": "Function:scripts/d.py:deep", "name": "deep",
       "filePath": "scripts/d.py", "relationType": "CALLS",
       "confidence": 0.7, "processes": []}
    ]
  }
}"""

IMPACT_NOT_FOUND_JSON = """{
  "error": "Target 'ghost' not found",
  "target": {"name": "ghost"},
  "direction": "upstream",
  "impactedCount": 0,
  "risk": "UNKNOWN"
}"""

IMPACT_REPO_MISSING_JSON = """{
  "error": "Repository \\"/x/wt\\" not found. Available: kunglao-agent (/x/main)",
  "target": {"name": "helper"},
  "direction": "upstream"
}"""

IMPACT_AMBIGUOUS_JSON = """{
  "status": "ambiguous",
  "message": "Found 2 symbols matching 'main'",
  "target": {"name": "main"},
  "direction": "upstream",
  "totalCandidates": 2,
  "impactedCount": 0,
  "risk": "UNKNOWN",
  "maxImpactedCount": 9,
  "maxRisk": "MEDIUM",
  "candidates": [
    {"uid": "Function:scripts/a.py:main", "name": "main",
     "kind": "Function", "filePath": "scripts/a.py", "line": 1}
  ]
}"""

DETECT_OK_TEXT = """Changes: 2 files, 3 symbols
Affected processes: 1
Risk level: medium

Changed symbols:
  Function helper → scripts/a.py
  Class Widget → scripts/a.py"""


def _raw_impact(fixture: str) -> dict:
    return json.loads(fixture)


class _FakeClient:
    """Injected audit client: returns captured CLI fixture JSON shapes."""

    def __init__(self, root: Path, impacts: dict | None = None, *,
                 runner: bool = True, detect_text: str = "No changes detected."):
        self.root = Path(root)
        self.impacts = impacts or {}
        self._runner = runner
        self.detect_text = detect_text

    def runner_present(self) -> bool:
        return self._runner

    def impact_probe(self, name: str, *, file_path: str = "", kind: str = "",
                     **kwargs) -> dict:
        raw = self.impacts.get((name, file_path))
        if raw is None:
            raw = _raw_impact(IMPACT_NOT_FOUND_JSON)
        return gn.GitNexusClient._normalize_impact(raw)

    def detect_changes_probe(self, scope: str = "compare", base_ref: str = "",
                             cwd: Path | None = None) -> dict:
        return gn.GitNexusClient._normalize_detect_changes(self.detect_text)


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    proc = subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _init_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "dev")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo, _git(repo, "rev-parse", "HEAD")


def _commit_files(repo: Path, files: dict[str, str],
                  deletes: tuple[str, ...] = ()) -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for rel in deletes:
        target = repo / rel
        if target.exists():
            target.unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    return _git(repo, "rev-parse", "HEAD")


BASE_MODULE = '''def helper() -> int:
    return 1


def ghost() -> int:
    return 2


class Widget:
    def render(self) -> str:
        return "a"
'''

CHANGED_MODULE = '''def helper() -> int:
    return 3


class Widget:
    def render(self) -> str:
        return "b"


def fresh() -> int:
    return 4
'''


def _write_index_meta(repo: Path, last_commit: str) -> None:
    meta = repo / ".gitnexus" / "meta.json"
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps({"lastCommit": last_commit}), encoding="utf-8")


# -------------------------------------------------------- extractor tests

def test_extractor_derives_changed_symbols_from_range(tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})

    diff = ga.DiffExtractor(repo).extract(base=base, head=head)

    assert diff.mode == "range"
    assert diff.changed_files == ("scripts/a.py",)
    found = {(s.qualname, s.kind, s.change) for s in diff.changed_symbols}
    assert ("helper", "Function", "modified") in found
    assert ("fresh", "Function", "added") in found
    assert ("ghost", "Function", "removed") in found
    assert ("Widget", "Class", "modified") in found
    assert ("Widget.render", "Method", "modified") in found


def test_extractor_derives_changed_symbols_from_staged(tmp_path: Path) -> None:
    repo, _base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    (repo / "scripts" / "a.py").write_text(CHANGED_MODULE, encoding="utf-8")
    _git(repo, "add", "scripts/a.py")

    diff = ga.DiffExtractor(repo).extract(staged=True)

    assert diff.mode == "staged"
    found = {(s.qualname, s.change) for s in diff.changed_symbols}
    assert ("helper", "modified") in found
    assert ("fresh", "added") in found
    assert ("ghost", "removed") in found


# ------------------------------------------------------------ audit tests

def test_audit_report_blast_radius_and_caller_drift_warning(
        tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(repo, head)
    client = _FakeClient(repo, {
        ("helper", "scripts/a.py"): _raw_impact(IMPACT_OK_JSON),
    }, detect_text=DETECT_OK_TEXT)

    report = ga.GitNexusAudit(repo, client=client).run(base=base)

    assert report["schema"] == "gitnexus-audit/1"
    assert report["verdict"] == "ok"
    assert report["summary"]["changed_symbols"] == 5
    assert report["summary"]["callers"] == 2
    assert report["summary"]["affected_processes"] == 1
    assert report["summary"]["risk"] == "MEDIUM"
    kinds = [w["kind"] for w in report["warnings"]]
    assert "caller_files_unchanged" in kinds
    drift = [w for w in report["warnings"]
             if w["kind"] == "caller_files_unchanged"]
    assert {w["caller_file"] for w in drift} == {"scripts/b.py", "scripts/c.py"}
    assert report["detect_changes"]["verdict"] == "ok"
    assert report["detect_changes"]["changed_symbols"] == 3
    assert report["degradation"] is None


def test_caller_file_or_test_change_suppresses_drift_warning(
        tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {
        "scripts/a.py": BASE_MODULE,
        "scripts/b.py": "def caller() -> int:\n    return 1\n",
        "scripts/c.py": "def other() -> int:\n    return 2\n",
        "tests/test_c.py": "def test_other() -> None:\n    assert True\n",
    })
    head = _commit_files(repo, {
        "scripts/a.py": CHANGED_MODULE,
        "scripts/b.py": "def caller() -> int:\n    return 3\n",
        "tests/test_c.py": (
            "def test_other() -> None:\n"
            "    assert True\n\n"
            "def test_drift() -> None:\n    assert other()\n"),
    })
    _write_index_meta(repo, head)
    client = _FakeClient(repo, {
        ("helper", "scripts/a.py"): _raw_impact(IMPACT_OK_JSON),
    })

    report = ga.GitNexusAudit(repo, client=client).run(base=base)

    drift = [w for w in report["warnings"]
             if w["kind"] == "caller_files_unchanged"]
    assert drift == [], drift


def test_symbol_not_found_warns_under_stale_index(tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(repo, base)
    client = _FakeClient(repo, {})

    report = ga.GitNexusAudit(repo, client=client).run(base=base)

    assert report["index"]["status"] == "stale"
    assert report["index"]["behind"] == 1
    assert report["verdict"] == "stale index"
    assert report["degradation"]["kind"] == "stale index"
    assert "--skip-agents-md" in report["recommendation"]
    missing = [w for w in report["warnings"]
               if w["kind"] == "symbol_not_found"]
    assert {w["symbol"] for w in missing} >= {"helper", "fresh"}
    assert report["summary"]["risk"] == "UNKNOWN"


def test_unavailable_when_runner_absent(tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(repo, head)
    client = _FakeClient(repo, runner=False, impacts={})

    report = ga.GitNexusAudit(repo, client=client).run(base=base)

    assert report["verdict"] == "unavailable"
    assert report["degradation"]["kind"] == "unavailable"
    assert report["reason"]
    assert report["summary"]["changed_symbols"] == 5
    assert report["summary"]["probes_unavailable"] == 5


def test_unavailable_when_probe_reports_repository_missing(
        tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(repo, head)
    missing = _raw_impact(IMPACT_REPO_MISSING_JSON)
    client = _FakeClient(repo, {
        ("helper", "scripts/a.py"): missing,
        ("fresh", "scripts/a.py"): missing,
        ("ghost", "scripts/a.py"): missing,
        ("Widget", "scripts/a.py"): missing,
        ("render", "scripts/a.py"): missing,
    })

    report = ga.GitNexusAudit(repo, client=client).run(base=base)

    assert report["verdict"] == "unavailable"
    assert "Repository" in report["reason"]
    assert report["summary"]["probes_unavailable"] == 5


def test_ambiguous_probe_warns_without_crashing(tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(repo, head)
    ambiguous = _raw_impact(IMPACT_AMBIGUOUS_JSON)
    client = _FakeClient(repo, {("helper", "scripts/a.py"): ambiguous})

    report = ga.GitNexusAudit(repo, client=client).run(base=base)

    amb = [w for w in report["warnings"]
           if w["kind"] == "symbol_ambiguous"]
    assert [w["symbol"] for w in amb] == ["helper"]
    assert report["summary"]["probes_ambiguous"] == 1


def test_worktree_fallback_to_main_checkout_index(tmp_path: Path) -> None:
    main_repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(main_repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(main_repo, head)
    worktree = tmp_path / "wt"
    _git(main_repo, "worktree", "add", "-q", "-b", "feat/x", str(worktree),
         head)
    (worktree / "scripts" / "a.py").write_text(
        CHANGED_MODULE + "\ndef extra() -> int:\n    return 5\n",
        encoding="utf-8")
    _git(worktree, "add", "scripts/a.py")
    _git(worktree, "commit", "-qm", "wt change")

    located_root, fallback = ga.IndexLocator(worktree).locate()

    assert fallback is True
    assert located_root == main_repo
    client = _FakeClient(located_root, {
        ("extra", "scripts/a.py"): _raw_impact(IMPACT_OK_JSON),
    })
    report = ga.GitNexusAudit(worktree, client=client).run(base=head)
    assert report["index"]["fallback"] is True
    assert Path(report["index"]["index_root"]) == main_repo
    assert report["index"]["status"] == "stale"
    assert report["verdict"] == "stale index"


# --------------------------------------------------- client parsing tests

def _client_with_output(monkeypatch, out: str, rc: int = 0) -> gn.GitNexusClient:
    client = gn.GitNexusClient(ROOT)
    monkeypatch.setattr(gn.GitNexusClient, "runner_present",
                        lambda self: True)

    class _Proc:
        returncode = rc
        stdout = out
        stderr = ""

    monkeypatch.setattr(gn.subprocess, "run", lambda *a, **k: _Proc())
    return client


def test_client_impact_probe_normalizes_ok_fixture(monkeypatch) -> None:
    client = _client_with_output(monkeypatch, IMPACT_OK_JSON)
    result = client.impact_probe("helper", file_path="scripts/a.py",
                                 kind="Function")
    assert result["verdict"] == "ok"
    assert result["risk"] == "MEDIUM"
    assert {c["name"] for c in result["direct"]} == {"caller", "other"}
    assert result["direct"][0]["kind"] == "Function"
    assert result["deeper_count"] == 1
    assert [p["name"] for p in result["processes"]] == ["RunFlow"]
    assert result["summary"]["processes_affected"] == 1


def test_client_impact_probe_classifies_failures(monkeypatch) -> None:
    not_found = _client_with_output(monkeypatch, IMPACT_NOT_FOUND_JSON)
    assert not_found.impact_probe("ghost")["verdict"] == "not-found"
    repo_missing = _client_with_output(monkeypatch, IMPACT_REPO_MISSING_JSON)
    assert repo_missing.impact_probe("helper")["verdict"] == "unavailable"
    ambiguous = _client_with_output(monkeypatch, IMPACT_AMBIGUOUS_JSON)
    assert ambiguous.impact_probe("main")["verdict"] == "ambiguous"
    broken = _client_with_output(monkeypatch, "not json", rc=1)
    assert broken.impact_probe("x")["verdict"] == "unavailable"


def test_client_detect_changes_parses_summary_text(monkeypatch) -> None:
    client = _client_with_output(monkeypatch, DETECT_OK_TEXT)
    parsed = client.detect_changes_probe("compare", base_ref="abc")
    assert parsed["verdict"] == "ok"
    assert parsed["changed_files"] == 2
    assert parsed["changed_symbols"] == 3
    assert parsed["affected_processes"] == 1
    assert parsed["risk"] == "MEDIUM"
    none = _client_with_output(monkeypatch, "No changes detected.")
    assert none.detect_changes_probe("staged")["verdict"] == "none"


# ---------------------------------------------------- receipt block tests

def test_receipt_block_validation_matrix() -> None:
    ok = ga.ReceiptAuditBlock({
        "verdict": "ok",
        "summary": {"changed_symbols": 2, "changed_files": 1},
        "warnings": []})
    assert ok.validate()[0] is True
    assert "ok" in ok.summary_line()
    stale = ga.ReceiptAuditBlock({"verdict": "stale index",
                                  "summary": {"changed_symbols": 1}})
    assert stale.validate()[0] is True
    unavail = ga.ReceiptAuditBlock({"verdict": "unavailable",
                                    "reason": "no index"})
    assert unavail.validate()[0] is True
    assert "no index" in unavail.summary_line()
    no_reason = ga.ReceiptAuditBlock({"verdict": "unavailable"})
    assert no_reason.validate()[0] is False
    bad_verdict = ga.ReceiptAuditBlock({"verdict": "meh"})
    assert bad_verdict.validate()[0] is False
    not_dict = ga.ReceiptAuditBlock(["x"])
    assert not_dict.validate()[0] is False


# --------------------------------------------------------- Gate 5 tests

def _review_dict(**extra) -> dict:
    payload = {
        "agent": "ghidra-light",
        "plan": "Audit changed symbols",
        "status_sync": "runs/worker-status-audit.md",
        "tools_used": ["scripts/re/pseudo_c_extractor.py"],
        "verified_by": "verifier-subagent-audit",
    }
    payload.update(extra)
    return payload


def _stage_repo(tmp_path: Path, files: list[str], review: dict | None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    for rel in files:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# content\n", encoding="utf-8")
    if review is not None:
        rev = repo / ".subagent-review"
        rev.mkdir(parents=True, exist_ok=True)
        (rev / "review.json").write_text(json.dumps(review),
                                         encoding="utf-8")
    _git(repo, "add", "-A")
    return repo


def _gate5(tmp_path: Path, files: list[str],
           review: dict | None) -> tuple[int, str]:
    repo = _stage_repo(tmp_path, files, review)
    original = sr.REPO_ROOT
    sr.REPO_ROOT = repo
    try:
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sr.check()
        return rc, out.getvalue() + err.getvalue()
    finally:
        sr.REPO_ROOT = original


def test_gate5_missing_audit_block_is_advisory_only(tmp_path: Path) -> None:
    rc, text = _gate5(tmp_path, ["scripts/a.py"], _review_dict())
    assert rc == 0, text
    assert "gitnexus" in text.lower()
    assert "advisory" in text.lower()


def test_gate5_surfaces_present_audit_block(tmp_path: Path) -> None:
    block = {
        "verdict": "ok",
        "summary": {"changed_files": 1, "changed_symbols": 1,
                    "callers": 2, "processes": 1, "risk": "MEDIUM",
                    "warnings": 1},
        "warnings": [{"kind": "caller_files_unchanged",
                      "message": "drift"}],
    }
    rc, text = _gate5(tmp_path, ["scripts/a.py"],
                      _review_dict(gitnexus_audit=block))
    assert rc == 0, text
    assert "gitnexus audit" in text.lower()
    assert "MEDIUM" in text
    assert "drift" in text


def test_gate5_surfaces_recorded_unavailability(tmp_path: Path) -> None:
    block = {"verdict": "unavailable", "reason": "no index for worktree"}
    rc, text = _gate5(tmp_path, ["scripts/a.py"],
                      _review_dict(gitnexus_audit=block))
    assert rc == 0, text
    assert "no index for worktree" in text


def test_gate5_rejects_malformed_audit_block(tmp_path: Path) -> None:
    rc, text = _gate5(tmp_path, ["scripts/a.py"],
                      _review_dict(gitnexus_audit={"verdict": "unavailable"}))
    assert rc == 2, text
    assert "gitnexus_audit" in text


def test_gate5_non_code_diff_no_advisory(tmp_path: Path) -> None:
    rc, text = _gate5(tmp_path, ["docs/guide.md"], _review_dict())
    assert rc == 0, text
    assert "advisory" not in text.lower()


# ------------------------------------------------------- Gate 11 advisory

def test_gate11_advisory_leg_prints_warnings_and_never_fails(
        tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    head = _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    _write_index_meta(repo, head)
    client = _FakeClient(repo, {
        ("helper", "scripts/a.py"): _raw_impact(IMPACT_OK_JSON),
    })

    leg = ga.AcceptanceAuditLeg(repo, base=base, client=client)
    report = leg.run(verbose=True)

    assert report["verdict"] == "ok"
    assert report["summary"]["changed_symbols"] == 5


def test_gate11_advisory_leg_degrades_loudly(tmp_path: Path, capsys) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    client = _FakeClient(repo, runner=False)

    leg = ga.AcceptanceAuditLeg(repo, base=base, client=client)
    report = leg.run(verbose=True)

    out = capsys.readouterr()
    text = out.out + out.err
    assert report["verdict"] == "unavailable"
    assert "unavailable" in text.lower()
    assert report["reason"]


def test_gate11_wiring_calls_advisory_leg(monkeypatch, capsys) -> None:
    calls: list[bool] = []

    class _StubLeg:
        def __init__(self, repo_root: Path, base: str | None = None):
            self.repo_root = repo_root

        def run(self, verbose: bool = True) -> dict:
            calls.append(verbose)
            print("  [warn] gitnexus audit: stub warning")
            return {"verdict": "stale index"}

    import gitnexus_audit as audit_mod
    monkeypatch.setattr(audit_mod, "AcceptanceAuditLeg", _StubLeg)
    assert qg._gate11_gitnexus_audit_advisory(verbose=False) is None
    out = capsys.readouterr()
    assert calls == [False]
    assert "stub warning" in out.out


def test_gate11_wiring_tolerates_leg_failure(monkeypatch, capsys) -> None:
    class _BoomLeg:
        def __init__(self, repo_root: Path, base: str | None = None):
            pass

        def run(self, verbose: bool = True) -> dict:
            raise OSError("git exploded")

    import gitnexus_audit as audit_mod
    monkeypatch.setattr(audit_mod, "AcceptanceAuditLeg", _BoomLeg)
    assert qg._gate11_gitnexus_audit_advisory(verbose=True) is None
    out = capsys.readouterr()
    text = out.out + out.err
    assert "unavailable" in text.lower()
    assert "git exploded" in text


# ------------------------------------------------------------- CLI tests

def test_cli_audit_reports_unavailable_without_index(tmp_path: Path) -> None:
    repo, base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    _commit_files(repo, {"scripts/a.py": CHANGED_MODULE})
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    proc = subprocess.run(
        [sys.executable, str(DEVKIT / "gitnexus_audit.py"), "audit",
         "--repo", str(repo), "--base", base, "--json"],
        capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "unavailable"
    assert report["reason"]
    assert report["degradation"]["kind"] == "unavailable"


def test_cli_audit_staged_extracts_symbols_before_degrading(
        tmp_path: Path) -> None:
    repo, _base = _init_repo(tmp_path, {"scripts/a.py": BASE_MODULE})
    (repo / "scripts" / "a.py").write_text(CHANGED_MODULE, encoding="utf-8")
    _git(repo, "add", "scripts/a.py")
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    proc = subprocess.run(
        [sys.executable, str(DEVKIT / "gitnexus_audit.py"), "audit",
         "--repo", str(repo), "--staged", "--json"],
        capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["input"]["mode"] == "staged"
    assert report["summary"]["changed_symbols"] == 5
    assert report["verdict"] == "unavailable"
    assert report["degradation"]["kind"] == "unavailable"
