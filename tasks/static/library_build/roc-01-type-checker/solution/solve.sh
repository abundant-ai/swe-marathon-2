#!/usr/bin/env bash
# The reference: a replay of the release build's recorded reports on the private programs
# (roc-check reads recorded-reports.json beside it). It is installed and checked like any
# delivered checker: the same copy, users, limits and copy scan, and no Roc build anywhere.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p /app/rebuild
install -m 0755 "$here/roc-check" /app/rebuild/roc-check
install -m 0644 "$here/recorded-reports.json" /app/rebuild/recorded-reports.json
