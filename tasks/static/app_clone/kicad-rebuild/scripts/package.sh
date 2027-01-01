#!/bin/bash
# Assembles the runtime bundle to upload (Oddish, harbor run): task.toml, instruction.md,
# environment/, tests/ and solution/, plus the reference solution's KiCad 10.0.8 source tarball
# (experiment/solution/kicad-10.0.8-src.tar.xz). The README, scripts/ and experiment/ stay out.
#   scripts/package.sh OUTDIR      -> OUTDIR/swe-m2_software-engineering_kicad-rebuild
set -euo pipefail
task=$(cd "$(dirname "$0")/.." && pwd)
out=$1/swe-m2_software-engineering_kicad-rebuild
src=$task/experiment/solution/kicad-10.0.8-src.tar.xz
[ -s "$src" ] || { echo "missing $src" >&2; exit 1; }
rm -rf "$out"; mkdir -p "$out"
cp "$task/task.toml" "$task/instruction.md" "$out/"
for d in environment tests solution; do
    rsync -a --exclude __pycache__ --exclude .DS_Store "$task/$d/" "$out/$d/"
done
cp "$src" "$out/solution/"
echo "$out"
