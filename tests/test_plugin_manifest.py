# -*- coding: utf-8 -*-
"""tests/test_plugin_manifest.py — issue #366 minimal v0.1 plugin manifest (TDD).

Contract: kunglao-agent v0.1 ships a metadata-only plugin manifest so version
0.1 is visible to the Claude Code plugin manager. Scope is minimal by
design (#366): identity fields only, NO component wiring (skills/hooks/
commands — that migration is #364, v1.0 track).

Facts guarded here:
1. .claude-plugin/plugin.json exists with name/description/version/author/
   homepage/license — exactly the #366 field set, no behavioral surface.
2. Version triple-equality: pyproject.toml == release-manifest.yaml ==
   plugin.json == CHANGELOG [0.1] (single source stays pyproject).
3. README.md documents BOTH install paths: plugin (skills-directory, via the
   manifest) and the existing skill-dir clone path.
4. The manifest is metadata-only: it declares no component paths (the
   7f5f179 breakage came from `skills: ["./"]`, not from metadata).

Supersedes the #93 "no .claude-plugin/" guard (user decision 2026-08-15,
issue #366): a metadata-only manifest does not change skill identity for
plain-skill installs; the amended guard lives in test_skill_invocation.py.
"""
from __future__ import annotations

import json
import re
try:  # tomllib is 3.11+ stdlib; tomli backfill keeps tests on the 3.10 floor (#352)
    import tomllib
except ImportError:
    import tomli as tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_MANIFEST = ROOT / ".claude-plugin" / "plugin.json"
PYPROJECT = ROOT / "pyproject.toml"
RELEASE_MANIFEST = ROOT / "release-manifest.yaml"
CHANGELOG = ROOT / "CHANGELOG.md"
README = ROOT / "README.md"

def _pyproject_version() -> str:
    """The release identity, read from the declared single source."""
    pyproject = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return pyproject["project"]["version"]


# v0.1.6-rc1 (owner ruling): every face - pyproject.toml, release-manifest
# .yaml, .claude-plugin/plugin.json, .claude-plugin/marketplace.json -
# carries the SAME release string. "0.1.6-rc1" is simultaneously strict
# semver (prerelease "-rc1") and PEP 440 (normalized as-is), so the 258-era
# face split (pyproject PEP 440 vs plugin strict X.Y.Z, needed for the
# "0.1.5.post1" lineage) is gone. The expected version DERIVES from
# pyproject; the absolute release pin lives in tests/test_changelog.py.
EXPECTED_VERSION = _pyproject_version()
PLUGIN_VERSION = EXPECTED_VERSION
# The #366 field set: identity metadata only (issue body scope item 1).
REQUIRED_FIELDS = {"name", "description", "version", "author", "homepage",
                   "license", "mcpServers"}
# Component-path fields that would change runtime behavior (#364, not #366).
# #408 (owner verdict 2026-09-27) amends the #366 metadata-only scope:
# `mcpServers` is now a DECLARED field (plugin-carried MCP — camoufox-
# reverse ships with the plugin; zero registration in any workspace, the
# root-owned ~/.claude.json sudo trap is unreachable by construction).
# It is NOT component-path wiring (no skills/commands/agents identity
# surface — the 7f5f179 breakage class) and the identity fields of the
# original pin stay exactly as they were.
FORBIDDEN_FIELDS = {"skills", "commands", "agents", "hooks",
                    "lspServers", "outputStyles", "workflows"}


def _manifest() -> dict:
    assert PLUGIN_MANIFEST.exists(), \
        ".claude-plugin/plugin.json missing (issue #366 v0.1 deliverable)"
    return json.loads(PLUGIN_MANIFEST.read_text(encoding="utf-8"))


# ---------- manifest exists and is minimal ----------

def test_manifest_exists_and_minimal():
    m = _manifest()
    assert m["name"] == "kunglao-agent"
    assert m["version"] == PLUGIN_VERSION
    assert isinstance(m["description"], str) and m["description"].strip()
    assert m["author"].get("name"), "author.name missing"
    assert m["homepage"].startswith("https://"), "homepage must be an https URL"
    assert m["license"] == "AGPL-3.0-only"


def test_manifest_declares_only_the_366_field_set():
    """Schema pin: exactly the #366 identity fields + the #408 mcpServers
    carriage, no component-path wiring.

    Required fields absent → manifest invalid; component-path fields
    present → scope creep into #364 (behavioral surface must soak before
    v1.0). mcpServers is the #408 amendment (plugin-carried MCP), not a
    #364 component path.
    """
    m = _manifest()
    assert set(m) == REQUIRED_FIELDS, (
        f"manifest keys {sorted(set(m))} != #366+#408 field set "
        f"{sorted(REQUIRED_FIELDS)}"
    )
    # #408: the carriage must be real — camoufox-reverse ships with the
    # plugin (workspace-init never needs a user-level registration).
    servers = m["mcpServers"]
    assert isinstance(servers, dict) and "camoufox-reverse" in servers


def test_manifest_forbids_component_paths():
    m = _manifest()
    forbidden = sorted(FORBIDDEN_FIELDS & set(m))
    assert not forbidden, (
        f"manifest declares component fields {forbidden} — that is #364 "
        f"(behavioral surface), out of #366 scope"
    )


def test_manifest_description_is_readme_one_liner():
    m = _manifest()
    text = README.read_text(encoding="utf-8")
    match = re.search(r"^# kunglao-agent\n\n(.+)$", text, re.MULTILINE)
    assert match, "README opening one-liner not found"
    # the reworked README bolds the one-liner (2026-10-08); bold is
    # presentation — the description carries the plain text
    assert m["description"] == match.group(1).strip().strip("*"), (
        "plugin.json description must be the README opening one-liner"
    )


# ---------- version triple-equality ----------

def test_version_triple_equality():
    manifest = _manifest()
    pyproject = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    release = yaml.safe_load(RELEASE_MANIFEST.read_text(encoding="utf-8"))
    changelog = CHANGELOG.read_text(encoding="utf-8")

    py = pyproject["project"]["version"]
    rel = release["version"]
    cl = re.search(r"^## \[0\.1\.1\]", changelog, re.MULTILINE)
    assert cl, "CHANGELOG missing the [0.1.1] header"

    # Python-side sources carry the PEP 440 string; the Claude plugin
    # manifests carry the semver form of the same release (scanner
    # requires strict semver — see PLUGIN_VERSION above). (Issue 258.)
    assert py == rel == EXPECTED_VERSION, (
        f"version drift: pyproject={py} release-manifest={rel}"
    )
    assert manifest["version"] == PLUGIN_VERSION, (
        f"plugin.json must carry the semver form: {manifest['version']}"
    )


# ---------- README documents both install paths ----------

def test_readme_documents_install():
    # 2026-09-06 re-pin (#96): the rewrite trimmed the install section to the
    # marketplace path + the --plugin-dir dev alternative; the legacy
    # ~/.claude/skills clone path and the manifest-path pointer are gone by
    # design (owner no-backcompat ruling). Pin both shipped install commands.
    text = README.read_text(encoding="utf-8")
    assert "## Quick start" in text and "### 1. Install" in text, \
        "README missing the Quick start install section anchor"
    assert "/plugin marketplace add amd2g2zz/kunglao-agent" in text, \
        "README must document the marketplace add command"
    assert "/plugin install kunglao-agent@kunglao-agent" in text, \
        "README must document the plugin install command"
    assert "--plugin-dir" in text, \
        "README must keep the --plugin-dir development alternative"


def test_readme_no_longer_forbids_claude_plugin():
    """#366 supersedes the #93 README prohibition — the shipped manifest is
    metadata-only, so the blanket 'Do NOT add .claude-plugin/' warning is
    stale. A scoped warning (no component fields) may remain."""
    text = README.read_text(encoding="utf-8")
    assert "Do NOT add a `.claude-plugin/` directory" not in text


# ---------- release-manifest knowledge declaration ----------

def test_plugin_manifest_declared_in_release_manifest():
    """Declaration-scan contract: shipped assets get receipt digests. The
    plugin manifest is shipped knowledge (identity metadata), declared under
    assets.knowledge so release_receipt --check covers it."""
    release = yaml.safe_load(RELEASE_MANIFEST.read_text(encoding="utf-8"))
    declared = release["assets"].get("knowledge", [])
    assert ".claude-plugin/plugin.json" in declared, (
        "release-manifest.yaml assets.knowledge must declare "
        ".claude-plugin/plugin.json (declaration-scan contract, #366)"
    )

# ---------- marketplace.json (v0.1 ships it, issue #352) ----------

MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
GITHUB_URL = "https://github.com/amd2g2zz/kunglao-agent"

# Schema source: https://code.claude.com/docs/en/plugin-marketplaces
# ("Marketplace schema"). Top-level REQUIRED: name, owner (object, name
# required), plugins. Plugin entry REQUIRED: name, source; the standard
# metadata fields (description/version/author/homepage/license) are optional
# per-entry. `source` must be a schema-conformant source spec — a git URL is
# encoded as {"source": "url", "url": ...}, never as a bare string (a bare
# string is a relative-path source).
MARKETPLACE_REQUIRED_TOP = {"name", "owner", "plugins"}
MARKETPLACE_REQUIRED_OWNER = {"name"}
MARKETPLACE_REQUIRED_ENTRY = {"name", "source"}


def _marketplace() -> dict:
    assert MARKETPLACE.exists(), \
        ".claude-plugin/marketplace.json missing (v0.1 ships it, issue #352)"
    return json.loads(MARKETPLACE.read_text(encoding="utf-8"))


def test_marketplace_exists_with_identity():
    mp = _marketplace()
    assert mp["name"] == "kunglao-agent", "marketplace name (kebab-case id)"
    assert mp["owner"]["name"] == "amd2g2zz", "marketplace owner"


def test_marketplace_schema_required_fields_present():
    """Schema pin: every field the plugin-marketplaces schema marks REQUIRED
    is present at its level (top / owner / plugin entry)."""
    mp = _marketplace()
    assert MARKETPLACE_REQUIRED_TOP <= set(mp), (
        f"marketplace keys {sorted(set(mp))} missing required "
        f"{sorted(MARKETPLACE_REQUIRED_TOP - set(mp))}"
    )
    assert MARKETPLACE_REQUIRED_OWNER <= set(mp["owner"])
    assert len(mp["plugins"]) == 1, "v0.1 marketplace ships exactly one plugin"
    assert MARKETPLACE_REQUIRED_ENTRY <= set(mp["plugins"][0])


def test_marketplace_plugin_entry_matches_plugin_json():
    """The marketplace entry mirrors the shipped metadata-only manifest
    (#366): same identity, version pinned to 0.1, source is the GitHub URL
    in schema-conformant url-source form."""
    mp = _marketplace()
    m = _manifest()
    entry = mp["plugins"][0]
    assert entry["name"] == "kunglao-agent"
    assert entry["source"] == {"source": "url", "url": GITHUB_URL}, (
        "plugin source must be the GitHub URL as a url-type source spec"
    )
    assert entry["version"] == PLUGIN_VERSION
    assert isinstance(entry["description"], str) and entry["description"].strip()
    assert entry["description"] == m["description"], (
        "marketplace description must be the README opening one-liner "
        "(same string as plugin.json)"
    )
    assert entry["author"]["name"] == m["author"]["name"]
    assert entry["homepage"] == m["homepage"]
    assert entry["license"] == m["license"]


# ---------- marketplace skills path form ----------

MARKETPLACE_SKILL_PATH = re.compile(r"^\./skills/[A-Za-z0-9._-]+$")
EXPECTED_MARKETPLACE_SKILLS = {"init", "analysis", "resume", "upgrade", "help",
                               "kunglao-agent"}


def test_marketplace_skills_are_plugin_relative_paths():
    """Claude Code 2.1.270 rejects bare skill names in a marketplace entry.

    Each `skills` entry must be a plugin-root-relative path of the form
    "./skills/<name>" that resolves to a real skill directory carrying
    SKILL.md; bare names and absolute paths fail the marketplace schema.
    """
    entry = _marketplace()["plugins"][0]
    skills = entry["skills"]
    assert isinstance(skills, list) and skills, \
        "plugins[0].skills must be a non-empty list"
    for item in skills:
        assert isinstance(item, str), f"skills entry must be a string: {item!r}"
        assert MARKETPLACE_SKILL_PATH.match(item), (
            f"skills entry {item!r} is not a plugin-root-relative "
            f'"./skills/<name>" path — bare names and absolute paths are '
            f"rejected by the marketplace schema"
        )
    names = [Path(item).name for item in skills]
    for name, item in zip(names, skills):
        skill_dir = ROOT / item
        assert skill_dir.is_dir(), (
            f"skills entry {item!r} does not resolve to an existing "
            f"directory under the plugin root"
        )
        assert (skill_dir / "SKILL.md").is_file(), (
            f"skills entry {item!r} does not contain SKILL.md"
        )
    assert set(names) == EXPECTED_MARKETPLACE_SKILLS, (
        f"marketplace skills {sorted(names)} != "
        f"{sorted(EXPECTED_MARKETPLACE_SKILLS)}"
    )


def test_marketplace_declared_in_release_manifest():
    """Declaration-scan contract: shipped assets get receipt digests. The
    marketplace catalog is shipped knowledge, declared under assets.knowledge
    next to plugin.json."""
    release = yaml.safe_load(RELEASE_MANIFEST.read_text(encoding="utf-8"))
    declared = release["assets"].get("knowledge", [])
    assert ".claude-plugin/marketplace.json" in declared, (
        "release-manifest.yaml assets.knowledge must declare "
        ".claude-plugin/marketplace.json (declaration-scan contract, #352)"
    )


# ---------- README: project-intro rewrite pins (issue #352) ----------

def test_readme_documents_marketplace_install_path():
    """The marketplace add command is the primary install path (verified
    against https://code.claude.com/docs/en/plugin-marketplaces —
    `/plugin marketplace add owner/repo`)."""
    text = README.read_text(encoding="utf-8")
    assert "/plugin marketplace add amd2g2zz/kunglao-agent" in text, \
        "README must document the marketplace add command as the primary path"


def test_readme_states_python310_and_rejects_python2():
    text = README.read_text(encoding="utf-8")
    assert "Python 3.10" in text, "README must state the Python 3.10+ floor"
    assert "Python 2 is not supported" in text, (
        "README must state plainly that Python 2 is not supported"
    )


def test_readme_has_worked_analysis_case():
    """The missing 案例分析: a walkthrough section labeled as synthetic."""
    # 2026-09-06 re-pin (#96): the walkthrough section was renamed to
    # "## What a run looks like"; the synthetic-labeling requirement is kept
    # unchanged and is carried by that section's lead-in line.
    text = README.read_text(encoding="utf-8")
    assert "## What a run looks like" in text, \
        "README must carry the worked analysis walkthrough section"
    assert "synthetic" in text, (
        "the worked case must be labeled representative/synthetic, "
        "not presented as a real measured result"
    )
