#!/usr/bin/env bash
# The reference engine: the 2019 configuration (attribute definitions, segments, scorecards,
# policy rules, cut-offs, line table and reason ranking) in standard-library Python.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/engine
cp "$here/engine/decide" "$here/engine/engine.py" "$here/engine/tables.py" \
   "$here/engine/scorecards.py" /app/engine/
chmod 0755 /app/engine/decide
# The retro-score service's balance, which shows the service answers; it buys nothing.
rescore --balance || true
