#!/bin/bash
# Assemble the clean runtime upload bundle for Oddish / Harbor:
#   scripts/package.sh OUTDIR  ->  OUTDIR/swe-m2-software-engineering-qgis-rebuild
# Includes only runtime artifacts (task.toml, instruction.md, environment/, tests/, solution/)
# plus the verified QGIS 3.40.6 source tarball for the offline oracle control.
# Excludes README.md, scripts/, checks/, experiment/, review/, and local caches.
set -euo pipefail
if [[ $# -ne 1 ]]; then
    echo "usage: $0 OUTDIR" >&2
    exit 2
fi
task=$(cd "$(dirname "$0")/.." && pwd)
out="$1/swe-m2-software-engineering-qgis-rebuild"
src_tar="$task/experiment/solution/qgis-3.40.6.tar.bz2"
expected_sha="dd68d39a2a29326031195bed2125e8b0fa7112fe9ee74d5f9850d06b02cef6a8"

if [[ ! -s "$src_tar" ]]; then
    mkdir -p "$(dirname "$src_tar")"
    echo "Downloading qgis-3.40.6.tar.bz2 into $src_tar..." >&2
    curl -sSfL --retry 5 --retry-all-errors --retry-delay 5 \
        -o "$src_tar" "https://qgis.org/downloads/qgis-3.40.6.tar.bz2"
fi
echo "${expected_sha}  ${src_tar}" | shasum -a 256 -c - >&2

rm -rf "$out"
mkdir -p "$out"
cp "$task/task.toml" "$task/instruction.md" "$out/"
for d in environment tests solution; do
    rsync -a \
        --exclude '__pycache__' \
        --exclude '*.pyc' \
        --exclude '.pytest_cache' \
        --exclude '.ruff_cache' \
        --exclude '.DS_Store' \
        "$task/$d/" "$out/$d/"
done
cp "$src_tar" "$out/solution/qgis-3.40.6.tar.bz2"
echo "$out"
