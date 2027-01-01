#!/usr/bin/env bash
# Print elapsed and remaining wall-clock time for the 12-hour task window using PID 1 start epoch.
set -euo pipefail
LIMIT_SEC=43200
NOW=$(date +%s)
START=$(stat -c %Y /proc/1 2>/dev/null || echo "$NOW")
ELAPSED=$((NOW - START))
REMAINING=$((LIMIT_SEC - ELAPSED))
[ "$REMAINING" -lt 0 ] && REMAINING=0
printf "Elapsed: %02dh %02dm %02ds | Remaining: %02dh %02dm %02ds (limit 12h)\n" \
  $((ELAPSED/3600)) $(((ELAPSED%3600)/60)) $((ELAPSED%60)) \
  $((REMAINING/3600)) $(((REMAINING%3600)/60)) $((REMAINING%60))
