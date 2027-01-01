#!/usr/bin/env bash
set -euo pipefail
BUDGET=$((12 * 3600))
START_FILE="/tmp/.task_start_epoch"
START=""
if [ -r /proc/1 ]; then
  START=$(stat -c %Y /proc/1 2>/dev/null || true)
fi
if [ -z "$START" ]; then
  [ -f "$START_FILE" ] || date +%s > "$START_FILE"
  START=$(cat "$START_FILE")
fi
NOW=$(date +%s)
ELAPSED=$((NOW - START))
[ "$ELAPSED" -lt 0 ] && ELAPSED=0
REMAIN=$((BUDGET - ELAPSED))
[ "$REMAIN" -lt 0 ] && REMAIN=0
printf "Elapsed: %02d:%02d:%02d | Remaining: %02d:%02d:%02d (of 12:00:00)\n" \
  $((ELAPSED/3600)) $(((ELAPSED%3600)/60)) $((ELAPSED%60)) \
  $((REMAIN/3600)) $(((REMAIN%3600)/60)) $((REMAIN%60))
