# -*- coding: utf-8 -*-
"""kunglao-status.py contract tests (#287): disk-rendered TUI status panel.

Read-only renderer over DISK state only (claim-register.yaml +
runs/worker-status-*.md + .convergence_ledger.jsonl + runs/logs/kunglao-*.jsonl).
ANSI colors are allowed but MUST degrade to plain text when the output is
not a TTY (or --no-color is passed).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _build_fixture_ws(tmp: Path) -> Path:
    """Minimal fixture workspace per the issue: 2 OPEN / 1 PROVEN claims,
    one active worker w1, a 3-row convergence ledger, one log event."""
    ws = tmp / "ws"
    (ws / "runs" / "logs").mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        "claims:\n"
        "- id: C-1\n  status: OPEN\n"
        "- id: C-2\n  status: OPEN\n"
        "- id: C-3\n  status: PROVEN\n",
        encoding="utf-8")
    (ws / "runs" / "worker-status-w1.md").write_text(
        "## Status\nclaim C-1 | step x | status: in-progress\n",
        encoding="utf-8")
    (ws / ".convergence_ledger.jsonl").write_text(
        json.dumps({"ts": "2026-08-13T01:00:00Z", "decision": "DISPATCH", "open_count": 3}) + "\n"
        + json.dumps({"ts": "2026-08-13T02:00:00Z", "decision": "DISPATCH", "open_count": 2}) + "\n"
        + json.dumps({"ts": "2026-08-13T03:00:00Z", "decision": "CONVERGED", "open_count": 0}) + "\n",
        encoding="utf-8")
    (ws / "runs" / "logs" / "kunglao-2026-08-13.jsonl").write_text(
        json.dumps({"ts": "2026-08-13T03:00:00Z", "actor": "orchestrator", "action": "verify",
                    "claim": "C-3", "tool": None, "artifact": "facts/F003.md",
                    "duration_ms": 123, "exit": 0, "detail": "L1 PASS"}) + "\n",
        encoding="utf-8")
    return ws


def _render(ws: Path, color: bool) -> str:
    sys.path.insert(0, str(SCRIPTS))
    from kunglao_status import render_status
    return render_status(ws, color=color)


def test_panel_renders_fixture_state(tmp: Path):
    ws = _build_fixture_ws(tmp)
    out = _render(ws, color=False)
    # claims board counts
    assert "OPEN: 2" in out, out
    assert "PROVEN: 1" in out, out
    # active worker id
    assert "w1" in out, out
    # recent event stream shows the verify event
    assert "verify" in out, out
    # convergence progress shows the open-count trend
    assert "3" in out and "0" in out, out


def test_no_color_output_equals_ansi_stripped(tmp: Path):
    ws = _build_fixture_ws(tmp)
    colored = _render(ws, color=True)
    plain = _render(ws, color=False)
    assert "\x1b[" in colored, "color=True must emit ANSI escapes"
    assert "\x1b[" not in plain, "color=False must emit no ANSI escapes"
    assert ANSI_RE.sub("", colored) == plain


def test_cli_no_color_and_non_tty_degrade(tmp: Path):
    ws = _build_fixture_ws(tmp)
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "kunglao-status.py"), str(ws), "--no-color"],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "\x1b[" not in r.stdout
    assert "OPEN: 2" in r.stdout
    # without --no-color but piped (non-TTY) — must degrade to plain text too
    r2 = subprocess.run(
        [sys.executable, str(SCRIPTS / "kunglao-status.py"), str(ws)],
        capture_output=True, text=True, timeout=60)
    assert r2.returncode == 0, r2.stderr
    assert "\x1b[" not in r2.stdout, "non-TTY output must degrade to plain text"


def test_missing_workspace_error_exit_2(tmp: Path):
    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "kunglao-status.py"), str(tmp / "nope")],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"expected exit 2, got {r.returncode}"
    assert "ERROR" in (r.stdout + r.stderr).upper()


# ---- s0d mutation strengthening: exact faces + edge branches ----------------

import io  # noqa: E402
import os  # noqa: E402
import types  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402

import kunglao_status as ks  # noqa: E402


def _pin_mtime(path: Path, iso: str) -> None:
    ts = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    os.utime(path, (ts, ts))


def _clean_switches(monkeypatch) -> None:
    import runtime_switches as rs

    for name in rs.SWITCHES:
        monkeypatch.delenv(name, raising=False)


def test_bold_both_modes() -> None:
    assert ks._bold("x", True) == "\x1b[1mx\x1b[0m"
    assert ks._bold("x", False) == "x"


def test_claim_statuses_block_scoping_and_quotes() -> None:
    text = ("status: IGNORED\n- id: C-1\n  status: OPEN\n- id: C-2\n"
            "  status: 'proven'\n- id: C-3\n  status:\n- id: C-4\n")
    assert ks._claim_statuses(text) == ["OPEN", "proven", ""]


def test_claims_board_missing_and_unknown_counts(tmp: Path) -> None:
    empty = tmp / "empty"
    empty.mkdir()
    assert ks._claims_board(empty, False) == ["  (no claim-register.yaml)"]
    ws = tmp / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(
        "- id: C-1\n  status: open\n- id: C-2\n  status: ''\n",
        encoding="utf-8")
    assert ks._claims_board(ws, False) == [
        "  OPEN: 1", "  UNKNOWN: 1", "  TOTAL: 2"]


def test_worker_lines_missing_and_edge_rows(tmp: Path) -> None:
    assert ks._worker_lines(tmp / "no-runs", False) == ["  (no runs/)"]
    ws = tmp / "ws"
    (ws / "runs").mkdir(parents=True)
    assert ks._worker_lines(ws, False) == ["  (no worker status files)"]
    p = ws / "runs" / "worker-status-w2.md"
    p.write_text("status: running\nstatus: done\n", encoding="utf-8")
    _pin_mtime(p, "2026-08-13T03:04:05Z")
    assert ks._worker_lines(ws, False) == [
        "  w2       claim=-  step=-  status=done  heartbeat=03:04:05 UTC"]


def test_worker_lines_with_claim_and_step(tmp: Path) -> None:
    ws = tmp / "ws"
    runs = ws / "runs"
    runs.mkdir(parents=True)
    p = runs / "worker-status-w1.md"
    p.write_text("## Status\nclaim C-1 | step x | status: in-progress\n",
                 encoding="utf-8")
    _pin_mtime(p, "2026-08-13T03:04:05Z")
    assert ks._worker_lines(ws, False) == [
        "  w1       claim=C-1  step=x  status=in-progress  "
        "heartbeat=03:04:05 UTC"]


def test_open_trend_bounds_and_skips(tmp: Path) -> None:
    ws = tmp / "ws"
    ws.mkdir()
    assert ks._open_trend(ws) == []
    rows = [json.dumps({"open_count": n}) for n in range(12)]
    rows.append("not json")
    rows.append("null")
    rows.append(json.dumps({"other": 1}))
    rows.append(json.dumps({"open_count": "3"}))
    (ws / ".convergence_ledger.jsonl").write_text(
        "\n".join(rows) + "\n", encoding="utf-8")
    # the last TREND_LIMIT (10) lines only: rows 6..11 plus the 4 skip lines
    assert ks._open_trend(ws) == list(range(6, 12))


def test_convergence_lines_missing_and_trend(tmp: Path) -> None:
    ws = tmp / "ws"
    ws.mkdir()
    assert ks._convergence_lines(ws, False) == [
        "  (no .convergence_ledger.jsonl yet)"]
    (ws / ".convergence_ledger.jsonl").write_text(
        json.dumps({"open_count": 3}) + "\n"
        + json.dumps({"open_count": 2}) + "\n", encoding="utf-8")
    assert ks._convergence_lines(ws, False) == [
        "  open trend (last 2 rows): 3 -> 2"]


def test_hhmmss_shapes() -> None:
    assert ks._hhmmss("") == ""
    assert ks._hhmmss("2026-08-13T03:00:00Z") == "03:00:00"
    assert ks._hhmmss("2026-08-13T03:00:00") == "03:00:00"
    assert ks._hhmmss("short") == "short"
    assert ks._hhmmss("xxxxxxxxxxx03:00:00extra") == "03:00:00"


def test_event_line_exact_and_minimal() -> None:
    full = {"ts": "2026-08-13T03:00:00Z", "actor": "orchestrator",
            "action": "verify", "claim": "C-3", "tool": "bash",
            "artifact": "facts/F003.md", "exit": 0, "detail": "L1 PASS"}
    assert ks._event_line(full, False) == (
        "  [03:00:00] orchestrator verify claim=C-3 tool=bash "
        "artifact=facts/F003.md exit=0 detail=L1 PASS")
    assert ks._event_line({}, False) == "  [] ? ?"
    assert ks._event_line({"exit": 1, "detail": "x" * 80}, False) == (
        "  [] ? ? exit=1 detail=" + "x" * 60)
    assert ks._event_line({"claim": "", "tool": "", "artifact": "",
                           "exit": None, "detail": ""}, False) == "  [] ? ?"


def test_recent_events_missing_limit_and_merge(tmp: Path) -> None:
    ws = tmp / "ws"
    ws.mkdir()
    assert ks._recent_events(ws) == []
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True)
    (logs / "kunglao-b.jsonl").write_text(
        json.dumps({"actor": "b1"}) + "\nbad line\n"
        + json.dumps({"actor": "b2"}) + "\n", encoding="utf-8")
    (logs / "kunglao-a.jsonl").write_text(
        json.dumps({"actor": "a1"}) + "\n", encoding="utf-8")
    events = ks._recent_events(ws)
    assert [e["actor"] for e in events] == ["a1", "b1", "b2"]
    assert [e["actor"] for e in ks._recent_events(ws, limit=1)] == ["b2"]


def test_overrides_lines_none_and_steered(monkeypatch) -> None:
    _clean_switches(monkeypatch)
    assert ks._overrides_lines(False) == [
        "  (none — all switches at declared defaults)"]
    monkeypatch.setenv("KUNGLAO_CHANNEL", "ssh")
    assert ks._overrides_lines(False) == ["  KUNGLAO_CHANNEL=ssh (default "
                                          "local, ops, owner "
                                          "scripts/kunglao_log.py)"]


def test_render_status_exact_output(tmp: Path, monkeypatch) -> None:
    _clean_switches(monkeypatch)
    ws = _build_fixture_ws(tmp)
    _pin_mtime(ws / "runs" / "worker-status-w1.md", "2026-08-13T03:04:05Z")
    assert ks.render_status(ws, color=False) == "\n".join([
        f"kunglao status - {ws}",
        "claims",
        "  OPEN: 2",
        "  PROVEN: 1",
        "  TOTAL: 3",
        "active workers",
        "  w1       claim=C-1  step=x  status=in-progress  "
        "heartbeat=03:04:05 UTC",
        "convergence progress",
        "  open trend (last 3 rows): 3 -> 2 -> 0",
        "runtime overrides",
        "  (none — all switches at declared defaults)",
        "recent events",
        "  [03:00:00] orchestrator verify claim=C-3 "
        "artifact=facts/F003.md exit=0 detail=L1 PASS",
    ])


def test_render_status_empty_workspace_sections(tmp: Path, monkeypatch) -> None:
    _clean_switches(monkeypatch)
    ws = tmp / "empty"
    ws.mkdir()
    out = ks.render_status(ws, color=False)
    assert "  (no claim-register.yaml)" in out
    assert "  (no runs/)" in out
    assert "  (no .convergence_ledger.jsonl yet)" in out
    assert "  (no kunglao-*.jsonl events yet)" in out


def test_upgrade_line_paths(monkeypatch) -> None:
    fake = types.SimpleNamespace(upgrade_warning=lambda ws: "UPGRADE NOW")
    monkeypatch.setitem(sys.modules, "template_version", fake)
    assert ks._upgrade_line(Path("."), False) == "UPGRADE NOW"

    monkeypatch.setitem(sys.modules, "template_version",
                        types.SimpleNamespace(upgrade_warning=lambda ws: None))
    assert ks._upgrade_line(Path("."), False) is None

    def _boom(_ws):
        raise RuntimeError("bad stamp")

    monkeypatch.setitem(sys.modules, "template_version",
                        types.SimpleNamespace(upgrade_warning=_boom))
    assert ks._upgrade_line(Path("."), False) is None

    monkeypatch.setitem(sys.modules, "template_version", None)
    assert ks._upgrade_line(Path("."), False) is None


def test_worker_protocol_is_the_shared_lib() -> None:
    proto = ks._worker_protocol()
    assert callable(proto.parse_worker_status)


def test_main_in_process_no_color(tmp: Path, monkeypatch, capsys) -> None:
    _clean_switches(monkeypatch)
    ws = _build_fixture_ws(tmp)
    rc = ks.main([str(ws), "--no-color"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "\x1b[" not in out
    assert "OPEN: 2" in out


def test_main_missing_workspace_exit_2(tmp: Path, monkeypatch, capsys) -> None:
    rc = ks.main([str(tmp / "nope")])
    err = capsys.readouterr().err
    assert rc == 2
    assert "ERROR: no workspace state" in err


def test_main_color_when_stdout_is_a_tty(tmp: Path, monkeypatch) -> None:
    _clean_switches(monkeypatch)
    ws = _build_fixture_ws(tmp)

    class _Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    buf = _Tty()
    monkeypatch.setattr(sys, "stdout", buf)
    assert ks.main([str(ws)]) == 0
    assert "\x1b[" in buf.getvalue()


def test_claim_statuses_colon_and_x_edges() -> None:
    text = ("- id: C-1\n  status: OPEN:a:b\n- id: C-2\n  status: 'XOPENX'\n"
            "- id: C-3\n  status: OPEN\n  status: SECOND\n")
    assert ks._claim_statuses(text) == ["OPEN:a:b", "XOPENX", "OPEN"]


def test_read_text_encoding_errors_pinned(tmp_path, monkeypatch) -> None:
    calls: list[tuple] = []
    real_read = Path.read_text

    def spy(self, *args, **kwargs):
        calls.append((args, kwargs))
        return real_read(self, *args, **kwargs)

    ws = _build_fixture_ws(tmp_path)
    monkeypatch.setattr(Path, "read_text", spy)
    ks._claims_board(ws, False)
    ks._worker_lines(ws, False)
    ks._open_trend(ws)
    ks._recent_events(ws)
    assert calls
    for args, kwargs in calls:
        assert not args
        assert kwargs.get("encoding") == "utf-8"
        assert kwargs.get("errors") == "replace"


def test_invalid_utf8_bytes_degrade_to_replacement(tmp_path) -> None:
    ws = tmp_path / "ws"
    (ws / "runs" / "logs").mkdir(parents=True)
    (ws / "claim-register.yaml").write_bytes(
        b"- id: C-1\n  status: OP\xffEN\n")
    (ws / ".convergence_ledger.jsonl").write_bytes(
        b'{"open_count": 1}\n\xff\xfe\n')
    (ws / "runs" / "worker-status-w1.md").write_bytes(
        b"claim C-1 | status: \xffdone\n")
    (ws / "runs" / "logs" / "kunglao-1.jsonl").write_bytes(
        b'{"actor": "a\xff", "action": "x"}\n')
    assert ks._claims_board(ws, False)[0].startswith("  ")
    assert "OP�EN" in ks._claims_board(ws, False)[0]
    assert ks._open_trend(ws) == [1]
    assert "w1" in ks._worker_lines(ws, False)[0]
    events = ks._recent_events(ws)
    assert events and events[0]["actor"] == "a�"


def test_worker_lines_unreadable_dir_does_not_stop(tmp_path) -> None:
    ws = tmp_path / "ws"
    runs = ws / "runs"
    runs.mkdir(parents=True)
    (runs / "worker-status-a.md").mkdir()  # unreadable as a file
    p = runs / "worker-status-b.md"
    p.write_text("no status line here\n", encoding="utf-8")
    _pin_mtime(p, "2026-08-13T03:04:05Z")
    rows = ks._worker_lines(ws, False)
    assert rows == [
        "  b        claim=-  step=-  status=?  heartbeat=03:04:05 UTC"]


def test_open_trend_skip_before_valid_row(tmp_path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".convergence_ledger.jsonl").write_text(
        "null\n" + json.dumps({"open_count": 5}) + "\nnot json\n"
        + json.dumps({"open_count": 7}) + "\n", encoding="utf-8")
    assert ks._open_trend(ws) == [5, 7]


def test_hhmmss_nineteen_char_invalid_slice() -> None:
    assert ks._hhmmss("1234567890123456789") == "23456789"


def test_recent_events_unreadable_dir_does_not_stop(tmp_path) -> None:
    ws = tmp_path / "ws"
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True)
    (logs / "kunglao-a.jsonl").mkdir()
    (logs / "kunglao-b.jsonl").write_text(
        json.dumps({"actor": "b1"}) + "\n", encoding="utf-8")
    assert [e["actor"] for e in ks._recent_events(ws)] == ["b1"]


def test_render_status_exact_colored_and_warning(tmp_path, monkeypatch) -> None:
    _clean_switches(monkeypatch)
    ws = _build_fixture_ws(tmp_path)
    _pin_mtime(ws / "runs" / "worker-status-w1.md", "2026-08-13T03:04:05Z")
    fake = types.SimpleNamespace(upgrade_warning=lambda ws: "UPGRADE NOW")
    monkeypatch.setitem(sys.modules, "template_version", fake)
    plain = ks.render_status(ws, color=False)
    assert plain.splitlines()[-1] == "UPGRADE NOW"
    b = lambda s: f"\x1b[1m{s}\x1b[0m"  # noqa: E731
    colored = ks.render_status(ws, color=True)
    assert colored == "\n".join([
        b("kunglao status") + f" - {ws}",
        b("claims"),
        "  OPEN: 2",
        "  PROVEN: 1",
        "  TOTAL: 3",
        b("active workers"),
        "  w1       claim=C-1  step=x  status=in-progress  "
        "heartbeat=03:04:05 UTC",
        b("convergence progress"),
        "  open trend (last 3 rows): 3 -> 2 -> 0",
        b("runtime overrides"),
        "  (none — all switches at declared defaults)",
        b("recent events"),
        "  [03:00:00] orchestrator verify claim=C-3 "
        "artifact=facts/F003.md exit=0 detail=L1 PASS",
        b("UPGRADE NOW"),
    ])


def test_render_status_empty_workspace_exact_lines(tmp_path, monkeypatch) -> None:
    _clean_switches(monkeypatch)
    ws = tmp_path / "empty"
    ws.mkdir()
    assert ks.render_status(ws, color=False) == "\n".join([
        f"kunglao status - {ws}",
        "claims",
        "  (no claim-register.yaml)",
        "active workers",
        "  (no runs/)",
        "convergence progress",
        "  (no .convergence_ledger.jsonl yet)",
        "runtime overrides",
        "  (none — all switches at declared defaults)",
        "recent events",
        "  (no kunglao-*.jsonl events yet)",
    ])


def test_main_help_and_missing_register_and_no_color_on_tty(
        tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("COLUMNS", "500")
    with pytest.raises(SystemExit) as ei:
        ks.main(["--help"])
    assert ei.value.code == 0
    out = capsys.readouterr().out
    assert "kunglao-status — disk-rendered observability panel" in out
    assert "workspace root" in out
    assert "plain text output (no ANSI escapes)" in out
    # existing dir without claim-register.yaml is not a workspace
    bare = tmp_path / "bare"
    bare.mkdir()
    assert ks.main([str(bare)]) == 2
    assert "claim-register.yaml missing" in capsys.readouterr().err
    # --no-color wins even when stdout is a TTY
    _clean_switches(monkeypatch)
    ws = _build_fixture_ws(tmp_path)

    class _Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    buf = _Tty()
    monkeypatch.setattr(sys, "stdout", buf)
    assert ks.main([str(ws), "--no-color"]) == 0
    assert "\x1b[" not in buf.getvalue()
