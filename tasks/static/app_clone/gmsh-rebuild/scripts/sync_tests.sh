#!/bin/bash
# Copy what the verifier needs from scripts/harvest into tests/verifier/harvest (the verifier image
# builds the case bundle from it): the case generator, the GUI session driver, the API scripts and
# the hand-written feature cases (case folders only; generators, briefs and coverage notes stay).
#   scripts/sync_tests.sh
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/.." && pwd)
src=$here/harvest; dst=$task/tests/verifier/harvest
rm -rf "$dst"; mkdir -p "$dst/api" "$dst/features"
cp "$src/gen_cases.py" "$src/gui_session.py" "$dst/"
# every GUI feature case carries its own copy of the session driver: keep them all current
for f in "$src"/features/*/*/gui_session.py; do cmp -s "$src/gui_session.py" "$f" || cp "$src/gui_session.py" "$f"; done
cp "$src"/api/*.py "$dst/api/"
for g in "$src"/features/*/; do
  g=$(basename "$g")
  for c in "$src/features/$g"/*/; do
    [ -f "$c/cmd" ] || continue
    mkdir -p "$dst/features/$g"; cp -a "${c%/}" "$dst/features/$g/"
  done
done
find "$dst" -name '__pycache__' -prune -exec rm -rf {} + ; find "$dst" -name '.DS_Store' -delete
echo "$(find "$dst/features" -mindepth 2 -maxdepth 2 -type d | wc -l) feature cases; $(du -sh "$dst" | cut -f1) in $dst"
