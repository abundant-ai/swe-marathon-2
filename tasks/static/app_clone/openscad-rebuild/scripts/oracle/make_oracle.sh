#!/bin/bash
# Makes the reference solution's source and the verifier's source rules from OpenSCAD's
# openscad-2026.11-RC1 tag (the commit environment/Dockerfile builds):
#   solution/openscad-src.tar.xz   the source with the submodules, without git history, tests,
#                                   documentation, sample models or icon sources (not built)
#   solution/reference.key         a random key; tests/verifier/reference.sha256 its digest
#   tests/verifier/upstream.sha256 fingerprints of OpenSCAD's own C/C++ files (src/, src/ext left out)
# Usage: scripts/oracle/make_oracle.sh [--keep-key]   (needs git, docker, python3)
set -euo pipefail
task=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git clone -q --depth 1 --branch openscad-2026.11-RC1 --recurse-submodules --shallow-submodules \
  https://github.com/openscad/openscad.git "$work/openscad"
test "$(git -C "$work/openscad" rev-parse HEAD)" = 2127234b37d77786a7b5b49b4493b37606c96cd5
test "$(git -C "$work/openscad/submodules/manifold" rev-parse HEAD)" = ce50d78021d64507f89e8c9fc2c2e51018117857
test "$(git -C "$work/openscad/submodules/Clipper2" rev-parse HEAD)" = c7f820f6a03fa91f189b866d27bf40dfe47abaa6

python3 - "$work/openscad" "$task/tests/verifier" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from source import fingerprint
src = Path(sys.argv[1]) / "src"
fps = {fingerprint(p.read_bytes()) for p in src.rglob("*")
       if p.is_file() and "ext" not in p.relative_to(src).parts[:1] and p.suffix.lower() in
       {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".inl", ".l", ".y"}}
fps.discard(None)
Path(sys.argv[2], "upstream.sha256").write_text("".join(f + "\n" for f in sorted(fps)))
print(len(fps), "upstream fingerprints")
PY

cd "$work/openscad"
find . -name '.git*' -prune -exec rm -rf {} +
rm -rf tests doc/*.pdf fonts-osx resources/icons/macos-icon-sources \
  submodules/*/test submodules/*/tests submodules/manifold/{samples/models,docs,extras,bindings/wasm} \
  submodules/Clipper2/{CSharp,Delphi,DLL,CPP/Tests,CPP/Examples,CPP/Utils} \
  submodules/OpenCSG/example submodules/mimalloc/test
cd "$work"
# GNU tar, sorted, with fixed owners and times: the same tag gives the same bytes.
docker run --rm -v "$work":/w -w /w ubuntu:24.04 bash -c "apt-get -qq update >/dev/null && apt-get -qq install -y xz-utils >/dev/null && \
  tar --sort=name --owner=0 --group=0 --numeric-owner --mtime=2026-11-01 --format=ustar -cf - openscad \
   | xz -9e -T1 > openscad-src.tar.xz"
cp "$work/openscad-src.tar.xz" "$task/solution/openscad-src.tar.xz"
if [ "${1:-}" != --keep-key ] || [ ! -f "$task/solution/reference.key" ]; then
  python3 -c "import secrets; print(secrets.token_hex(32))" > "$task/solution/reference.key"
fi
python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" \
  "$task/solution/reference.key" > "$task/tests/verifier/reference.sha256"
ls -la "$task/solution" "$task/tests/verifier/upstream.sha256"
