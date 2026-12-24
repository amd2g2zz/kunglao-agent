# devkit/gc/_hooks_bridge.py — devkit/gc-side bridge to the hooks/ by-path
# loader (#863 Family B, #671 authority). Mirrors scripts/_hooks_path.py:
# a guarded APPEND of hooks/ (never insert(0): reordering hooks/ ahead of
# earlier domains is the shared-name-twin shadow #671 removes), then the
# re-export of the ONE importlib by-path loader face the contract allows.
#
# The gc _common.py is loaded through that loader under its private module
# name ("_gc_common") — get-or-create semantics give every gc leg (and every
# process shape: script / ratchet subprocess / test by-path load) a single
# shared instance without bare-import shadowing.
from __future__ import annotations

import sys
from pathlib import Path

_HOOKS_DIR = str(Path(__file__).resolve().parents[2] / "hooks")
if _HOOKS_DIR not in sys.path:
    sys.path.append(_HOOKS_DIR)

from _path_hygiene import load_module_by_path  # noqa: E402,F401  (#671 authority)

#: the gc _common, loaded through the delegated loader (get-or-create)
C = load_module_by_path(
    "_gc_common", Path(__file__).resolve().parent / "_common.py")
