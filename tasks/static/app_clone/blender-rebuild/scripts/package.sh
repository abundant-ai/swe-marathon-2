#!/usr/bin/env bash
# Stage the clean runtime task bundle in experiment/pkg/blender-rebuild for Oddish / Harbor.
# Authoring scripts, README.md, checks/, and experiment/ stay out.
#   scripts/package.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/.." && pwd)

bash "$here/sync_tests.sh" >/dev/null
bash "$here/check_gold_stage.sh" >/dev/null

for req in \
  "$task/tests/verifier/upstream.sha256" \
  "$task/tests/verifier/reference.sha256" \
  "$task/solution/upstream-sources.tar.xz" \
  "$task/solution/rebuild/.reference-key"; do
  [ -s "$req" ] || { echo "missing required generated file: $req (run scripts/oracle/make_oracle.py)" >&2; exit 1; }
done

out="$task/experiment/pkg/swe-m2_software-engineering_blender-rebuild"
rm -rf "$task/experiment/pkg"
mkdir -p "$out"
cp "$task/task.toml" "$task/instruction.md" "$out/"
cp -a "$task/environment" "$task/tests" "$task/solution" "$out/"
find "$out" \( -name '__pycache__' -o -name '.DS_Store' -o -name '._*' \) -prune -exec rm -rf {} +
echo "$out ($(du -sh "$out" | cut -f1))"
