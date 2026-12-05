#!/bin/bash
# Assembles the runtime bundle to upload (Oddish, harbor run): task.toml, instruction.md,
# environment/, tests/ and solution/, plus the reference solution's KiCad binaries
# (experiment/solution/kicad-bin.tar.xz, from scripts/solution/make_runtime.sh). The README,
# scripts/ and experiment/ stay out.
#   scripts/package.sh OUTDIR      -> OUTDIR/swe-m2_software-engineering_kicad-rebuild
set -euo pipefail
task=$(cd "$(dirname "$0")/.." && pwd)
out=$1/swe-m2_software-engineering_kicad-rebuild
bin=$task/experiment/solution/kicad-bin.tar.xz
[ -s "$bin" ] || { echo "missing $bin (run scripts/solution/make_runtime.sh)" >&2; exit 1; }
rm -rf "$out"; mkdir -p "$out"
cp "$task/task.toml" "$task/instruction.md" "$out/"
for d in environment tests solution; do
    rsync -a --exclude __pycache__ --exclude .DS_Store "$task/$d/" "$out/$d/"
done
cp "$bin" "$out/solution/"
echo "$out"
