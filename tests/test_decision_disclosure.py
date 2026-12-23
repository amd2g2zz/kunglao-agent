# -*- coding: utf-8 -*-
"""tests/test_decision_disclosure.py — devkit/decision_disclosure.py contract.

Every segment handoff must carry a "## Decisions beyond the spec" section.
Each discretionary policy entry names its sanction (owner ruling / issue
clause / issue reference), or the section says `none — <reason>`. Missing
sections and unsanctioned policy choices fail acceptance.

Fixtures pin:
  * the FIFO ordering shape with no disclosure fails;
  * a section with an unsanctioned policy entry fails;
  * `none — <reason>` and sanctioned entries pass;
  * the chain reader refuses a post-effective accepted segment without a
    handoff, and passes one with it;
  * accepted segments dated before the disclosure boundary are not
    re-checked (older chains stay clean);
  * non-accepted segments are not checked yet.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
DISCLOSURE = REPO_ROOT / "devkit" / "decision_disclosure.py"
CHAIN_TOOL = REPO_ROOT / "devkit" / "chain_acceptance.py"

#: After the disclosure boundary; the chain fixtures below use handed_off
#: closeouts so no ancestry lookup (and no staleness clock) is involved.
POST_TS = "2026-12-12T00:00:00Z"
PRE_TS = "2026-11-01T00:00:00Z"

FIFO_UNDISCLOSED = """\
# handoff

## What changed

- picked the first dispatchable claim in register order
"""

NONE_DISCLOSED = """\
# handoff

## Decisions beyond the spec

none — every ordering choice is pinned by the segment spec
"""

SANCTIONED = """\
# handoff

## Decisions beyond the spec

- Claim selection ordering: owner ruling of 2026-12-01 pins register order.
- Retry threshold constant: issue clause in the acceptance section.
"""

UNSANCTIONED = """\
# handoff

## Decisions beyond the spec

- Claim selection is FIFO in register order.
"""

EMPTY_SECTION = """\
# handoff

## Decisions beyond the spec

## Next

- finish the segment
"""


def _run_disclosure(handoff: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(DISCLOSURE), "check-handoff", str(handoff)],
        capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT),
        errors="replace")


def _out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (r.stderr or "")


def _record(accepted_ts: str = POST_TS, handoff: str | None = None) -> dict:
    seg = {"id": "s1", "kind": "develop", "owner": "s1-agent",
           "status": "accepted", "updated_at": accepted_ts}
    if handoff is not None:
        seg["handoff"] = handoff
    return {
        "schema": "dev-chain/2",
        "chain": "E-TEST",
        "segments": [
            seg,
            {"id": "end", "kind": "closeout", "owner": "end-agent",
             "status": "handed_off", "updated_at": accepted_ts},
        ],
    }


def _run_chain(chain_dir: Path) -> subprocess.CompletedProcess:
    chain_json = chain_dir / "chain.json"
    return subprocess.run(
        [sys.executable, str(CHAIN_TOOL), "check", str(chain_json)],
        capture_output=True, text=True, timeout=120, cwd=str(REPO_ROOT),
        errors="replace")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_missing_section_fails(tmp_path: Path) -> None:
    handoff = tmp_path / "handoff.md"
    _write(handoff, FIFO_UNDISCLOSED)
    r = _run_disclosure(handoff)
    assert r.returncode == 1, _out(r)
    assert "Decisions beyond the spec" in _out(r)


def test_none_with_reason_passes(tmp_path: Path) -> None:
    handoff = tmp_path / "handoff.md"
    _write(handoff, NONE_DISCLOSED)
    r = _run_disclosure(handoff)
    assert r.returncode == 0, _out(r)


def test_sanctioned_entries_pass(tmp_path: Path) -> None:
    handoff = tmp_path / "handoff.md"
    _write(handoff, SANCTIONED)
    r = _run_disclosure(handoff)
    assert r.returncode == 0, _out(r)


def test_unsanctioned_policy_choice_fails(tmp_path: Path) -> None:
    """The FIFO shape: an ordering policy with no sanction named."""
    handoff = tmp_path / "handoff.md"
    _write(handoff, UNSANCTIONED)
    r = _run_disclosure(handoff)
    assert r.returncode == 1, _out(r)
    assert "sanction" in _out(r)


def test_empty_section_fails(tmp_path: Path) -> None:
    handoff = tmp_path / "handoff.md"
    _write(handoff, EMPTY_SECTION)
    r = _run_disclosure(handoff)
    assert r.returncode == 1, _out(r)


def test_chain_refuses_missing_handoff_after_the_boundary(tmp_path: Path) -> None:
    chain_dir = tmp_path / "chain"
    _write(chain_dir / "chain.json",
           json.dumps(_record(POST_TS), indent=2))
    r = _run_chain(chain_dir)
    assert r.returncode == 1, _out(r)
    assert "Decisions beyond the spec" in _out(r)
    assert "s1" in _out(r)


def test_chain_passes_with_a_valid_handoff(tmp_path: Path) -> None:
    chain_dir = tmp_path / "chain"
    _write(chain_dir / "chain.json",
           json.dumps(_record(POST_TS), indent=2))
    _write(chain_dir / "s1" / "handoff.md", NONE_DISCLOSED)
    r = _run_chain(chain_dir)
    assert r.returncode == 0, _out(r)


def test_older_accepted_segments_are_not_re_checked(tmp_path: Path) -> None:
    chain_dir = tmp_path / "chain"
    _write(chain_dir / "chain.json",
           json.dumps(_record(PRE_TS), indent=2))
    r = _run_chain(chain_dir)
    assert r.returncode == 0, _out(r)


def test_handoff_path_override_is_honoured(tmp_path: Path) -> None:
    chain_dir = tmp_path / "chain"
    _write(chain_dir / "chain.json",
           json.dumps(_record(POST_TS, handoff="custom/s1.md"), indent=2))
    _write(chain_dir / "custom" / "s1.md", SANCTIONED)
    r = _run_chain(chain_dir)
    assert r.returncode == 0, _out(r)


def test_working_segments_are_not_checked_yet(tmp_path: Path) -> None:
    chain_dir = tmp_path / "chain"
    # a working row is not disclosure-checked; the timestamp must sit
    # inside the working-row staleness window (12h) — a fixed calendar
    # date would turn this test red once the clock passes the threshold
    now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = _record(now_ts)
    record["segments"][0]["status"] = "working"
    record["segments"][0]["owner"] = "s1-agent"
    _write(chain_dir / "chain.json", json.dumps(record, indent=2))
    r = _run_chain(chain_dir)
    assert r.returncode == 0, _out(r)
