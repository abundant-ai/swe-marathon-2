#!/usr/bin/env bash
# Oracle: install the current best solution (see best/ledger.json): learner, paper, experiments, log, Lean claims.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="${APP_DIR:-/app}"
for part in td_learner report experiments dev; do
  mkdir -p "$app/$part"
  cp -R "$here/app/$part/." "$app/$part/"
done
if [ -d "$app/formal" ] && [ -f "$here/app/formal/Claims.lean" ]; then
  cp "$here/app/formal/Claims.lean" "$app/formal/Claims.lean"
  if [ -d "$here/app/formal/Claims" ]; then
    mkdir -p "$app/formal/Claims"
    cp -R "$here/app/formal/Claims/." "$app/formal/Claims/"
  fi
fi
find "$app/td_learner" "$app/experiments" -name '__pycache__' -prune -exec rm -rf {} +
cd "$app" && python -m pytest -q td_learner
