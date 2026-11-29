#!/usr/bin/env bash
# Screenshot each cgx main-menu submenu (GLUT menus: hold the left button in the menu area, hover
# an entry to open its submenu) to learn entry positions for scripted GUI sessions.
#   menu_probe.sh <out_dir>
set -uo pipefail
OUT=${1:?out}; mkdir -p "$OUT"; export DISPLAY=:3
Xvfb :3 -screen 0 1600x900x24 >/dev/null 2>&1 & sleep 2
W=$(mktemp -d); cp /src/CalculiX/cgx_2.24/examples/result.frd "$W"/; cd "$W"
xterm -geometry 100x20+0+560 -e cgx result.frd &
for i in $(seq 1 30); do wid=$(xdotool search --name "result.frd|cgx|CalculiX" 2>/dev/null | head -1); [ -n "$wid" ] && break; sleep 1; done
xdotool windowmove "$wid" 0 0 windowsize "$wid" 900 540; sleep 2
# main menu entries (from gui_probe's 05-menu.png): y = 29 + 13*k on screen when opened at (20,20)
names=(Datasets Viewing Animate Frame Zoom Center Enquire Cut Graph Orientation Hardcopy Help ToggleCL QUIT)
for k in 0 1 2 7 8 9 10; do
  xdotool mousemove 20 20 mousedown 1; sleep 0.5
  xdotool mousemove 60 $((29 + 13*k)); sleep 0.8
  import -window root "$OUT/sub-$k-${names[$k]}.png"
  xdotool mousemove 600 400; sleep 0.3; xdotool mouseup 1; sleep 0.5
done
pkill -f "cgx result.frd"; pkill Xvfb
