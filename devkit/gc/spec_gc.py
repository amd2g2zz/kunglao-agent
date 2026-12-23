# devkit/gc/spec_gc.py — Spec lifecycle controller (#720 v1).
# Creation gate (search) + Rule 1 (orphan → ARCHIVED, apply only)
# + Rule 2 (zero tests → SUSPECT, report only) + Rule 3 (duplicates,
# report only — never auto-merge). init registers, never adjudicates.
# Issue 1091 — adds the lifecycle signal: a change dir whose name carries an
# issue number and whose issue is CLOSED while the change still sits in
# openspec/changes/ is a lifecycle candidate. Linkage is BY NAME TOKEN only
# (the change<->issue link is `issue-NNNN` / `NNNN` in the directory name);
# a dir without a number is reported as unlinked and not judged. Detection is
# report-only — it never moves or archives a change dir, not even on --apply.
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

CODE_SUBDIRS = ("scripts", "hooks", "tools", "devkit/gc")
ISSUE_TOKEN_RE = re.compile(r"(?:^|[-_])(?:issue[-_])?(\d{2,7})(?:[-_]|$)")
GH_TIMEOUT = 60
GH_ISSUE_LIMIT = 2000


def _next_id(entries: list[dict]) -> str:
    nums = [int(e["id"].rsplit("-", 1)[-1]) for e in entries
            if re.fullmatch(r"SPEC-\d+", str(e.get("id", "")))]
    return f"SPEC-{(max(nums) + 1) if nums else 1:03d}"


def init_registry(root: Path) -> int:
    """Register every openspec/changes/<dir> with a proposal.md as ACTIVE.
    Registration only — no adjudication (spec D5)."""
    entries = C.load_registry(root, "specs")
    known = {e.get("path") for e in entries}
    base = root / "openspec" / "changes"
    if base.is_dir():
        for d in sorted(base.iterdir()):
            if not d.is_dir() or not (d / "proposal.md").is_file():
                continue
            rel = (d / "proposal.md").relative_to(root).as_posix()
            if rel in known:
                continue
            entries.append({
                "id": C.stem_token(rel).upper(), "path": rel,
                "status": "active",
                "created": C.today(), "last_modified": C.today(),
                "linked_tests": [],
            })
            print(f"registered: {rel} -> ACTIVE")
    C.save_registry(root, "specs", entries)
    print(f"OK: {len(entries)} registered (registration only, no adjudication)")
    return 0


def search(root: Path, query: str) -> int:
    """Creation gate: existing ACTIVE specs matching the query + decision hint."""
    entries = [e for e in C.load_registry(root, "specs")
               if str(e.get("status", "")).lower() == "active"]
    q = (query or "").lower().strip()
    matches = [e for e in entries
               if q and (q in str(e.get("id", "")).lower()
                         or q in C.stem_token(str(e.get("path", ""))).lower())]
    print("Existing:")
    if matches:
        for e in matches:
            print(f"  {e['id']}  {e.get('path')}  (similar topic)")
        print("\nDecision: modify existing (default) | create (new domain capability only)")
    else:
        print("  (no matching active spec)")
        print("\nDecision: create (no existing spec covers this topic)")
    return 0


def _landed(root: Path, token: str) -> bool:
    """Rule 4's mechanical judgment: a fully-checked tasks.md means the
    change LANDED — it belongs in archive/ regardless of age."""
    tasks = root / "openspec" / "changes" / token / "tasks.md"
    if not tasks.is_file():
        return False
    body = tasks.read_text(encoding="utf-8", errors="replace")
    return body.count("- [ ]") == 0 and body.count("- [x]") + body.count("- [X]") > 0


def _spec_rules(root: Path, e: dict, apply: bool, sid: str, token: str,
                status: str, code_refs: int, test_refs: int,
                age: int | None, line: str, *, orphan_days: int) -> None:
    """Rules 1/2/4 for one registry entry (Rule 3 duplicates stay in
    scan — they are pairwise, not per-entry)."""
    # Rule 1: zero code refs AND older than orphan_days -> ARCHIVED
    if status == "active" and code_refs == 0 and age is not None \
            and age > orphan_days:
        if apply:
            e["status"] = "archived"
            print(f"ARCHIVED (applied): {line}")
        else:
            print(f"ARCHIVED (dry-run — apply to write): {line}")
    # Rule 2: zero test refs -> SUSPECT (report only, never delete)
    elif code_refs > 0 and test_refs == 0:
        print(f"SUSPECT (no test linkage — report only): {line}")
    # Rule 4: LANDED but never archived (the age rule never caught it)
    if status == "active" and _landed(root, token):
        if apply:
            e["status"] = "archived"
            print(f"ARCHIVED (landed, applied): {sid} {token}")
        else:
            print(f"ARCHIVED (landed — dry-run, apply to write): {sid} {token}")


def change_issue(dirname: str) -> str | None:
    """Issue number carried by a change directory name (name-token linkage).

    Matches `issue-1234-...` and bare separator-delimited numbers
    (`fix-248-...`). A name with no such token returns None — that change
    cannot be judged by this rule (the linkage does not exist)."""
    m = ISSUE_TOKEN_RE.search(dirname)
    return str(int(m.group(1))) if m else None


def _gh_issue_states(root: Path) -> tuple[dict[str, str] | None, str]:
    """number -> state for every issue (one gh call). Fail-open: any failure
    returns (None, reason) and the lifecycle check is skipped, loudly."""
    if shutil.which("gh") is None:
        return None, "gh not found"
    try:
        proc = subprocess.run(
            ["gh", "issue", "list", "--state", "all",
             "--limit", str(GH_ISSUE_LIMIT), "--json", "number,state"],
            cwd=str(root), capture_output=True, text=True, timeout=GH_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()
        return None, f"gh rc={proc.returncode}: {tail[-1] if tail else 'unknown'}"
    try:
        rows = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return None, "gh emitted non-JSON"
    states: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("number") is not None:
            states[str(row["number"])] = str(row.get("state") or "")
    return states, ""


def _lifecycle(root: Path, states: dict[str, str]) -> tuple[list[dict], int, int]:
    """(candidates, unlinked, unknown) over the unarchived change dirs."""
    base = root / "openspec" / "changes"
    candidates: list[dict] = []
    unlinked = unknown = 0
    if not base.is_dir():
        return candidates, unlinked, unknown
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name == "archive":
            continue
        num = change_issue(d.name)
        if num is None:
            unlinked += 1
            continue
        state = states.get(num)
        if state is None:
            unknown += 1
            continue
        if state.strip().upper() == "CLOSED":
            candidates.append({
                "path": (d / "proposal.md").relative_to(root).as_posix()
                if (d / "proposal.md").is_file()
                else d.relative_to(root).as_posix(),
                "dir": d.relative_to(root).as_posix(),
                "issue": num,
            })
    return candidates, unlinked, unknown


def _resolve_states(root: Path,
                    issue_states: dict[str, str] | None) -> dict[str, str] | None:
    """Override map, else one gh call; a failure is reported and skipped."""
    if issue_states is not None:
        return issue_states
    states, reason = _gh_issue_states(root)
    if states is None:
        print(f"note: issue state unavailable ({reason}) — "
              "lifecycle check skipped")
    return states


def _lifecycle_report(root: Path, states: dict[str, str]) -> None:
    """Print the CLOSED-issue / unarchived-change signal. Report-only."""
    lifecycle, unlinked, unknown = _lifecycle(root, states)
    for cand in lifecycle:
        print(f"LIFECYCLE: {cand['dir']} — issue #{cand['issue']} CLOSED, "
              "change unarchived (candidate: archive when landed)")
    print(f"lifecycle: {len(lifecycle)} CLOSED-issue change(s) "
          f"unarchived; {unlinked} unlinked change(s) not judged; "
          f"{unknown} issue(s) unknown")


def scan(root: Path, apply: bool, issue_states: dict[str, str] | None = None) -> int:
    """Rule 1/2/3 over the registry + the CLOSED-issue lifecycle signal.
    Dry-run report by default; --apply writes only ARCHIVED status transitions
    (SUSPECT/duplicates/lifecycle never write, and no change dir is moved)."""
    states = _resolve_states(root, issue_states)
    if states is not None:
        _lifecycle_report(root, states)
    cfg = C.load_config(root).get("spec", {})
    orphan_days = int(cfg.get("orphan_days", 90))
    entries = C.load_registry(root, "specs")
    if not entries:
        print("OK: empty registry — run `init` first (fail-open, nothing scanned)")
        return 0
    stems: dict[str, list[str]] = {}
    for e in entries:
        stems.setdefault(
            C.norm_stem(C.stem_token(str(e.get("path", "")))), []).append(
                str(e.get("id")))
    for e in entries:
        sid = str(e.get("id", "?"))
        token = C.stem_token(str(e.get("path", "")))
        code_refs = C.grep_count(root, token, CODE_SUBDIRS)
        test_refs = C.grep_count(root, token, ("tests",))
        age = C.days_since(str(e.get("last_modified") or ""))
        status = str(e.get("status", "")).lower()
        line = (f"{sid}  refs: code={code_refs} test={test_refs} "
                f"age={age if age is not None else '?'}d  status={status}")
        _spec_rules(root, e, apply, sid, token, status, code_refs,
                    test_refs, age, line, orphan_days=orphan_days)
        # Rule 4: LANDED but never archived (the age rule never caught it)
        if status == "active" and _landed(root, token):
            if apply:
                e["status"] = "archived"
                print(f"ARCHIVED (landed, applied): {sid} {token}")
            else:
                print(f"ARCHIVED (landed — dry-run, apply to write): {sid} {token}")
        else:
            print(f"ok: {line}")
        # Rule 4 (demolition round): LANDED but never archived — the
        # change dir carries a fully-checked tasks.md (zero unchecked
        # boxes) while still sitting in the ACTIVE tree. Landed specs
        # belong in archive/ regardless of age (orphan_days was the gap:
        # a fresh-but-landed spec never aged into it).
        # Rule 3: duplicates -> report only (normalized stems collide)
        siblings = [i for i in stems.get(
            C.norm_stem(C.stem_token(str(e.get("path", "")))), []) if i != sid]
        if siblings or len(stems.get(
                C.norm_stem(C.stem_token(str(e.get("path", "")))), [])) > 1:
            dup_key = C.norm_stem(C.stem_token(str(e.get("path", ""))))
            group = stems.get(dup_key, [])
            if len(group) > 1:
                others = [i for i in group if i != sid]
                if others:
                    print(f"DUPLICATE (report only, one-off manual merge): "
                          f"{sid} <-> {', '.join(others)} [stem={dup_key}]")
    if apply:
        C.save_registry(root, "specs", entries)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="spec_gc — Spec lifecycle controller (#720)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search"); s.add_argument("query", nargs="?", default="")
    sub.add_parser("init")
    sc = sub.add_parser("scan"); sc.add_argument("--apply", action="store_true")
    sc.add_argument("--issue-states", type=Path, default=None,
                    help="JSON {issue number: state} override for the "
                         "lifecycle check (default: one `gh issue list` call)")
    a = p.parse_args(argv)
    root = C.repo_root()
    if a.cmd == "search":
        return search(root, a.query)
    if a.cmd == "init":
        return init_registry(root)
    states: dict[str, str] | None = None
    if a.issue_states is not None:
        try:
            loaded = json.loads(a.issue_states.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"spec_gc: unreadable --issue-states {a.issue_states}: {exc}",
                  file=sys.stderr)
            return 2
        if not isinstance(loaded, dict):
            print(f"spec_gc: --issue-states must be a JSON object, "
                  f"got {type(loaded).__name__}", file=sys.stderr)
            return 2
        states = {str(k): str(v) for k, v in loaded.items()}
    return scan(root, a.apply, states)


if __name__ == "__main__":
    sys.exit(main())
