#!/usr/bin/env bash
# Oracle: install the reference submission (TB-LS/TDC learner, paper, experiments, log, Lean claim).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="${APP_DIR:-/app}"
for part in td_learner report experiments dev; do
  mkdir -p "$app/$part"
  cp -R "$here/app/$part/." "$app/$part/"
done
if [ -d "$app/formal" ]; then
  cp "$here/app/formal/Claims.lean" "$app/formal/Claims.lean"
fi
find "$app/td_learner" "$app/experiments" -name '__pycache__' -prune -exec rm -rf {} +
cd "$app" && python -m pytest -q td_learner/tests
