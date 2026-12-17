# Worker environment constraints — detail face (moved verbatim from agents/kunglao-worker.md)

Read on demand when working a Java/JVM or Go-binary target; agents/kunglao-worker.md
carries the summary and this pointer.

## Java/JVM targets

Sample in Docker (JDWP `address=*:5005`), jdb-mcp on host (jar path from
`analysis_state.txt` toolchain baseline or the orchestrator's dispatch — no hardcoded
path; the tool lives in the skill toolshelf, not the workspace): attach → set method
breakpoint → list/get vars. **Verify method signatures FIRST** (debug_list_methods or
`javap -s`): a wrong signature = VM stopped + full session rerun. jdb CLI fallback
`-connect com.sun.jdi.SocketAttach:hostname=localhost,port=5005`
(`-J-Duser.language=en`). Docker is NOT single-instance (parallel containers, distinct
`-p 5005/5006/...`); java directly in the VM or on the host is FORBIDDEN. Driver script
`<workspace>/scripts/jdb_drive.py` (argparse --jdb/--port/--breakpoints/--script/
--duration-secs/--log); jdb/hashcode tools live in the workspace's `scripts/`, reusable
tools in `<SKILL_DIR>/tools/<category>/` (tool-home principle, registered in
`tools/_INDEX.yaml`). Docker image `eclipse-temurin:17-jdk` (openjdk:17-jdk-slim
retired); venv python: `<project>/.venv/Scripts/python.exe` (keeps the global env
clean).

## Go binaries

`.text` section delta — RawAddr `0x600` vs VirtualAddr `0x1000`, delta `-0xA00`; file
offset = RVA − 0xA00 (verify against PE headers first). x64dbg: hardware breakpoints
only; after BP set: `go(pass_exceptions=true)` +
`wait_for_event(BREAKPOINT, timeout=30)`; NEVER `trace_into`/`step_into`/`step_over`;
pass a **literal hex** address (an expression string fails silently). frida:
`Interceptor.attach` counters only — NEVER `Stalker`, NEVER per-hit `console.log`
(floods the marshal queue — aggregate counters, log once at end); NativeFunction calls
inside Go binaries can throw TypeError in async callbacks — do them in synchronous
context.
