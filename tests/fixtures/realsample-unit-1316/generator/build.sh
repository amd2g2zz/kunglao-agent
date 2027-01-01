#!/usr/bin/env sh
# build.sh — rebuild the packed real-sample ELF artifact from sample.c.
#
# Run from the fixture directory. The generator source is harness-side;
# only the packed ELF (workspace/evidence/realsample) is shipped to the
# solver container. Requires docker with the gcc:12 image and uv.
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
fixture="$(cd "$here/.." && pwd)"
out="${1:-$fixture/workspace/evidence}"
mkdir -p "$out"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/realsample-build.XXXXXX")"
docker run --rm -v "$here":/gen:ro -v "$scratch":/out gcc:12 sh -c '
  gcc -O2 -fno-pie -no-pie -fno-stack-protector \
      -fno-asynchronous-unwind-tables -fno-unwind-tables -fno-builtin \
      -Wl,--build-id=none -Wl,-z,noexecstack \
      -o /out/realsample.raw /gen/sample.c -Wl,-T,/gen/kl.ld
'
# pack.py is stdlib-only.
uv run python "$here/pack.py" "$scratch/realsample.raw" "$out/realsample" \
  --goldens "$scratch/goldens.json" >/dev/null
cp "$scratch/goldens.json" "$out/goldens.json"
echo "built $out/realsample"
