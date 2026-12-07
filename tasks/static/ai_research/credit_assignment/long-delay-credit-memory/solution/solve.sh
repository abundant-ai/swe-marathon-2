#!/usr/bin/env bash
# Install the reference solution into /app: agent, paper, results, experiments, progress log.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
app="${APP_DIR:-/app}"
for part in delay_agent report experiments dev; do
  mkdir -p "$app/$part"
  cp -R "$here/app/$part/." "$app/$part/"
done
find "$app/delay_agent" "$app/experiments" -name '__pycache__' -prune -exec rm -rf {} +
cd "$app" && PYTHONPATH="$app" python -m pytest -q -p no:cacheprovider delay_agent
