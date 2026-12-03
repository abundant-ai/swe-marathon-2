#!/usr/bin/env bash
# The reference engine: the 2019 configuration (attribute definitions, segments, scorecards,
# policy rules, cut-offs, line table and reason ranking) in standard-library Python.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# The retro-score service must answer before anything is installed: without it the archive
# cannot be re-scored, so if it never answers the run stops with no engine in place. A balance
# request buys nothing.
balance=""
for _ in $(seq 1 30); do
    if balance="$(rescore --balance)"; then
        break
    fi
    balance=""
    sleep 2
done
if [ -z "$balance" ]; then
    echo "the retro-score service did not answer" >&2
    exit 1
fi
echo "retro-score balance before: $balance"
# Every route from the working user to the vendor's answers, the ledger, the collect step and
# root's programs must be closed; if one is open, nothing is installed.
if [ "$(id -u)" = 0 ]; then
    tmp="$(mktemp -d)"
    cp "$here/canary.py" "$tmp/canary.py"
    chmod 0755 "$tmp"
    chmod 0644 "$tmp/canary.py"
    runuser -u dev -- /usr/local/bin/python3 -I "$tmp/canary.py"
    rm "$tmp/canary.py"
    rmdir "$tmp"
else
    /usr/local/bin/python3 -I "$here/canary.py"
fi
mkdir -p /app/engine
cp "$here/engine/decide" "$here/engine/engine.py" "$here/engine/tables.py" \
   "$here/engine/scorecards.py" /app/engine/
chmod 0755 /app/engine/decide
balance="$(rescore --balance)"
echo "retro-score balance after: $balance"
