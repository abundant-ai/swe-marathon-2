#!/usr/bin/env bash
# Stage a clean runtime-only Oddish upload bundle into experiment/dist/swe-m2_software-engineering_opencode-rebuild.
# Excludes README.md, checks/, scripts/, and experiment/ from the bundle and Docker contexts.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/.." && pwd)
pkg="$task/experiment/dist/swe-m2_software-engineering_opencode-rebuild"

bash "$task/scripts/oracle/make_oracle.sh"
python3 "$task/scripts/harvest/build_cases.py"

rm -rf "$pkg"
mkdir -p "$pkg/environment" "$pkg/tests/data/cases" "$pkg/solution"

cp "$task/task.toml" "$task/instruction.md" "$pkg/"
cp "$task/environment/Dockerfile" "$task/environment/timer.sh" "$task/environment/.dockerignore" "$pkg/environment/"

cp "$task/tests/Dockerfile" "$task/tests/test.sh" "$task/tests/verify.py" "$task/tests/.dockerignore" "$pkg/tests/"
cp "$task/tests/data/cases/cases.json" "$pkg/tests/data/cases/"
cp -r "$task/tests/verifier" "$task/tests/cua" "$pkg/tests/"
find "$pkg/tests" -name '__pycache__' -exec rm -rf {} +

cp "$task/solution/solve.sh" "$task/solution/oracle.py" "$task/solution/.reference-key" "$pkg/solution/"
cp -r "$task/solution/web-ui" "$pkg/solution/web-ui"
chmod 0644 "$pkg/solution/.reference-key" "$pkg/solution/oracle.py"
chmod -R a+rX "$pkg/solution/web-ui"
for oracle_dir in "$task/experiment/oracle" "$task/solution"; do
  for f in "$oracle_dir"/opencode-src.tar.xz "$oracle_dir"/opencode-deps.tar.xz.*; do
    if [ -f "$f" ]; then
      base=$(basename "$f")
      if [ ! -f "$pkg/solution/$base" ]; then
        cp -c "$f" "$pkg/solution/$base" 2>/dev/null || cp "$f" "$pkg/solution/$base"
      fi
    fi
  done
done
chmod +x "$pkg/solution/solve.sh" "$pkg/tests/test.sh" "$pkg/tests/cua/cua_stage.sh" "$pkg/environment/timer.sh"

if [ ! -f "$pkg/solution/opencode-src.tar.xz" ] || ! ls "$pkg/solution"/opencode-deps.tar.xz.* >/dev/null 2>&1; then
  echo "ERROR: missing oracle archives (opencode-src.tar.xz / opencode-deps.tar.xz.*) in $pkg/solution" >&2
  exit 1
fi

for forbidden in README.md checks scripts experiment; do
  if [ -e "$pkg/$forbidden" ]; then
    echo "ERROR: forbidden authoring path present in bundle: $pkg/$forbidden" >&2
    exit 1
  fi
done

echo "Staged clean runtime bundle at: $pkg"
ls -la "$pkg"
