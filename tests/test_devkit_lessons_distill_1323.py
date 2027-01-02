#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_devkit_lessons_distill_1323.py — devkit/lessons_distill.py contract.

Pins the rare "meditate" distill pass of the dev learning loop (issue
1323): threshold gating, deterministic clustering of repeated lesson
classes, stale-entry pruning, proposal rendering (norm line / gate-pin
card / named principle), and the curated in-repo principles document
(devkit/docs/principles.md) with its consumption rule — a principle with
no resolvable consumed-by anchor is dropped at the next distill.

Also pins the "use" half of the loop: principles.md exists and is
referenced on the dispatch/handoff path of
devkit/docs/development-standard.md (sections 1, 2, 5, 11.7).

All ledger / principles / proposals fixtures live under tmp_path — the
real ~/.claude ledger and the committed principles.md are never written
by tests.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DISTILL = REPO_ROOT / "devkit" / "lessons_distill.py"
PRINCIPLES = REPO_ROOT / "devkit" / "docs" / "principles.md"
STANDARD = REPO_ROOT / "devkit" / "docs" / "development-standard.md"
README = REPO_ROOT / "devkit" / "README.md"
LEDGER_ENV = "KUNGLAO_LESSONS_LEDGER"

sys.path.insert(0, str(REPO_ROOT / "devkit"))
import lessons  # noqa: E402
import lessons_distill  # noqa: E402

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2
RC_DUE = 3

FIXED_NOW = "2027-01-02T00:00:00Z"
RECENT_TS = "2026-12-30T00:00:00Z"
STALE_TS = "2025-01-01T00:00:00Z"

GATE_TEXT = "ci baseline conflict on stacked merge"
NORM_TEXT = "force add blocked by gitignore rules"
PRINCIPLE_TEXT = "consumer wiring drift"
STALE_TEXT = "orphan obsolete flag note"
FRESH_TEXT = "unrelated fresh observation"


def _run(*argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(DISTILL), *argv],
        capture_output=True, text=True, timeout=60, cwd=REPO_ROOT,
        errors="replace", env=full_env)


def _seed(ledger: Path, rows: list[dict]) -> None:
    log = lessons.LessonsLog(ledger)
    for row in rows:
        log.append(**row)


def _fixture_rows() -> list[dict]:
    common = {"pipeline": "P1323", "issue": 1323}
    return [
        {**common, "kind": "defect-caught", "source": "ci",
         "text": GATE_TEXT, "ts": RECENT_TS},
        {**common, "pipeline": "P1324", "kind": "defect-caught",
         "source": "ci", "text": GATE_TEXT, "ts": RECENT_TS},
        {**common, "kind": "process-gap", "source": "review",
         "text": NORM_TEXT, "ts": RECENT_TS},
        {**common, "pipeline": "P1324", "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
        {**common, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
        {**common, "pipeline": "P1324", "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
        {**common, "kind": "idea", "source": "manual",
         "text": STALE_TEXT, "ts": STALE_TS},
        {**common, "kind": "idea", "source": "manual",
         "text": FRESH_TEXT, "ts": "2026-12-31T00:00:00Z"},
    ]


def _ledger_texts(ledger: Path) -> list[str]:
    log = lessons.LessonsLog(ledger)
    return [lesson.text for lesson in log.read()]


def _pass(ledger: Path, principles: Path, *extra: str,
          proposals: Path | None = None,
          env: dict | None = None) -> subprocess.CompletedProcess:
    argv = ["--ledger", str(ledger), "--now", FIXED_NOW,
            "--stale-days", "90", "--min-count", "2",
            *extra, "pass", "--principles", str(principles)]
    if proposals is not None:
        argv += ["--proposals", str(proposals)]
    return _run(*argv, env=env)


# ---------- clustering through the module API ----------

def test_clusters_group_repeated_classes_and_ignore_singletons(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    _seed(ledger, _fixture_rows())
    distiller = lessons_distill.LessonsDistiller(
        lessons.LessonsLog(ledger),
        now=datetime(2027, 1, 2, tzinfo=timezone.utc))

    clusters = distiller.clusters(distiller.read())

    assert [(cluster.key, cluster.size) for cluster in clusters] == [
        ("baseline-conflict-merge", 2),
        ("blocked-force-gitignore", 2),
        ("consumer-drift-wiring", 2),
    ]
    by_key = {cluster.key: cluster for cluster in clusters}
    assert by_key["baseline-conflict-merge"].proposal_kind == "gate"
    assert by_key["blocked-force-gitignore"].proposal_kind == "norm"
    assert by_key["consumer-drift-wiring"].proposal_kind == "principle"


def test_clusters_exact_duplicates_without_ascii_tokens(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    text = "合并前必须重验基线"
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "idea", "source": "manual",
         "text": text, "ts": RECENT_TS},
        {"pipeline": "P2", "issue": 2, "kind": "idea", "source": "manual",
         "text": text, "ts": RECENT_TS},
    ])
    distiller = lessons_distill.LessonsDistiller(
        lessons.LessonsLog(ledger),
        now=datetime(2027, 1, 2, tzinfo=timezone.utc))

    (cluster,) = distiller.clusters(distiller.read())

    assert cluster.size == 2
    assert cluster.proposal_kind == "principle"
    assert cluster.key.startswith("text-")


def test_min_count_filters_small_classes(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
        {"pipeline": "P2", "issue": 2, "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
    ])
    log = lessons.LessonsLog(ledger)
    now = datetime(2027, 1, 2, tzinfo=timezone.utc)

    assert lessons_distill.LessonsDistiller(log, min_count=2, now=now) \
        .clusters(log.read()) != ()
    assert lessons_distill.LessonsDistiller(log, min_count=3, now=now) \
        .clusters(log.read()) == ()


def test_stale_boundary_is_strictly_older_than_threshold(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    now = datetime(2027, 1, 2, 0, 0, 0, tzinfo=timezone.utc)
    exact = (now - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    older = (now - timedelta(days=90, seconds=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "idea", "source": "manual",
         "text": "exact boundary lesson", "ts": exact},
        {"pipeline": "P2", "issue": 2, "kind": "idea", "source": "manual",
         "text": "older boundary lesson", "ts": older},
    ])
    log = lessons.LessonsLog(ledger)
    distiller = lessons_distill.LessonsDistiller(
        log, stale_days=90, now=now)

    stale = distiller.stale_lessons(distiller.read())

    assert [lesson.text for lesson in stale] == ["older boundary lesson"]


def test_clusters_are_deterministic_for_identical_inputs(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    _seed(ledger, _fixture_rows())
    log = lessons.LessonsLog(ledger)
    now = datetime(2027, 1, 2, tzinfo=timezone.utc)

    first = lessons_distill.LessonsDistiller(log, now=now).plan().to_dict()
    second = lessons_distill.LessonsDistiller(log, now=now).plan().to_dict()

    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(
        second, sort_keys=True)


# ---------- status / candidates ----------

def test_status_reports_due_at_threshold(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    _seed(ledger, _fixture_rows()[:3])

    due = _run("--ledger", str(ledger), "--threshold", "3", "status")
    below = _run("--ledger", str(ledger), "--threshold", "4", "status")

    assert due.returncode == RC_DUE
    assert "due" in due.stdout.lower()
    assert "3" in due.stdout
    assert below.returncode == RC_PASS
    assert "due" in below.stdout.lower()


def test_candidates_prints_deterministic_json_and_makes_no_writes(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    _seed(ledger, _fixture_rows())
    before = ledger.read_bytes()

    first = _run("--ledger", str(ledger), "--threshold", "20",
                 "--stale-days", "90", "--now", FIXED_NOW, "candidates")
    second = _run("--ledger", str(ledger), "--threshold", "20",
                  "--stale-days", "90", "--now", FIXED_NOW, "candidates")

    assert first.returncode == RC_PASS
    assert first.stdout == second.stdout
    doc = json.loads(first.stdout)
    assert doc["schema"] == "dev-lessons-distill/1"
    assert doc["lessons"] == 8
    assert doc["threshold"] == 20
    assert doc["due"] is False
    assert [row["text"] for row in doc["stale"]] == [STALE_TEXT]
    assert [cluster["key"] for cluster in doc["clusters"]] == [
        "baseline-conflict-merge", "blocked-force-gitignore",
        "consumer-drift-wiring"]
    assert {cluster["proposal_kind"] for cluster in doc["clusters"]} == {
        "gate", "norm", "principle"}
    assert ledger.read_bytes() == before


# ---------- the distill pass on a seeded fixture ledger ----------

def test_pass_produces_principles_proposals_and_prunes_stale(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    proposals = tmp_path / "proposals.md"
    _seed(ledger, _fixture_rows())

    r = _pass(ledger, principles, "--threshold", "8",
              proposals=proposals)

    assert r.returncode == RC_PASS, r.stdout + r.stderr
    kept = _ledger_texts(ledger)
    assert STALE_TEXT not in kept
    assert FRESH_TEXT in kept
    assert len(kept) == 7

    doc = principles.read_text(encoding="utf-8")
    assert "dropped at the next distill" in doc
    assert "consumed-by:" in doc
    assert PRINCIPLE_TEXT in doc
    assert "consumer-drift-wiring" in doc
    assert "pending" in doc

    proposed = proposals.read_text(encoding="utf-8")
    assert "baseline-conflict-merge" in proposed
    assert "GATE/PIN CARD" in proposed.upper()
    assert "blocked-force-gitignore" in proposed
    assert "norm line" in proposed.lower()
    assert "development-standard.md" in proposed
    assert "consumer-drift-wiring" in proposed
    assert "named principle" in proposed.lower()
    assert NORM_TEXT in proposed and GATE_TEXT in proposed


def test_pass_prints_proposals_when_no_proposals_path(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    _seed(ledger, _fixture_rows())

    r = _pass(ledger, principles, "--threshold", "8")

    assert r.returncode == RC_PASS
    assert "GATE/PIN CARD" in r.stdout.upper()
    assert "baseline-conflict-merge" in r.stdout


def test_pass_refuses_below_threshold_and_writes_nothing(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    proposals = tmp_path / "proposals.md"
    _seed(ledger, _fixture_rows()[:2])
    before = ledger.read_bytes()

    r = _pass(ledger, principles, "--threshold", "3",
              proposals=proposals)

    assert r.returncode == RC_REFUSE
    assert "threshold" in r.stdout.lower()
    assert ledger.read_bytes() == before
    assert not principles.exists()
    assert not proposals.exists()


def test_next_pass_drops_unconsumed_principles_and_keeps_consumed(tmp_path):
    repo_root = tmp_path / "repo"
    anchor = repo_root / "devkit" / "docs" / "development-standard.md"
    anchor.parent.mkdir(parents=True)
    anchor.write_text("# standard\n", encoding="utf-8")
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
        {"pipeline": "P2", "issue": 2, "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
    ])
    principles.write_text(
        "# Principles — distilled devkit lessons\n\n"
        "1. Keep ratchets green — consumed-by: "
        "devkit/docs/development-standard.md\n"
        "2. Nobody wired this — consumed-by: pending\n"
        "3. Broken anchor — consumed-by: devkit/docs/missing.md\n",
        encoding="utf-8")

    r = _run("--ledger", str(ledger), "--threshold", "2",
             "--now", FIXED_NOW, "--stale-days", "90", "--min-count", "2",
             "pass", "--principles", str(principles),
             "--repo-root", str(repo_root))

    assert r.returncode == RC_PASS, r.stdout + r.stderr
    doc = principles.read_text(encoding="utf-8")
    assert "Keep ratchets green" in doc
    assert "Nobody wired this" not in doc
    assert "Broken anchor" not in doc
    assert "dropped=2" in r.stdout


def test_dropped_principle_is_suppressed_on_later_passes(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
        {"pipeline": "P2", "issue": 2, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
    ])
    first = _pass(ledger, principles, "--threshold", "2")
    assert first.returncode == RC_PASS
    assert PRINCIPLE_TEXT in principles.read_text(encoding="utf-8")

    second = _pass(ledger, principles, "--threshold", "2")
    assert second.returncode == RC_PASS
    doc = principles.read_text(encoding="utf-8")
    assert PRINCIPLE_TEXT not in doc
    assert "dropped=1" in second.stdout and "added=0" in second.stdout
    assert "<!-- dropped-classes: consumer-drift-wiring -->" in doc

    third = _pass(ledger, principles, "--threshold", "2")
    assert third.returncode == RC_PASS
    assert PRINCIPLE_TEXT not in principles.read_text(encoding="utf-8")
    assert "added=0" in third.stdout

    lessons.LessonsLog(ledger).replace([
        lessons.Lesson.build(
            ts=RECENT_TS, pipeline="P1", issue=1, kind="idea",
            source="manual", text=FRESH_TEXT),
    ])
    cleared = _pass(ledger, principles, "--threshold", "1")
    assert cleared.returncode == RC_PASS
    assert "<!-- dropped-classes:" not in principles.read_text(
        encoding="utf-8")

    _seed(ledger, [
        {"pipeline": "P2", "issue": 2, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
        {"pipeline": "P3", "issue": 3, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
    ])
    revived = _pass(ledger, principles, "--threshold", "2")
    assert revived.returncode == RC_PASS
    assert PRINCIPLE_TEXT in principles.read_text(encoding="utf-8")


def test_consumed_anchor_must_be_a_repo_file(tmp_path):
    repo_root = tmp_path / "repo"
    (repo_root / "devkit" / "docs").mkdir(parents=True)
    (repo_root / "devkit" / "docs" / "development-standard.md").write_text(
        "# standard\n", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("# outside\n", encoding="utf-8")
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
        {"pipeline": "P2", "issue": 2, "kind": "process-gap",
         "source": "review", "text": NORM_TEXT, "ts": RECENT_TS},
    ])
    principles.write_text(
        "# Principles\n\n"
        "1. Directory anchor — consumed-by: devkit\n"
        "2. Dot anchor — consumed-by: .\n"
        "3. Escape anchor — consumed-by: ../outside.md\n"
        f"4. Abs anchor — consumed-by: {outside}\n"
        "5. Real file — consumed-by: devkit/docs/development-standard.md\n",
        encoding="utf-8")

    r = _run("--ledger", str(ledger), "--threshold", "2",
             "--now", FIXED_NOW, "--stale-days", "90", "--min-count", "2",
             "pass", "--principles", str(principles),
             "--repo-root", str(repo_root))

    assert r.returncode == RC_PASS
    doc = principles.read_text(encoding="utf-8")
    assert "Real file" in doc
    for dropped_label in ("Directory anchor", "Dot anchor", "Escape anchor",
                          "Abs anchor"):
        assert dropped_label not in doc
    assert "dropped=4" in r.stdout


def test_min_count_one_is_a_usage_error(tmp_path):
    r = _run("--ledger", str(tmp_path / "lessons.ndjson"),
             "--min-count", "1", "candidates")

    assert r.returncode == RC_UNVERIFIABLE
    assert "min-count" in r.stderr.lower()


def test_pass_does_not_duplicate_an_already_kept_class(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    principles = tmp_path / "principles.md"
    _seed(ledger, [
        {"pipeline": "P1", "issue": 1, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
        {"pipeline": "P2", "issue": 2, "kind": "idea", "source": "manual",
         "text": PRINCIPLE_TEXT, "ts": RECENT_TS},
    ])
    principles.write_text(
        "# Principles — distilled devkit lessons\n\n"
        "1. Consumer wiring check [class: consumer-drift-wiring] — "
        "consumed-by: devkit/docs/development-standard.md\n",
        encoding="utf-8")

    r = _pass(ledger, principles, "--threshold", "2")

    assert r.returncode == RC_PASS
    doc = principles.read_text(encoding="utf-8")
    assert doc.count("consumer-drift-wiring") == 1


# ---------- boundaries ----------

def test_malformed_ledger_exits_unverifiable(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    ledger.write_text("not-json\n", encoding="utf-8")

    for action in ("status", "candidates"):
        r = _run("--ledger", str(ledger), action)
        assert r.returncode == RC_UNVERIFIABLE
    r = _pass(ledger, tmp_path / "principles.md", "--threshold", "1")
    assert r.returncode == RC_UNVERIFIABLE


def test_env_override_is_read_by_distill(tmp_path):
    ledger = tmp_path / "env-lessons.ndjson"
    _seed(ledger, _fixture_rows()[:2])

    r = _run("--threshold", "2", "status", env={LEDGER_ENV: str(ledger)})

    assert r.returncode == RC_DUE


def test_help_lists_commands():
    r = _run("--help")

    assert r.returncode == RC_PASS
    for command in ("status", "candidates", "pass"):
        assert command in r.stdout


# ---------- use: in-repo principles doc + dispatch/handoff pins ----------

def test_principles_doc_is_curated_and_states_consumption_rule():
    assert PRINCIPLES.is_file()
    text = PRINCIPLES.read_text(encoding="utf-8")
    assert "dropped at the next distill" in text
    assert "consumed-by" in text
    assert "Updated ONLY by" in text or "updated only by" in text
    entries = lessons_distill.PrinciplesDoc(PRINCIPLES, REPO_ROOT).entries()
    for entry in entries:
        assert entry.consumed_by, f"unconsumed principle entry: {entry}"


def test_principles_referenced_on_dispatch_and_handoff_path():
    standard = STANDARD.read_text(encoding="utf-8")
    section1 = standard.split("## 1.", 1)[1].split("## 2.", 1)[0]
    section2 = standard.split("## 2.", 1)[1].split("## 3.", 1)[0]
    section5 = standard.split("## 5.", 1)[1].split("## 6.", 1)[0]
    section117 = standard.split("### 11.7", 1)[1].split("## 见", 1)[0]
    assert "devkit/docs/principles.md" in section1
    accept_row = [line for line in section2.splitlines()
                  if "**接**" in line]
    assert accept_row and "principles.md" in accept_row[0]
    assert "principles.md" in section5
    for token in ("devkit/lessons.py", "devkit/lessons_distill.py",
                  "devkit/docs/principles.md", "capture", "distill",
                  "ruminate", "use"):
        assert token in section117, token
    readme = README.read_text(encoding="utf-8")
    for token in ("lessons.py", "lessons_distill.py", "principles.md"):
        assert token in readme


def test_principles_constant_points_at_the_repo_doc():
    assert lessons_distill.PRINCIPLES_REL == Path("devkit") / "docs" / "principles.md"
    assert REPO_ROOT / lessons_distill.PRINCIPLES_REL == PRINCIPLES


def test_defaults_are_calibrated_to_the_repo_cadence():
    """Calibrated on the repo's own merge history (48 PRs in the 18 days
    to 2027-01-02, ~2.7/day; a campaign phase 4-9 days): a 7-day stale
    horizon (~19 merges, one full week) and a 12-lesson distill threshold
    (~one phase's low-end capture at 1-3 lessons per closeout)."""
    assert lessons_distill.DEFAULT_STALE_DAYS == 7
    assert lessons_distill.DEFAULT_THRESHOLD == 12
    assert lessons_distill.DEFAULT_MIN_COUNT == 2
