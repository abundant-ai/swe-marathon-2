#!/usr/bin/env bash
set -euo pipefail
STAMP="/tmp/.agent-start-epoch"
LIMIT_SEC="${SOLIDCRAFT_BUDGET_SEC:-43200}"
if [ ! -f "$STAMP" ]; then
  date +%s > "$STAMP"
fi
START=$(cat "$STAMP")
NOW=$(date +%s)
ELAPSED=$(( NOW - START ))
REM=$(( LIMIT_SEC - ELAPSED ))
if [ "$REM" -lt 0 ]; then REM=0; fi
printf "elapsed=%02dh%02dm%02ds remaining=%02dh%02dm%02ds\n" \
  $((ELAPSED / 3600)) $(((ELAPSED % 3600) / 60)) $((ELAPSED % 60)) \
  $((REM / 3600)) $(((REM % 3600) / 60)) $((REM % 60))
