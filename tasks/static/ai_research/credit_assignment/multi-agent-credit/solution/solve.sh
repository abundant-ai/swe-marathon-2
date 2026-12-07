#!/usr/bin/env bash
# Oracle: install the reference model-based learner, its report, experiments, and progress log into /app.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for part in team_credit report experiments dev; do
    rm -rf "/app/$part"
    cp -r "$HERE/app/$part" "/app/$part"
done
find /app/team_credit -name __pycache__ -prune -exec rm -rf {} +
