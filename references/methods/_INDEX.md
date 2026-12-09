# Method playbooks — the family → playbook index

> One chain = one method family. The chain decision names the family
> (`scripts/method_families.yaml`, the closed vocabulary); the worker's
> plan names the playbook below that the family selects. A different
> approach discovered mid-chain is a NEW chain (a new decision), never a
> fork inside the current one.

## Playbooks

| Playbook | Families it serves | Use when |
|---|---|---|
| `ghidra-light.md` | `static-decompile`, `structural-anchoring`, `hypothesis-falsification` | Light static recon on Go/Rust/OLLVM/C/C++/.NET local samples: function inventory, imports, xrefs to suspicious APIs; no full decompilation campaign. |
| `floss-filter.md` | `static-decompile`, `obfuscation-peeling`, `crypto-core-identification` | De-noise raw flare-floss output (up to 100k lines on Go binaries) into per-category string evidence with an inventory layer and top-K category lists. |
| `go-symbols.md` | `static-decompile`, `structural-anchoring` | Go symbol recovery via unstrip: info/ghidra/xref faces, struct types, itab dispatch, and the Ghidra annotation plan. |
| `pefile-signature.md` | `structural-anchoring`, `anti-analysis-discrimination` | PE identity and provenance: Authenticode chain (subject/issuer/serial/validity) plus packer-family identification (DIE + YARA packer signatures). |
| `web-re-worker.md` | `obfuscation-peeling`, `protocol-flow-reconstruction`, `crypto-core-identification`, `replay-harness-verification` | Web/browser JS: unpack → deobfuscate → index → signed-parameter tracing → verify-by-replay; debugging instrumentation is first-class. |

## Family coverage

Every registered family resolves to a playbook above or to the worker's
native method when no playbook covers it:

- `structural-anchoring` → `pefile-signature` (PE identity) or `ghidra-light` / `go-symbols` (binary identity and layout).
- `static-decompile` → `ghidra-light`, `floss-filter`, or `go-symbols` by material type.
- `dynamic-trace` → worker-native (emulator/debugger channels); no playbook file yet.
- `obfuscation-peeling` → `floss-filter` (binary strings) or `web-re-worker` (JS unpack/deobfuscate).
- `crypto-core-identification` → `floss-filter` (binary constants) or `web-re-worker` (JS crypto cores).
- `kdf-chain-reconstruction` → `ghidra-light` (static chain) or `floss-filter` (constant mining); no dedicated playbook yet.
- `protocol-flow-reconstruction` → `web-re-worker`; worker-native for binary protocols.
- `anti-analysis-discrimination` → `pefile-signature` (packer/anti-analysis markers); decoys are always recorded, never obeyed.
- `replay-harness-verification` → `web-re-worker` (JS) or worker-native (native artifacts).
- `pair-match-verification` → `floss-filter` / `ghidra-light` (candidate pair against a verifier); no dedicated playbook yet.
- `red-team-verification` → the `kunglao-redteam` role agent's gate, not a worker playbook.
- `hypothesis-falsification` → `ghidra-light` (static refutation) or worker-native (a designed discriminating experiment).

## Rules

- Pick exactly ONE playbook per chain; its family is the chain's family.
- Playbooks are method guidance, not dispatch targets: they are never
  dispatched as agents (the single analysis executor is `kunglao-worker`).
- The playbook file's own frontmatter keeps its original contract
  (lane material, tool lists); the worker follows it inside its own
  tool/tier envelope.
