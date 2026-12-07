#!/usr/bin/env bash
# Install the reference solution into /app: rules and parameters, paper, experiments, and progress log.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="${APP_DIR:-/app}"
for part in rule_discovery report experiments dev; do
  mkdir -p "$app/$part"
  cp -R "$here/app/$part/." "$app/$part/"
done
find "$app/rule_discovery" "$app/experiments" -name '__pycache__' -prune -exec rm -rf {} +
cd "$app" && OPENBLAS_NUM_THREADS=1 python -m pytest -q -p no:cacheprovider rule_discovery/tests
