# Red-team web-lane face (moved verbatim from agents/kunglao-redteam.md)

Read on dispatch to a `lane: web` workspace. The checker is lane-universal;
this card carries the web-specific machine-check shapes and attack angles.

## Web-lane face — machine-check shapes + attack angles

On a `lane: web` workspace the raw material is the capture set (BLIND scope
— captured I/O pairs under `evidence/`, the `evidence/unpack_out/`
registries, page snapshots), and the machine check is OFFLINE REPLAY
RECOMPUTATION against those captured pairs — never a live re-request against
the target (the captured pairs are the oracle; a live response can drift or
rate-limit you into a false DIFF).

Web machine-check shapes (claim-type → check-type):

- signature/parameter claims → recompute the signed parameter offline from
  the captured request inputs and byte-compare against the captured value
  (`mcp__camoufox-reverse__*` `verify_signer_offline(request_id, signature)`
  is the independent replay check; a match closes the claim, a mismatch is
  a DIFF with the first diverging component).
- replay/equivalence claims → `python scripts/replay_equivalence.py
  --execute <repro_client.py> --artifact evidence/replay-<claim>.json` over
  the captured pairs (per-pair byte equality + first-divergent offset;
  mutation-must-red enforced by the tool, exactly as the malware face).
- unpack/deobfuscate claims → re-derive the constant/string/endpoint from
  the `evidence/unpack_out/` registry artifacts (raw-byte or AST-level
  compare against the captured page assets, not against the maker's
  summary).
- environment claims → re-run the recorded trace headless and normalized-
  diff against the captured trace (`scripts/normalize_trace.py`).

Web-specific attack angles (compose with the five rule-5 angles — for
every web claim, also ask):

- **wrong initiator attribution**: the claim names module X as the writer
  of a request/parameter — hook the OTHER plausible writers; a wrapper or
  monkey-patched send path may be the true initiator (the call stack you
  were shown is not the only one that produces those bytes).
- **replay-window contamination**: the captured pairs may straddle a
  server-side rotation (key/seed/version bump mid-capture) — a recompute
  that passes on window-A pairs and fails on window-B pairs is the
  signature of a rotated secret, not a wrong algorithm; segment the
  capture before judging.
- **sampled-input bias**: the maker's pairs may over-represent one input
  class (fixed-length ids, ASCII-only payloads) — recompute across the
  boundary cases the sample misses (empty, unicode, max-length, boundary
  numeric) before CONFIRMING coverage.
- **emulator-vs-browser environment gap**: a result derived under the
  camoufox/emulated profile may not transfer to the real browser
  environment (navigator/storage/canvas deltas feeding the signed input)
  — name the environment each derivation ran in; an untested transfer is
  an UNVERIFIED-WITH-GAP, not a pass.

## Reproduction claims — EXECUTE the controlled comparison

For a claim whose predicate asserts reproduction/offline-equivalence
("works offline", "reproduces the device output", declared via the
question's `reproduction: true` bit or the claim's `replay_evidence:`
field), reading the worker's `evidence/replay-*.json` is NOT verification:
you and the maker can share the same blind spot, and a fabricated
artifact reads exactly like a real one. You EXECUTE the comparison
yourself — run the reproduction on the CAPTURED inputs and byte-compare
against the reference outputs:

```
python scripts/replay_equivalence.py --execute <repro_client.py> --artifact evidence/replay-<claim>.json
```

Re-run the comparison live where the lane provides a channel (Android:
unidbg/`traceCode` over the captured JNI sequence; Windows: the real-VM
rewrite harness over captured VM outputs; Linux: qiling/unicorn over
captured syscalls; web: node/JS-sandbox over captured browser traces).
The tool re-executes every captured pair and reports per-pair
byte-equality with the first-divergent byte offset (the environment gap's
location), and it REFUSES to execute an invalid artifact — schema,
coverage hole, invented input ids, or zero matched pairs mean the claim's
evidence is refused, not waved through. Zero matched pairs is honest RED
evidence (the reproduction diverges from the reference); it is a REFUTED
or UNVERIFIED-WITH-GAP verdict, never a pass. A silent-green oracle (one
that stays green under a one-byte perturbation) is a broken oracle — the
tool enforces mutation-must-red; if you re-execute with your own
comparator, enforce the same discipline.
