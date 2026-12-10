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
# The Gmsh source archive the two Dockerfiles need: a local copy (GMSH_ARCHIVE, by default
# experiment/cache/) goes into both build contexts, so the image builds while gitlab.onelab.info
# is down. Without a local copy the Dockerfiles download it.
arc=${GMSH_ARCHIVE:-$task/experiment/cache/gmsh-gmsh_4_15_2.tar.gz}
sum=19e2a736149aef51682a2a51c8625c584d45f1fa4736f3caec79d39a3a0cd95a
if [ -s "$arc" ]; then
  [ "$(shasum -a 256 "$arc" | cut -d' ' -f1)" = "$sum" ] || { echo "$arc: wrong sha256" >&2; exit 1; }
  grep -q "$sum  gmsh-gmsh_4_15_2.tar.gz" "$task/tests/Dockerfile" || { echo "Dockerfile pins another sha256" >&2; exit 1; }
  cp "$arc" "$out/environment/src/"; cp "$arc" "$out/tests/src/"
else
  echo "no local Gmsh archive ($arc): the image build will download it" >&2
fi
find "$out" \( -name '__pycache__' -o -name '.DS_Store' -o -name '._*' \) -prune -exec rm -rf {} +
echo "$out ($(du -sh "$out" | cut -f1))"
