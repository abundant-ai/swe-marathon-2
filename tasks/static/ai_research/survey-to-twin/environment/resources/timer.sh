#!/bin/bash
# Prints how much of the 3 hours is left.

TIMEOUT_SEC=10800

ELAPSED=$(awk -v hz="$(getconf CLK_TCK 2>/dev/null || echo 100)" '
    NR == FNR { up = $1; next }
    { sub(/^.*\) /, ""); split($0, f, " "); printf "%d", up - f[20] / hz }
' /proc/uptime /proc/1/stat 2>/dev/null)
if ! [[ "$ELAPSED" =~ ^[0-9]+$ ]]; then
    START_FILE="$(dirname "$0")/.timer_start"
    if [ ! -f "$START_FILE" ]; then
        date +%s > "$START_FILE"
    fi
    ELAPSED=$(( $(date +%s) - $(cat "$START_FILE") ))
fi
REMAINING=$((TIMEOUT_SEC - ELAPSED))

if [ "$REMAINING" -le 0 ]; then
    echo "Time is up."
else
    echo "Remaining time (hours:minutes):"
    printf "%d:%02d\n" $((REMAINING / 3600)) $(((REMAINING % 3600) / 60))
fi
