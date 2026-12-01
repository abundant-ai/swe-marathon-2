#!/bin/bash
# Stage the runtime task (task.toml, instruction.md, environment/, tests/, solution/) in
# experiment/pkg/gmsh-rebuild for Oddish, after syncing the verifier's case inputs and checking the
# two gold stages. Authoring scripts, the README and experiments stay out.
#   scripts/package.sh            -> prints the staged folder
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/.." && pwd)
bash "$here/sync_tests.sh" >/dev/null
bash "$here/check_gold_stage.sh"
out=$task/experiment/pkg/gmsh-rebuild
rm -rf "$out"; mkdir -p "$out"
cp "$task/task.toml" "$task/instruction.md" "$out/"
cp -a "$task/environment" "$task/tests" "$task/solution" "$out/"
find "$out" \( -name '__pycache__' -o -name '.DS_Store' -o -name '._*' \) -prune -exec rm -rf {} +
echo "$out ($(du -sh "$out" | cut -f1))"
