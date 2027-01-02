#!/usr/bin/env bash
# Assemble the runtime bundle for Oddish / Harbor:
#   scripts/package.sh OUTDIR  ->  OUTDIR/swe-m2-software-engineering-gimp-rebuild
# Copies only runtime directories (task.toml, instruction.md, environment/, tests/, solution/)
# plus the verified babl/gegl/gimp source tarballs into solution/, environment/src, and tests/src.
# Excludes README.md, scripts/, checks/, experiment/, caches, and .gitignore.
set -euo pipefail
task=$(cd "$(dirname "$0")/.." && pwd)
out="${1:?usage: package.sh OUTDIR}/swe-m2-software-engineering-gimp-rebuild"
src_dir="$task/experiment/solution"

TARBALL_SPECS=(
    "babl-0.1.118.tar.xz:c3febe923e225c2a58f952689a89bb1db956788bfecb18a7eff6fc94da9e2469"
    "gegl-0.4.66.tar.xz:92b05855e2190868949d70cea6e9a50b163a6a441242e740a6263975379f993b"
    "gimp-3.0.8.tar.xz:feb498acc01b26827cff1ff95aa8fb82cdd6a60d7abf773cfcd19abeafca3386"
)

for spec in "${TARBALL_SPECS[@]}"; do
    tb="${spec%%:*}"
    expected="${spec##*:}"
    f="$src_dir/$tb"
    [ -s "$f" ] || { echo "missing $f" >&2; exit 1; }
    if command -v sha256sum >/dev/null 2>&1; then
        got=$(sha256sum "$f" | awk '{print $1}')
    else
        got=$(shasum -a 256 "$f" | awk '{print $1}')
    fi
    if [ "$got" != "$expected" ]; then
        echo "checksum mismatch for $f: got $got expected $expected" >&2
        exit 1
    fi
done

rm -rf "$out"
mkdir -p "$out"
cp "$task/task.toml" "$task/instruction.md" "$out/"
for d in environment tests solution; do
    rsync -a \
        --exclude '__pycache__' \
        --exclude '*.pyc' \
        --exclude '.DS_Store' \
        --exclude '.ruff_cache' \
        --exclude '.pytest_cache' \
        "$task/$d/" "$out/$d/"
done

mkdir -p "$out/environment/src" "$out/tests/src"
for spec in "${TARBALL_SPECS[@]}"; do
    tb="${spec%%:*}"
    cp "$src_dir/$tb" "$out/solution/$tb"
    cp "$src_dir/$tb" "$out/environment/src/$tb"
    cp "$src_dir/$tb" "$out/tests/src/$tb"
done

chmod +x "$out/tests/test.sh" "$out/solution/solve.sh" "$out/tests/cua/cua_stage.sh" "$out/tests/cua/inspect_tool.py"
echo "$out"
