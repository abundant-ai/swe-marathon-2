#!/usr/bin/env bash
# Install the reference solution into /app: operator package, paper, experiments, and progress log.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="${APP_DIR:-/app}"
for part in trace_op report experiments dev; do
  mkdir -p "$app/$part"
  cp -R "$here/app/$part/." "$app/$part/"
done
find "$app/trace_op" "$app/experiments" -name '__pycache__' -prune -exec rm -rf {} +
cd "$app" && python -m pytest -q -p no:cacheprovider trace_op
