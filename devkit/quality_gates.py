#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""quality_gates.py — multi-gate quality framework runner (cross-platform, #463).

Runs the registered quality gates (Requirement Correctness / Regression
Safety / Engineering Quality / Test Effectiveness / Subagent Review /
Agents Contract / Doc Sync / Governance Binding / Discovery Face /
Liveness / Hygiene Battery) against the current working tree. The GATES registry
below is the single source of truth for the gate count — docstrings and
hook templates must not hardcode a number that can drift (G-class
lesson, #498). Exit 0 only if all gates pass. Fault-injection fixtures
are Phase 2 (documented, not yet automated here — see
devkit/docs/quality_gates.md "故障注入").

Cross-platform: pure Python stdlib + optional `mutmut` for Gate 4. No
bash-only constructs so it runs identically on Windows / Linux / macOS.

Usage:
  uv run python devkit/quality_gates.py            # all registered gates
  uv run python devkit/quality_gates.py 1 2        # only gates 1 + 2
  uv run python devkit/quality_gates.py --quiet    # terse mode

Exit codes: 0 = all pass; 1 = at least one gate failed; 2 = usage.

Per devkit/docs/quality_gates.md: 覆盖率与测试数是观测不是门槛 — this script
reports them but does NOT fail on coverage %.

Gate semantics:
  1. Requirement Correctness — contract modules present + importable
     (scripts/decision_pending.py, init_state.py, log_setup.py). Catches
     "feature X shipped but its module is missing".
  2. Regression Safety — `pytest -q` must exit 0. Baseline failures
     are tracked separately (devkit/docs/defect_escape_rate.md).
  3. Engineering Quality — `pytest --collect-only -q` must succeed
     (import errors, syntax errors, missing modules all fail), and three
     devkit checks must pass: the structure ratchet
     (devkit/structure_audit.py, Issue 1093 —) — maintainability + reuse
     findings are ranked report-only while NEW debt beyond
     devkit/structure-baseline.json fails; the compat-residue ratchet
     (devkit/compat_residue.py) — no file may rise above its recorded
     backward-compat marker count; and the wiring gate
     (devkit/wiring_gate.py) — new public scripts/hooks symbols must reach
     a production entrypoint or ride the audit allowlist.
  4. Test Effectiveness — a committed, FRESH mutation baseline exists
     (devkit/mutation-baseline.json, recorded by
     devkit/mutation_baseline.py --record, #663): schema valid, real
     totals with zero not-checked mutants, score >= MUTATION_SCORE_FLOOR
     (0.7), base_commit an ancestor of HEAD, age within
     MUTATION_BASELINE_MAX_AGE_DAYS. A missing, stale, or sub-floor
     artifact FAILS — tool availability alone is not evidence.
  5. Subagent Review — execution-layer maker-checker evidence: commits
     touching domain paths need a valid .subagent-review/*.json
     (devkit/subagent_review.py, #462).
  6. Agents Contract — definition-layer twin of Gate 5: agents/*.md
     must declare the 3-element contract (plan-to-execute / status-sync
     / tool-discovery) via structural markers (devkit/agents_lint.py,
     #492).
  7. Doc Sync — writing-layer drift guard: numeric gate-count claims on
     the devkit/workflows face, un-re-pinned references/ edits,
     unregistered new scripts, ext-index inconsistency, and rlvr
     declared-module consumer truth (a module named in the facade with
     no consumer outside the package fails — registration alone is not
     liveness) (devkit/doc_sync.py, #446 + #476 + #989).
  8. Governance Binding — machine-binds governance WORDING to code
     (#867): (a) deprecated live callers via scripts/retirement_gate.py
     (baseline ratchet); (b) SKILL.md-taught kunglao_dispatch envelope
     samples must parse through hooks/lib_kunglao.py:parse_dispatch_json;
     (c) evals/*.json must not pin DEPRECATED-module behavior; (d)
     instruction surfaces (skills/, agents/, references/) must not teach
     a nonexistent script, a DEPRECATED module, or a tombstoned skill
     name (devkit/governance_binding.py + devkit/instruction_refs.py).
  9. Discovery Face — machine-binds tool DECLARATION (#866): every
     tools/ __main__ CLI must be discoverable in the same change that
     adds it — a tools/_INDEX.yaml registry row AND a SKILL teaching
     mention or references/ entry — with a baseline ratchet for
     pre-gate debt (devkit/discovery_gate.py,
     devkit/.discovery-gate-baseline.txt; disposition via PR 866-b).
  10. Liveness — the ledger fingerprints that prove system faces FIRED,
     not just compile (devkit/liveness_gate.py).
  11. Hygiene Battery — the CI lint-hygiene command set executed
     locally: formal-content hygiene, silent-except, invocation
     hygiene, dependency surface, formal-code markers, ruff, CI YAML
     selfcheck, release manifest/CLI, global-rule subset, and
     structural integrity (devkit/hygiene_battery.py), followed by the
     advisory GitNexus audit leg over the branch diff
     (devkit/gitnexus_audit.py; warnings and degradation verdicts are
     printed, never fail the gate).
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

# Contract surfaces (modules that MUST exist for the product to function)
CONTRACT_MODULES = ("decision_pending", "init_state", "log_setup")

# Gate 4 (#663): the committed mutation-baseline artifact and its
# staleness bound. Recorded by devkit/mutation_baseline.py --record; the
# gate reads the artifact — it never trusts availability.
MUTATION_BASELINE_REL = Path("devkit") / "mutation-baseline.json"
MUTATION_BASELINE_SCHEMA = "mutation-baseline/1"
MUTATION_BASELINE_MAX_AGE_DAYS = 90
#: The floor a recorded baseline must clear (owner ruling 2026-10-10:
#: a score under 0.7 is not evidence of test effectiveness).
MUTATION_SCORE_FLOOR = 0.7
#: Production source roots the Gate-4 scope face covers: a branch that
#: changes a python source file must carry it in the mutation baseline's
#: mutate set (the 2026-10-10 single-file baseline hollowed Gate 4 out —
#: every later change went un-mutation-tested for 76 days under a green
#: gate; the scope face is the fix that makes the hole impossible).
GATE4_SOURCE_ROOTS = ("scripts", "hooks", "devkit", "tools")


def _gate1_requirement_correctness(verbose: bool = True) -> bool:
    """Contract modules present + importable from scripts/.

    Catches: feature shipped without its module, broken __init__,
    syntax errors in any contract module. Does NOT catch semantic
    wrongness — that's covered by Gate 2 (regression tests).
    """
    scripts_dir = REPO_ROOT / "scripts"
    if not scripts_dir.is_dir():
        print(f"  [fail] scripts/ directory missing at {scripts_dir}",
              file=sys.stderr)
        return False
    missing: list[str] = []
    for name in CONTRACT_MODULES:
        spec = importlib.util.find_spec(name)
        if spec is None:
            direct = scripts_dir / f"{name}.py"
            if not direct.is_file():
                missing.append(name)
    if missing:
        print(f"  [fail] contract modules missing: {missing}",
              file=sys.stderr)
        return False
    if verbose:
        print(f"  [ok] contract modules present: "
              f"{', '.join(CONTRACT_MODULES)}")
    return True


def _gate2_regression_safety(verbose: bool = True) -> bool:
    """Full pytest must exit 0.

    Uses `pytest -q` with --junitxml so the observation step has data
    to parse. Honors PYTEST_ADDOPTS if the user has set it.
    """
    junit_path = REPO_ROOT / ".pytest-result.xml"
    cmd = [sys.executable, "-m", "pytest", "-q",
           "--junitxml", str(junit_path)]
    if verbose:
        print(f"  [run] {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=REPO_ROOT)
    return r.returncode == 0


def _gate3_engineering_quality(verbose: bool = True) -> bool:
    """`pytest --collect-only` must succeed, then the devkit ratchets.

    Cheapest signal for "all modules import cleanly". Import errors /
    syntax errors / missing modules all fail here before any test runs.

    Issue 1093 — the same gate carries the structure audit's ratchet
    (devkit/structure_audit.py): oversized files/functions and duplicate
    groups are reported with ranked lists, and only NEW debt beyond
    devkit/structure-baseline.json fails. Riding this existing gate keeps
    the check on the surfaces that already run (dev pre-commit set and the
    release-check CI lane) — no new always-on mechanism.

    The absent-things checks ride the same gate: compat residue
    (devkit/compat_residue.py, shrink-only baseline) and wiring
    reachability (devkit/wiring_gate.py, new public scripts/hooks symbols
    must reach a production entrypoint or ride the audit allowlist) and
    the symbol census orphan ratchet (devkit/symbol_census.py, count <=
    devkit/.symbol-census-baseline.txt; growth fails).
    """
    cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q"]
    if verbose:
        print(f"  [run] {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=REPO_ROOT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if r.returncode != 0:
        return False
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from compat_residue import check as _compat_check
        from structure_audit import check as _structure_check
        from symbol_census import check as _census_check
        from wiring_gate import check as _wiring_check
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] gate 3 devkit import error: {exc!r}",
              file=sys.stderr)
        return False
    checks = (("compat residue", _compat_check),
              ("wiring", _wiring_check),
              ("structure", _structure_check),
              ("symbol census", _census_check))
    ok = True
    for name, fn in checks:
        try:
            rc = fn(REPO_ROOT, verbose=verbose)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, subprocess.SubprocessError,
                yaml.YAMLError, RecursionError) as exc:
            print(f"  [fail] {name} check raised: {exc!r}", file=sys.stderr)
            rc = 1
        if rc != 0:
            print(f"  [fail] {name} check failed", file=sys.stderr)
            ok = False
    return ok


def _gate4_test_effectiveness(verbose: bool = True,
                              baseline_path: Path | None = None) -> bool:
    """A committed, fresh mutation baseline must exist (issue #663),
    AND its mutate set must cover every python source file this branch
    changed (the scope-coverage face, gate4_scope_coverage — the
    2026-10-10 single-file baseline hollowed the gate out for 76 days;
    the scope face makes that hole impossible).

    Evidence, not availability: the gate reads
    devkit/mutation-baseline.json (recorded by
    devkit/mutation_baseline.py --record from a REAL mutmut run) and
    FAILS when the artifact is missing, malformed, empty or partial
    (zero totals, or any not-checked mutants — an unfinished run is not
    evidence), recorded_at is older than MUTATION_BASELINE_MAX_AGE_DAYS,
    base_commit is not an ancestor of HEAD, or the scope face fails.
    """
    path = baseline_path or (REPO_ROOT / MUTATION_BASELINE_REL)
    if not path.is_file():
        print(f"  [fail] no mutation baseline at {path} — record one: "
              "`uv run --project . python devkit/mutation_baseline.py "
              "--record`")
        return False
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"  [fail] mutation baseline unreadable: {exc}")
        return False
    ok, totals = _gate4_artifact_mechanics(doc)
    if not ok:
        return False
    if baseline_path is None and not gate4_scope_coverage(verbose=verbose):
        return False
    if verbose:
        base = str(doc.get("base_commit") or "")
        print(f"  [ok] mutation baseline {totals.get('killed')}/"
              f"{totals['total']} killed (score {doc.get('score')}), "
              f"recorded {doc['recorded_at']} at {base[:12]} — scope "
              f"coverage verified")
    return True


def _gate4_artifact_mechanics(doc: dict) -> tuple[bool, dict]:
    """The baseline artifact's mechanical checks (schema/totals/partial/
    score/age/ancestor) — split out so the gate face stays under the
    complexity cap; returns (ok, totals)."""
    if doc.get("schema") != MUTATION_BASELINE_SCHEMA:
        print(f"  [fail] mutation baseline schema {doc.get('schema')!r} is "
              f"not {MUTATION_BASELINE_SCHEMA!r}")
        return False, {}
    totals = doc.get("totals")
    if not isinstance(totals, dict) or not int(totals.get("total", 0)):
        print("  [fail] mutation baseline carries no mutant totals — re-record")
        return False, {}
    if int(totals.get("not_checked", 0)):
        print(f"  [fail] mutation baseline is PARTIAL "
              f"({totals['not_checked']} not-checked of {totals['total']}) — "
              "an unfinished run is not evidence; re-record")
        return False, {}
    score = doc.get("score")
    if not isinstance(score, (int, float)) or score < MUTATION_SCORE_FLOOR:
        print(f"  [fail] mutation score {score!r} is below the floor "
              f"{MUTATION_SCORE_FLOOR} "
              f"({totals.get('survived')} survived of {totals['total']}) — "
              "strengthen the tests (or widen the scope deliberately), "
              "then re-record")
        return False, {}
    try:
        recorded = datetime.strptime(str(doc.get("recorded_at", "")),
                                     "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        print(f"  [fail] mutation baseline recorded_at "
              f"{doc.get('recorded_at')!r} is not ISO-8601 Z")
        return False, {}
    age_days = (datetime.now(timezone.utc) - recorded).days
    if age_days > MUTATION_BASELINE_MAX_AGE_DAYS:
        print(f"  [fail] mutation baseline is {age_days} days old "
              f"(> {MUTATION_BASELINE_MAX_AGE_DAYS}) — re-record")
        return False, {}
    base = str(doc.get("base_commit") or "")
    if not base:
        print("  [fail] mutation baseline carries no base_commit")
        return False, {}
    r = subprocess.run(["git", "merge-base", "--is-ancestor", base, "HEAD"],
                       cwd=REPO_ROOT, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    if r.returncode != 0:
        print(f"  [fail] baseline base_commit {base[:12]} is not an "
              "ancestor of HEAD — history moved on; re-record")
        return False, {}
    return True, totals


def _gate4_branch_changed_files() -> list[str]:
    """This branch's changed python source files (vs the merge-base
    with origin/dev) under the Gate-4 source roots — the mutate set
    must cover them (the scope-coverage face's input)."""
    r = subprocess.run(["git", "merge-base", "HEAD", "origin/dev"],
                       cwd=REPO_ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        return []
    mb = r.stdout.strip()
    if not mb:
        return []
    r2 = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=d", mb,
         "--", *GATE4_SOURCE_ROOTS],
        cwd=REPO_ROOT, capture_output=True, text=True)
    if r2.returncode != 0:
        return []
    return [f for f in r2.stdout.splitlines()
            if f.endswith(".py") and f.strip()]


def gate4_scope_coverage(*, verbose: bool = True,
                         changed_files: list[str] | None = None,
                         mutate_set: set[str] | None = None,
                         e2e_set: set[str] | None = None) -> bool:
    """The Gate-4 scope face: the mutation baseline's coverage must span
    every python source file this branch changed (vs the merge-base
    with origin/dev). Coverage = the mutate set (in-process mutation
    attestation) UNION the recorded e2e_only set (subprocess-driven
    tests execute the real runner, so they cannot kill in-process
    mutants — those files ride their pinned e2e battery; the
    designation is recorded in the artifact's scope.e2e_only, never a
    silent default). An uncovered file means the branch's own code has
    NO attestation — the exact hole that let Gate 4 pass green for 76
    days while mutmut only attested slot_monitor.py."""
    path = REPO_ROOT / MUTATION_BASELINE_REL
    if mutate_set is None or e2e_set is None:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            scope = doc.get("scope") or {}
            if mutate_set is None:
                mutate_set = set(scope.get("only_mutate") or [])
            if e2e_set is None:
                e2e_set = set(scope.get("e2e_only") or [])
        except (OSError, ValueError):
            mutate_set = mutate_set or set()
            e2e_set = e2e_set or set()
    if changed_files is None:
        changed_files = _gate4_branch_changed_files()
    covered = mutate_set | e2e_set
    uncovered = sorted(f for f in changed_files if f not in covered)
    if not changed_files:
        if verbose:
            print("  [ok] mutation scope coverage: no branch python "
                  "changes under the source roots")
        return True
    if uncovered:
        print(f"  [fail] mutation baseline scope does not cover "
              f"{len(uncovered)} changed file(s): {uncovered} — "
              f"re-record with only_mutate covering them (or declare "
              f"e2e_only for subprocess-attested files)")
        return False
    if verbose:
        e2e_hits = sorted(f for f in changed_files if f in e2e_set)
        print(f"  [ok] mutation scope coverage: {len(changed_files)} "
              f"changed file(s) covered ({len(mutate_set)} mutate / "
              f"{len(e2e_hits)} e2e-attested: {e2e_hits})")
    return True


def _gate5_subagent_review(verbose: bool = True) -> bool:
    """Subagent Review (Maker-Checker) — Gate 5 (issue #462).

    Specialist agents (ghidra-light / floss-filter / pefile-signature /
    go-symbols / verdict-scorer) currently lack the 3-element subagent
    contract (plan-to-execute / state-sync / tool-discovery + no-self-
    invention) that kunglao-worker has. Gate 5 enforces it mechanically
    for any commit touching domain paths: a .subagent-review/*.json
    file with all required fields must exist, and verified_by must
    not be the orchestrator's own handle (anti-self-stamp).

    N/A when staged changes don't touch domain paths (e.g. openspec
    scaffolding or pyproject bumps). Trivially passes.
    """
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from subagent_review import check as _subagent_check
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] subagent_review import error: {exc!r}",
              file=sys.stderr)
        return False
    rc = _subagent_check()
    # subagent_review.check() returns 0 (pass) or 2 (HARD_PAUSE).
    # The runner treats any truthy ok as PASS — bool(rc==0) is required
    # so rc=2 doesn't accidentally register as PASS.
    return bool(rc == 0)


def _gate6_agents_contract(verbose: bool = True) -> bool:
    """Agents Contract — Gate 6 (issue #492, split from #462).

    Definition-layer twin of Gate 5: where Gate 5 checks the EXECUTION
    evidence (.subagent-review/*.json), Gate 6 statically lints the
    agent DEFINITIONS (agents/*.md) for the 3-element contract via
    structural markers — structured declaration over prose regex (user
    doctrine: enumerating natural-language clauses is unfinishable in
    any language). agents/*.md are standing assets, so this runs on
    every invocation (cheap static read), not on domain-path triggers.

    Fail-closed: agents/ missing / zero *.md / any agent missing a
    marker or carrying a hollow marker → FAIL.
    """
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from agents_lint import check as _agents_check
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] agents_lint import error: {exc!r}",
              file=sys.stderr)
        return False
    rc = _agents_check()
    # agents_lint.check() returns 0 (pass) or 1 (violations).
    # bool(rc==0) — same truthiness trap guard as Gate 5.
    return bool(rc == 0)


def _gate7_doc_sync(verbose: bool = True) -> bool:
    """Doc Sync — Gate 7 (issue #446, G-class writing-layer drift).

    Sub-checks (devkit/doc_sync.py):
      (a) numeric gate-count claims on devkit/** + .github/workflows/**
          are violations — the GATES registry is the count's only source
          (number-free wording required; even a correct number is a
          drift seed for the next registered gate);
      (b) staged references/*.md without a staged, pin-accurate
          references/_INDEX.yaml → HARD_PAUSE (re_pin_references.py
          joins the pre-commit chain — the 7th live drift, 2026-08-19);
      (c) staged NEW scripts/*.py unmentioned in references/_INDEX.md →
          WARN (three-piece mechanism registration ledger);
      (d) ext index consistency — dangling or name-ambiguous entries in
          tools/_INDEX.ext.yaml FAIL, uncatalogued entry points WARN;
      (e) rlvr declared-module consumer truth — a module named in the
          facade's ``__all__`` with no consumer outside the package
          FAILs unless an explicit allowlist reason exists (registration
          alone is not liveness).

    N/A when nothing is staged (manual runs): the references check
    passes trivially; the face scan is cheap and always runs.
    """
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from doc_sync import check as _doc_sync_check
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] doc_sync import error: {exc!r}",
              file=sys.stderr)
        return False
    rc = _doc_sync_check()
    # doc_sync.check() returns 0 (pass), 1 (violations), 2 (HARD_PAUSE).
    # bool(rc==0) — same truthiness trap guard as Gates 5 and 6.
    return bool(rc == 0)


def _observation_pass_rate(verbose: bool = True) -> None:
    """Print pass-rate metric from .pytest-result.xml if present.

    NOT a gate — observation per devkit/docs/quality_gates.md "Coverage /
    Test Count = observation only". Skipped silently when junit absent.
    """
    junit_path = REPO_ROOT / ".pytest-result.xml"
    if not junit_path.is_file():
        if verbose:
            print("  [skip] .pytest-result.xml not present — "
                  "pass rate observation skipped")
        return
    try:
        tree = ET.parse(junit_path)
    except ET.ParseError as exc:
        print(f"  [warn] {junit_path} parse error: {exc}", file=sys.stderr)
        return
    root = tree.getroot()
    tests = int(root.get("tests", 0))
    failures = int(root.get("failures", 0))
    errors = int(root.get("errors", 0))
    skipped = int(root.get("skipped", 0))
    passed = tests - failures - errors - skipped
    rate = (passed / tests * 100.0) if tests else 0.0
    print(f"  [observe] pass_rate={rate:.2f}% "
          f"({passed}/{passed + failures + errors + skipped}; "
          f"failed={failures + errors} skipped={skipped})")


def _gate8_governance_binding(verbose: bool = True) -> bool:
    """Governance Binding — Gate 8 (issue #867).

    Machine-binds the repo's governance wording to its code (the #819
    closeout-audit generalization). Three sub-checks in
    devkit/governance_binding.py:
      (a) deprecated live callers — scripts/retirement_gate.py scan with
          its baseline ratchet (the #867 closeout emptied the baseline,
          so any finding is a violation);
      (b) SKILL teaching shape — SKILL.md's kunglao_dispatch envelope
          samples must parse through the real detector
          (hooks/lib_kunglao.parse_dispatch_json), and any legacy v0
          prefix mention must carry a replay-only marker;
      (c) evals reconciliation — evals/*.json must not pin DEPRECATED
          modules as expected behavior (registry derived mechanically;
          exceptions in devkit/governance-exceptions.json).

    Fail-closed: missing SKILL/evals surfaces or zero envelope samples
    are violations.
    """
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from governance_binding import check as _gov_check
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] governance_binding import error: {exc!r}",
              file=sys.stderr)
        return False
    rc = _gov_check()
    # governance_binding.check() returns 0 (pass) or 1 (violations).
    # bool(rc==0) — same truthiness trap guard as Gates 5-7.
    return bool(rc == 0)


def _gate9_discovery_face(verbose: bool = True) -> bool:
    """Discovery Face — Gate 9 (issue #866).

    Machine-binds the three-layer split's DECLARATION layer: a tools/
    ``__main__`` CLI that is not discoverable (tools/_INDEX.yaml registry
    row + SKILL teaching or references entry) never enters the candidate
    set — "built then sealed away" is now a red build, not a doc request.
    Existing debt rides the baseline ratchet
    (devkit/.discovery-gate-baseline.txt) and shrinks via PR 866-b.
    """
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from discovery_gate import check as _discovery_check
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] discovery_gate import error: {exc!r}",
              file=sys.stderr)
        return False
    rc = _discovery_check()
    # discovery_gate.check() returns 0 (pass) or 1 (violations).
    # bool(rc==0) — same truthiness trap guard as Gates 5-8.
    return bool(rc == 0)


def _gate10_liveness(verbose: bool = True) -> bool:
    """Liveness — Gate 10 (issue #772). Runs devkit/liveness_gate.py in
    --ledger mode against the workspace named by KUNGLAO_LIVENESS_WS.

    The switch is declared in scripts/runtime_switches.py (protection
    face, default empty). Two explicit paths, both tested:

      * unset/empty — the documented LOCAL SKIP: there is nothing to
        observe, so the gate prints the skip loudly and returns True;
        the release train MUST run devkit/liveness_gate.py --smoke
        instead. This is a convenience posture, not a silent pass.
      * set-but-invalid (missing/unreadable workspace) — the gate
        FAILS: liveness_gate.py exits nonzero and this function returns
        False."""
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import runtime_switches
    ws = runtime_switches.get_str("KUNGLAO_LIVENESS_WS")
    if not ws:
        print("[gate10] SKIP: KUNGLAO_LIVENESS_WS not set — the release "
              "train MUST run devkit/liveness_gate.py --smoke instead")
        return True
    rc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent /
                             "liveness_gate.py"), "--ledger", ws],
        check=False).returncode
    return rc == 0


def _gate11_gitnexus_audit_advisory(verbose: bool = True) -> None:
    """Advisory GitNexus handoff audit over the branch diff.

    Prints the blast-radius summary and warnings (or the recorded
    unavailability verdict) and never changes Gate 11's pass/fail — the
    audit is advisory-first; degradation is loud, not silent.
    """
    try:
        devkit_dir = str(REPO_ROOT / "devkit")
        if devkit_dir not in sys.path:
            sys.path.insert(0, devkit_dir)
        from gitnexus_audit import AcceptanceAuditLeg
    except (ImportError, OSError, ValueError) as exc:
        print(f"  [warn] gitnexus audit unavailable: {exc!r}",
              file=sys.stderr)
        return
    try:
        AcceptanceAuditLeg(REPO_ROOT).run(verbose=verbose)
    except (OSError, ValueError, RuntimeError,
            subprocess.SubprocessError) as exc:
        print(f"  [warn] gitnexus audit unavailable: "
              f"{type(exc).__name__}: {exc}", file=sys.stderr)


def _gate11_hygiene_battery(verbose: bool = True) -> bool:
    """Hygiene Battery — Gate 11. Runs the repo-owned lint gates the
    release-check ``lint-hygiene`` job runs, so a tracker reference in a
    new docstring, a silent except handler, an invocation/dependency
    drift, a ruff violation, or a structural break fails locally instead
    of in CI (devkit/hygiene_battery.py). After the battery, the
    advisory GitNexus audit runs over the branch diff and prints its
    blast-radius summary and warnings (or its recorded unavailability);
    it never fails the gate."""
    try:
        sys.path.insert(0, str(REPO_ROOT / "devkit"))
        from hygiene_battery import run_battery
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        print(f"  [fail] hygiene_battery import error: {exc!r}",
              file=sys.stderr)
        return False
    ok = run_battery(REPO_ROOT, verbose=verbose) == 0
    _gate11_gitnexus_audit_advisory(verbose=verbose)
    return ok


GATES = {
    1: ("Requirement Correctness", _gate1_requirement_correctness),
    2: ("Regression Safety",      _gate2_regression_safety),
    3: ("Engineering Quality",    _gate3_engineering_quality),
    4: ("Test Effectiveness",     _gate4_test_effectiveness),
    5: ("Subagent Review",        _gate5_subagent_review),
    6: ("Agents Contract",        _gate6_agents_contract),
    7: ("Doc Sync",               _gate7_doc_sync),
    8: ("Governance Binding",     _gate8_governance_binding),
    9: ("Discovery Face",         _gate9_discovery_face),
    10: ("Liveness",              _gate10_liveness),
    11: ("Hygiene Battery",       _gate11_hygiene_battery),
}


# #563: named selector for the CI quick path — positional ids renumber on
# registry growth; --quick is stable.
QUICK_GATES = [1, 3, 4]


def _observation_artifact_budget(verbose: bool = True,
                                 repo_root: Path | None = None,
                                 sink=None) -> None:
    """Artifact-budget observation (#720): net NEW specs/tests/files added by
    the current task vs devkit/gc/config.yaml budgets.

    NOT a gate — WARN-level observation per #720 P1 (HARD-ification is a
    data-driven decision for a later release). Counts ADDED paths against a
    diff base of origin/dev (fallback: HEAD — i.e. uncommitted work).
    Over-budget without .agent/budget_justification.md content -> [warn]
    with the required justification template; with justification -> [observe].
    """
    root = repo_root or REPO_ROOT
    out = sink if sink is not None else print

    def _git(*args: str) -> str:
        r = subprocess.run(["git", "-C", str(root), *args],
                           capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else ""

    base = "origin/dev" if _git("rev-parse", "-q", "--verify",
                                "origin/dev").strip() else "HEAD"
    names = _git("diff", "--name-status", "-r", base)
    added = [ln.split("\t", 1)[1].strip()
             for ln in names.splitlines()
             if ln.startswith("A") and "\t" in ln]
    # untracked files are the most common mid-task state for NEW artifacts —
    # `git diff` never sees them. Union both surfaces (exclude-standard keeps
    # gitignored noise like .agent/ out).
    untracked = _git("ls-files", "--others", "--exclude-standard").splitlines()
    added = list(dict.fromkeys(added + [u.strip() for u in untracked if u.strip()]))
    new_specs = {p.split("/", 2)[1] for p in added
                 if p.startswith("openspec/changes/") and p.count("/") >= 3}
    new_tests = [p for p in added
                 if p.startswith("tests/") and Path(p).name.startswith("test_")]
    cfg_path = root / "devkit" / "gc" / "config.yaml"
    budgets = {"max_new_spec": 1, "max_new_test": 5, "max_new_files": 20}
    if cfg_path.is_file():
        try:
            loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            budgets.update((loaded or {}).get("budget", {}))
        except (OSError, ValueError, TypeError, AttributeError,
                yaml.YAMLError, RecursionError) as exc:
            print(f"  [warn] gc config unreadable: "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
    counts = {
        "max_new_spec": len(new_specs),
        "max_new_test": len(new_tests),
        "max_new_files": len(added),
    }
    over = {k: (counts[k], int(budgets[k]))
            for k in counts if counts[k] > int(budgets[k])}
    just = root / ".agent" / "budget_justification.md"
    has_just = just.is_file() and bool(just.read_text(
        encoding="utf-8", errors="replace").strip())
    summary = (f"artifact budget: new_specs={counts['max_new_spec']}/"
               f"{budgets['max_new_spec']} new_tests={counts['max_new_test']}/"
               f"{budgets['max_new_test']} new_files={counts['max_new_files']}/"
               f"{budgets['max_new_files']} (base={base})")
    if not over:
        if verbose:
            out(f"  [observe] {summary}")
        return
    detail = "; ".join(f"{k}: {v[0]}/{v[1]}" for k, v in over.items())
    if has_just:
        out(f"  [observe] {summary} — over budget WITH justification "
            f"(.agent/budget_justification.md): {detail}")
    else:
        out(f"  [warn] {summary} — OVER BUDGET without justification: {detail}")
        out("  [warn] required in .agent/budget_justification.md:\n"
            "        Existing artifact cannot satisfy because: <reason>\n"
            "        New artifact justification: <reason>")


def _gc_empty_issue_states() -> str:
    """Spec leg needs an empty issue-state map (the ratchet's convention):
    the observe path measures the LOCAL rule counts only, never the gh
    face."""
    tmp = Path(tempfile.gettempdir()) / f"gc-observe-issue-states-{os.getpid()}.json"
    tmp.write_text("{}", encoding="utf-8")
    return str(tmp)


#: per-leg observe timeout — a census subprocess that hangs degrades to a
#: loud [warn]; it never stalls the gate run
GC_OBSERVE_TIMEOUT = 300


#: per-leg candidate-count readers: JSON keys or stdout line prefixes
#: (spec/test print text; the others carry JSON counts)
GC_OBSERVE_READERS = {
    "spec": ("lines", ("ARCHIVED", "SUSPECT", "DUPLICATE", "LIFECYCLE")),
    "test": ("lines", ("CANDIDATE_DELETE:",)),
}


def _gc_count_from_output(name: str, stdout: str) -> int:
    reader = GC_OBSERVE_READERS.get(name)
    if reader is None:
        report = json.loads(stdout)
        counts = report["counts"]
        key = "governed" if name == "skillmd" else \
            "candidates" if name == "doc" else \
            "stale_suspect" if name == "semantic" else "total"
        return int(counts[key])
    prefix, needles = reader
    if prefix != "lines":
        raise ValueError(f"unknown reader shape: {prefix}")
    return sum(1 for line in stdout.splitlines()
               if line.lstrip().startswith(needles))


def _observation_gc_scan(verbose: bool = True) -> None:
    """Print the gc report-only census counts (rc7 s0gc trigger wiring).

    NOT a gate — observation per the trigger-point handoff: the six-leg
    gc scan never ran automatically anywhere, so the census reports
    (code/semantic/reconcile/spec/doc/test + the s0gc census faces) now
    ride the gate runs every segment already performs. Per-leg subprocess
    timeout with loud degradation: an unavailable leg prints [warn] and
    the observation continues — never gate-blocking. The legacy leg runs
    --no-semgrep (fast path); the ratchet runs the full face."""
    gc_dir = REPO_ROOT / "devkit" / "gc"

    def _leg(name: str) -> list[str]:
        return [sys.executable, str(gc_dir / name), "scan", "--json"]

    legs: dict[str, list[str]] = {
        "code": _leg("code_gc.py"),
        "semantic": _leg("semantic_gc.py"),
        "reconcile": _leg("reconcile_gc.py"),
        "spec": [sys.executable, str(gc_dir / "spec_gc.py"), "scan",
                 "--issue-states", _gc_empty_issue_states()],
        "doc": [sys.executable, str(gc_dir / "doc_gc.py"), "--json"],
        "test": [sys.executable, str(gc_dir / "test_gc.py"), "scan"],
        "legacy": [sys.executable, str(gc_dir / "legacy_gc.py"), "scan",
                   "--json", "--no-semgrep"],
        "skillmd": _leg("skillmd_gc.py"),
        "outface": _leg("outface_gc.py"),
    }
    counts: dict[str, object] = {}
    for name, argv in legs.items():
        try:
            proc = subprocess.run(argv, cwd=str(REPO_ROOT),
                                  capture_output=True, text=True,
                                  timeout=GC_OBSERVE_TIMEOUT)
            if proc.returncode != 0:
                raise RuntimeError(
                    (proc.stderr or proc.stdout or "no output")
                    .strip().splitlines()[-1])
            counts[name] = _gc_count_from_output(name, proc.stdout)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError,
                TypeError, RuntimeError, IndexError) as exc:
            counts[name] = None
            print(f"  [warn] gc observe: {name} leg unavailable "
                  f"({type(exc).__name__}: {str(exc)[:120]})", file=sys.stderr)
    shown = " ".join(
        f"{name}={counts[name]}" if counts[name] is not None
        else f"{name}=?"
        for name in legs)
    print(f"  [observe] gc census: {shown} (report-only; "
          "legacy=--no-semgrep fast path)")


def _build_parser() -> argparse.ArgumentParser:
    """Parser factory (test seam). NOTE (#758 G1a fallout): argparse on the
    PINNED py3.11 validates an empty `nargs="*"` against `choices` and dies
    on a bare `quality_gates.py` invocation, so gate-range validation moved
    out of choices into main() — behavior-neutral elsewhere."""
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("gates", nargs="*", type=int,
                   help="which gates to run (default: all)")
    p.add_argument("--quick", action="store_true",
                   help=f"run the CI quick set {QUICK_GATES} (stable name)")
    p.add_argument("--quiet", action="store_true",
                   help="suppress per-gate verbose output")
    return p


def main(argv: list[str] | None = None) -> int:
    p = _build_parser()
    args = p.parse_args(argv)
    bad = [g for g in args.gates if g not in GATES]
    if bad:
        p.error(f"invalid gate(s): {bad} (choose from {sorted(GATES)})")

    verbose = not args.quiet
    if getattr(args, "quick", False) and args.gates:
        p.error("--quick and positional gates are mutually exclusive")
    selected = QUICK_GATES if getattr(args, "quick", False) else (args.gates or sorted(GATES))
    print(f"quality_gates: repo={REPO_ROOT} gates={selected}")

    failed: list[int] = []
    for g in selected:
        name, fn = GATES[g]
        print(f"\n=== Gate {g}: {name} ===")
        try:
            if "verbose" in inspect.signature(fn).parameters:
                ok = fn(verbose=verbose)
            else:
                ok = fn()
        except Exception as exc:
            print(f"  [fail] Gate {g} raised: {exc}", file=sys.stderr)
            ok = False
        if ok:
            print(f"[PASS] Gate {g}")
        else:
            print(f"[FAIL] Gate {g}", file=sys.stderr)
            failed.append(g)

    print("\n--- observation only (not a gate) ---")
    _observation_pass_rate(verbose=verbose)
    _observation_artifact_budget(verbose=verbose)
    _observation_gc_scan()

    if failed:
        print(f"\n=== result: FAIL (gates {failed} failed) ===",
              file=sys.stderr)
        return 1
    print("\n=== result: ALL-PASS ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())