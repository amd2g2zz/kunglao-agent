# -*- coding: utf-8 -*-
"""prompt_templates.py — the rollout prompt-template face (Card A of the
rollout chain; the action-template architecture ruling).

The ruling: each action carries a prompt template GROUP (a >=1-node
workflow) that parameters render. The parameter CONTRACT lives beside
this face (rlvr.action_params — strict per-kind specs, auditable
defaults); the ARTIFACT lives in ``rlvr/templates/<kind>.yaml`` — one
versioned file per action kind, each file a list of nodes, each node a
prompt segment whose ``{slot}`` tokens name params of that kind's spec.

Training-free by construction: templates are files, rendering is
deterministic string work — no model call anywhere in this module.

Fail-closed at every wall, naming the offender (the action_params
refusal pattern):

  - a kind with no template file refuses (TemplateRenderError);
  - a malformed ``<kind>/v<N>`` ref, or a ref whose kind/version
    disagrees with the artifact on disk, refuses — the ref is what the
    rendered block records, so it can never quietly name other content;
  - params are validated through the ONE param wall
    (``action_params.normalize_params``) — missing required / unknown
    params refuse with ActionParamError;
  - a ``{slot}`` the effective params do not know refuses
    (TemplateRenderError naming the slot).

Auditability (the action_params precedent): the rendered block records
the template id + version + the EFFECTIVE params — the row shows what
was rendered, never a silent absence. Rendering returns NEW frozen
objects; the input mapping is never mutated.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from rlvr import action_params

#: the versioned template-group artifacts, one file per action kind,
#: co-located with the face that parses/validates/renders them.
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

#: ``{slot}`` — a lowercase identifier in braces. Anything else in the
#: text (JSON braces, empty braces, uppercase) is literal prose and is
#: never touched; a matched identifier that is not an effective param
#: name refuses at render time.
_SLOT_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")

#: ``<kind>/v<N>`` — the envelope's template_ref grammar.
_REF_RE = re.compile(r"([a-z][a-z0-9_]*)/v([0-9]+)")


class TemplateRenderError(ValueError):
    """The template artifact or the declared reference violates the
    template contract. Fail-closed; the message always names the
    offending slot / ref / kind."""


@dataclass(frozen=True)
class TemplateNode:
    """One workflow node: a prompt segment with rendered slots."""

    node_id: str
    text: str


@dataclass(frozen=True)
class TemplateGroup:
    """One kind's versioned template group (the >=1-node workflow)."""

    kind: str
    version: int
    nodes: tuple[TemplateNode, ...]


@dataclass(frozen=True)
class RenderedTemplate:
    """A rendered group: the audit identity (ref, kind, version), the
    EFFECTIVE params (defaults filled, the action_params precedent), one
    rendered segment per node in node order, and the node ids the
    segments were rendered from."""

    template_ref: str
    kind: str
    version: int
    params: Mapping[str, Any]
    segments: tuple[str, ...]
    node_ids: tuple[str, ...] = ()

    def block(self) -> str:
        """The deterministic text block the dispatch envelope carries —
        header (ref + effective params) then the labeled segments."""
        params_line = ", ".join(
            f"{name}={self.params[name]!s}"
            for name in sorted(self.params))
        lines = [
            "[rollout prompt template] "
            f"{self.template_ref} (action: {self.kind})",
            f"params: {params_line}",
            "segments:",
        ]
        for idx, segment in enumerate(self.segments, start=1):
            node_id = (self.node_ids[idx - 1]
                       if idx - 1 < len(self.node_ids) else "")
            label = f"{idx}/{len(self.segments)} {node_id}".rstrip()
            lines.append(f"[{label}] {segment}")
        return "\n".join(lines)


def slot_names(text: str) -> list[str]:
    """The ``{slot}`` names a template segment draws on, in order of
    appearance (the artifact-hygiene pin reads this)."""
    return _SLOT_RE.findall(text)


def load_group(kind: str) -> TemplateGroup:
    """Load + validate ``rlvr/templates/<kind>.yaml``. Fail-closed: a
    missing file, a non-mapping document, a missing/invalid version, an
    empty/malformed nodes list, or duplicate node ids all raise
    TemplateRenderError naming the kind."""
    path = TEMPLATES_DIR / f"{kind}.yaml"
    if not path.is_file():
        raise TemplateRenderError(
            f"prompt template: no template group for kind {kind!r} "
            f"(expected {path.name})")
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, Mapping):
        raise TemplateRenderError(
            f"prompt template: {kind!r} artifact must be a mapping")
    version = doc.get("version")
    if isinstance(version, bool) or not isinstance(version, int) \
            or version < 1:
        raise TemplateRenderError(
            f"prompt template: {kind!r} artifact needs an integer "
            f"version >= 1, got {version!r}")
    raw_nodes = doc.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise TemplateRenderError(
            f"prompt template: {kind!r} artifact needs a non-empty "
            f"nodes list")
    seen: set[str] = set()
    nodes: list[TemplateNode] = []
    for raw in raw_nodes:
        if not isinstance(raw, Mapping):
            raise TemplateRenderError(
                f"prompt template: {kind!r} node must be a mapping")
        node_id = raw.get("node_id")
        text = raw.get("text")
        if not isinstance(node_id, str) or not node_id.strip():
            raise TemplateRenderError(
                f"prompt template: {kind!r} node needs a non-empty "
                f"node_id")
        if not isinstance(text, str):
            raise TemplateRenderError(
                f"prompt template: {kind!r} node {node_id!r} needs "
                f"text")
        if node_id in seen:
            raise TemplateRenderError(
                f"prompt template: {kind!r} repeats node_id "
                f"{node_id!r}")
        seen.add(node_id)
        nodes.append(TemplateNode(node_id=node_id, text=text))
    return TemplateGroup(kind=kind, version=version,
                         nodes=tuple(nodes))


def resolve_ref(template_ref: str) -> TemplateGroup:
    """Resolve a ``<kind>/v<N>`` reference to its group. The ref is the
    audit key, so it is validated against the artifact: a malformed ref,
    an unknown kind, or a version mismatch refuses."""
    if not isinstance(template_ref, str):
        raise TemplateRenderError(
            f"prompt template: template_ref must be a string, got "
            f"{type(template_ref).__name__}")
    m = _REF_RE.fullmatch(template_ref.strip())
    if m is None:
        raise TemplateRenderError(
            f"prompt template: template_ref {template_ref!r} is not "
            f"<kind>/v<N>")
    kind, version = m.group(1), int(m.group(2))
    group = load_group(kind)
    if group.version != version:
        raise TemplateRenderError(
            f"prompt template: template_ref {template_ref!r} does not "
            f"match the artifact on disk (version {group.version})")
    return group


def render_group(group: TemplateGroup,
                 params: Mapping | None) -> RenderedTemplate:
    """Render ``group`` at ``params`` — the deterministic core.

    Params go through the ONE wall first (normalize_params: required
    validated, optional filled at defaults, unknown refused); each
    ``{slot}`` is then substituted from the EFFECTIVE params — a slot
    the wall does not know refuses naming the slot. Pure: a new frozen
    object every call; the input mapping is never mutated.
    """
    effective = action_params.normalize_params(group.kind, params)
    segments: list[str] = []

    def _substitute(match: re.Match) -> str:
        slot = match.group(1)
        if slot not in effective:
            raise TemplateRenderError(
                f"prompt template: {group.kind!r} v{group.version} "
                f"renders unknown slot {slot!r} — not an effective "
                f"param of the {group.kind!r} spec")
        return str(effective[slot])

    for node in group.nodes:
        segments.append(_SLOT_RE.sub(_substitute, node.text))
    return RenderedTemplate(
        template_ref=f"{group.kind}/v{group.version}",
        kind=group.kind,
        version=group.version,
        params=effective,
        segments=tuple(segments),
        node_ids=tuple(n.node_id for n in group.nodes),
    )


def render_declared(block: Mapping) -> RenderedTemplate:
    """Render the dispatch envelope's ``prompt_template`` block —
    ``{"action": <kind>, "params": {...}, "template_ref": "<kind>/v<N>"}``.

    The declared action and the ref are bound BEFORE rendering: a block
    whose action disagrees with its template_ref refuses (the ref is
    what the rendered block records, so it must name what was declared).
    """
    if not isinstance(block, Mapping):
        raise TemplateRenderError(
            "prompt template: the declared block must be a mapping")
    action = block.get("action")
    if not isinstance(action, str) or not action.strip():
        raise TemplateRenderError(
            "prompt template: declared block needs a non-empty "
            "'action' (the closed action kind)")
    template_ref = block.get("template_ref")
    if not isinstance(template_ref, str) or not template_ref.strip():
        raise TemplateRenderError(
            "prompt template: declared block needs a non-empty "
            "'template_ref' (<kind>/v<N>)")
    group = resolve_ref(template_ref)
    if group.kind != action:
        raise TemplateRenderError(
            f"prompt template: declared action {action!r} disagrees "
            f"with template_ref {template_ref!r}")
    return render_group(group, block.get("params"))
