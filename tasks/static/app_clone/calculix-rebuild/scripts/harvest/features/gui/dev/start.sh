#!/usr/bin/env bash
# dev helper: start Xvfb :30 + cgx in xterm with given args in /tmp/w (inputs copied from examples)
# start.sh "<files>" <cgx args...>
pkill -f "[X]vfb :30"; pkill cgx; pkill xterm; sleep 0.5
export DISPLAY=:30
rm -rf /tmp/w; mkdir -p /tmp/w; for f in $1; do cp -r /src/CalculiX/cgx_2.24/examples/$f /tmp/w/ 2>/dev/null || cp -r /g/$f /tmp/w/; done; shift
Xvfb :30 -screen 0 1600x900x24 >/dev/null 2>&1 & sleep 1.5
cd /tmp/w; HOME=/tmp/w xterm -geometry 100x20+0+680 -e bash -c "cgx $* > /tmp/w/term.log 2>&1" &
for i in $(seq 1 40); do wid=$(xdotool search --name "^(cgx|CalculiX|.*\.(frd|fbd))" 2>/dev/null | head -1); [ -n "$wid" ] && break; sleep 0.5; done
xdotool windowmove $wid 0 0; sleep 1.5; xdotool getwindowgeometry $wid
