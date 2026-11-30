#!/bin/bash
# One scripted GUI session: open a model, render (F6), export STL (F7 + file dialog), edit the
# code, preview (F5), screenshot after each step. Run twice to check the screenshots repeat.
set -u
OUT=$1; mkdir -p $OUT; cd /work
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp >/dev/null 2>&1 & sleep 2; export DISPLAY=:99
export HOME=$(mktemp -d)
openscad a.scad >$OUT/gui.log 2>&1 & sleep 10
W=$(xdotool search --name "a.scad" | head -1); xdotool windowsize $W 1280 800; xdotool windowmove $W 0 0; sleep 1
focus(){ xdotool windowactivate --sync $W 2>/dev/null; xdotool windowfocus --sync $W; }
key(){ focus; xdotool key "$@"; }
shot(){ import -window root $OUT/$1.png; }
shot 0-open
key F6; sleep 6; shot 1-render
key F7; sleep 3; shot 2-dialog
xdotool key ctrl+a; xdotool type --delay 10 "$OUT/gui.stl"; xdotool key Return; sleep 4; shot 3-exported
key ctrl+End; xdotool type --delay 10 "translate([0,-20,0]) cylinder(h=8, r=3);"; key F5; sleep 5; shot 4-preview
key ctrl+s; sleep 2
key ctrl+q; sleep 4   # quit normally so a coverage build writes its counters
ls -la $OUT/gui.stl /work/a.scad; tail -1 /work/a.scad
