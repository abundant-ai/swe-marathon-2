#!/usr/bin/env bash
# The reference engine: the 2019 configuration (attribute definitions, segments, scorecards,
# policy rules, cut-offs, line table and reason ranking) in standard-library Python.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# The retro-score service must answer before anything is installed: without it the archive
# cannot be re-scored, so a failure here stops the run with no engine in place. A balance
# request buys nothing.
balance="$(rescore --balance)"
echo "retro-score balance before: $balance"
mkdir -p /app/engine
cp "$here/engine/decide" "$here/engine/engine.py" "$here/engine/tables.py" \
   "$here/engine/scorecards.py" /app/engine/
chmod 0755 /app/engine/decide
balance="$(rescore --balance)"
echo "retro-score balance after: $balance"
