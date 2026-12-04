# Tasks

## 1. RED — the templates face pins

- [x] 1.1 RED `tests/test_rollout_templates.py`: the probe group loads
  with version + nodes; an unknown kind refuses naming the kind; every
  artifact on disk draws its slots only from its kind's param spec
- [x] 1.2 RED: same inputs render a byte-identical block (insertion-
  order immunity); the block records ref + version + effective params;
  rendering never mutates the input mapping
- [x] 1.3 RED: fail-closed naming the offender — unknown slot, missing
  required param (the wall's refusal), unknown param, malformed ref,
  version mismatch, ref/action mismatch

## 2. GREEN — the faces

- [x] 2.1 `scripts/rlvr/prompt_templates.py`: load/resolve/render,
  frozen dataclasses, `RenderedTemplate.block()`
- [x] 2.2 `scripts/rlvr/templates/probe.yaml`: probe v1, two nodes
- [x] 2.3 `hooks/lib_kunglao.py`: `dispatch_prompt_template` read face
- [x] 2.4 `hooks/dispatch_gate.py`: `_rollout_template_face` + ALLOW-
  tail wiring (before the allow-tail row producers); format-class face
  for declared-but-broken; byte-identical when the field is absent
- [x] 2.5 `scripts/event_taxonomy.py`: the `prompt_template_rendered`
  EMIT_ACTIONS word

## 3. Registrations (LAST)

- [x] 3.1 `openspec validate rollout-prompt-templates --strict`
- [x] 3.2 deploy manifest regen (`--write` then `--verify`)
- [x] 3.3 `scripts/README.md` row for `prompt_templates.py`
- [x] 3.4 evidence dir + staged shas in the relay notes
