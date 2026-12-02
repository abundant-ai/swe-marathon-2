#!/bin/bash
# Prints how much of the 3-hour session is left, counted from when this machine started.
# That is at or before the moment work began, so the figure is never too generous.

TIMEOUT_SEC=10800

# Machine age = host uptime minus pid 1's start time (both counted from host boot, so the
# difference is right inside a container).
ELAPSED=$(awk -v hz="$(getconf CLK_TCK 2>/dev/null || echo 100)" '
    NR == FNR { up = $1; next }
    { sub(/^.*\) /, ""); split($0, f, " "); printf "%d", up - f[20] / hz }
' /proc/uptime /proc/1/stat 2>/dev/null)
if ! [[ "$ELAPSED" =~ ^[0-9]+$ ]]; then
    # No trustworthy start time: say so instead of starting a clock that would overstate.
    echo "Time remaining is unavailable on this machine."
    exit 1
fi
REMAINING=$((TIMEOUT_SEC - ELAPSED))

if [ "$REMAINING" -le 0 ]; then
    echo "Time is up."
else
    echo "Remaining time (hours:minutes):"
    printf "%d:%02d\n" $((REMAINING / 3600)) $(((REMAINING % 3600) / 60))
fi
