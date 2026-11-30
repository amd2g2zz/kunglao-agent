# Proposal

## Why

The 2026-11-28 action-template architecture ruling says each rollout
action carries a prompt template GROUP (a >=1-node workflow) that
parameters render — training-free (templates are files, rendering is
deterministic string work). Today only the parameter CONTRACT exists
(`scripts/rlvr/action_params.py`: strict per-kind specs, auditable
defaults); the template ARTIFACT is missing, and the worker behavior
text is the static kunglao-worker agent file. A rollout chain cannot
carry per-action prompt workflows until the artifact and its render /
envelope faces exist.

## What Changes

- **The templates face**: `scripts/rlvr/prompt_templates.py` beside
  `action_params.py` — per action kind, one versioned artifact
  `scripts/rlvr/templates/<kind>.yaml` (a template GROUP: version +
  >=1 nodes, each node a prompt segment whose `{slot}` tokens draw only
  from that kind's param spec). Loading, ref resolution, and rendering
  are fail-closed: an unknown kind, malformed or mismatched
  `<kind>/v<N>` ref, missing required param (through the ONE param
  wall `action_params.normalize_params`), unknown param, or unknown
  slot refuses, naming the offender. Rendering is deterministic
  (byte-identical block for identical inputs) and pure (the input
  mapping is never mutated). The rendered block records the template
  id + version + the effective params (the auditable-defaults
  precedent).
- **The envelope face**: the kunglao_dispatch payload gains an
  additive `prompt_template` block
  (`{"action", "params", "template_ref"}`), read through the new
  `hooks/lib_kunglao.dispatch_prompt_template` single-source read face.
- **The dispatch-gate face**: at the ALLOW tail (before the
  allow-tail row producers), a declared template renders into ONE
  additionalContext block + one `prompt_template_rendered` trace row
  (word registered in the EMIT_ACTIONS vocabulary); a declared-but-
  broken template takes the gate-layering format-class face (loud
  demoted verdict + durable sidecar row, nothing of the template
  injects); the field absent is byte-identical to the pre-change gate.
- **First pin**: the `probe` action kind (v1, 2 nodes), proven
  end-to-end from artifact through gate injection and the audit row.

Training-free throughout: the artifact is a file; rendering is string
work; no model call is added anywhere.
