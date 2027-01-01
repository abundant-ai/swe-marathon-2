#!/usr/bin/env bash
# Stage a clean runtime-only Oddish upload bundle into experiment/pkg/godot-rebuild.
# Excludes README.md, checks/, scripts/, and experiment/ from the bundle and image contexts.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/.." && pwd)
regen=0
if [ "${1:-}" = "--regen" ]; then
  regen=1
  shift
fi
tarball="${1:-$task/experiment/src/godot-4.8-stable.tar.gz}"
pkg="$task/experiment/pkg/swe-m2_software-engineering_godot-rebuild"

[ -f "$tarball" ] || { echo "Missing Godot source tarball: $tarball" >&2; exit 1; }

# Ensure oracle reference key and digest exist
bash "$task/scripts/oracle/make_oracle.sh"

rm -rf "$pkg"
mkdir -p "$pkg/environment/src" "$pkg/tests/src" "$pkg/tests/data/cases" "$pkg/solution"

# Stage committed case manifest by default; pass --regen to rebuild from scripts/harvest/gen_cases.py
mkdir -p "$task/tests/data/cases"
if [ "$regen" -eq 1 ] || [ ! -s "$task/tests/data/cases/cases.json" ]; then
  tmp_gd=$(mktemp -d)
  trap 'rm -rf "$tmp_gd"' EXIT
  tar xzf "$tarball" -C "$tmp_gd" godot-4.8-stable/modules/gdscript/tests/scripts
  godot_root="$tmp_gd/godot-4.8-stable"
  python3 "$task/scripts/harvest/gen_cases.py" --godot-src "$godot_root" --out "$pkg/tests/data/cases"
  cp "$pkg/tests/data/cases/cases.json" "$task/tests/data/cases/cases.json"
else
  cp "$task/tests/data/cases/cases.json" "$pkg/tests/data/cases/cases.json"
fi

cp_file() { cp -c "$1" "$2" 2>/dev/null || cp "$1" "$2"; }

# Copy runtime task files only; strip author-only [metadata.task_rating] from packaged task.toml
cp "$task/instruction.md" "$pkg/"
python3 - "$task/task.toml" "$pkg/task.toml" <<'PY'
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
out, skipping = [], False
for line in src.read_text().splitlines(keepends=True):
    stripped = line.strip()
    if stripped.startswith("["):
        skipping = stripped.startswith("[metadata.task_rating")
    if not skipping:
        out.append(line)
dst.write_text("".join(out).rstrip() + "\n")
PY
cp "$task/environment/Dockerfile" "$task/environment/timer.sh" "$pkg/environment/"
cp_file "$tarball" "$pkg/environment/src/godot-4.8-stable.tar.gz"
printf "**/.git\n**/__pycache__\n" > "$pkg/environment/.dockerignore"

cp "$task/tests/Dockerfile" "$task/tests/test.sh" "$task/tests/verify.py" "$pkg/tests/"
cp -r "$task/tests/verifier" "$task/tests/cua" "$pkg/tests/"
find "$pkg/tests" -name '__pycache__' -exec rm -rf {} +
cp_file "$tarball" "$pkg/tests/src/godot-4.8-stable.tar.gz"
printf "**/.git\n**/__pycache__\n" > "$pkg/tests/.dockerignore"

cp "$task/solution/solve.sh" "$task/solution/oracle.py" "$task/solution/solve_partial.sh" \
   "$task/solution/cleanroom_godot.c" "$task/solution/.reference-key" "$pkg/solution/"
cp_file "$tarball" "$pkg/solution/godot-4.8-stable.tar.gz"
chmod 0644 "$pkg/solution/.reference-key" "$pkg/solution/oracle.py" "$pkg/solution/cleanroom_godot.c" "$pkg/solution/godot-4.8-stable.tar.gz"
chmod +x "$pkg/solution/solve.sh" "$pkg/solution/solve_partial.sh" "$pkg/tests/test.sh" "$pkg/tests/cua/cua_stage.sh"

# Verify zero authoring leakage in packaged bundle
for forbidden in README.md checks scripts experiment; do
  if [ -e "$pkg/$forbidden" ]; then
    echo "ERROR: forbidden authoring path present in bundle: $pkg/$forbidden" >&2
    exit 1
  fi
done

echo "Staged runtime bundle at: $pkg"
ls -la "$pkg"
