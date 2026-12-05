#!/usr/bin/env bash
# Can cgx be driven under Xvfb the way a CUA (Computer1: xdotool + screenshots) would drive it?
# Starts cgx on a result file inside an xterm (cgx echoes its command line to the parent
# terminal), types commands into the graphics window, opens the main menu with the mouse, and
# saves screenshots plus cgx's own hardcopies.
#
#   gui_probe.sh <out_dir>      (run inside the gold image)
set -uo pipefail
OUT=${1:?out}; mkdir -p "$OUT"; export DISPLAY=:1
Xvfb :1 -screen 0 1600x900x24 >/dev/null 2>&1 & sleep 2
W=$(mktemp -d); cp /src/CalculiX/cgx_2.24/examples/result.frd "$W"/; cd "$W"
shot() { import -window root "$OUT/$1.png"; }

xterm -geometry 100x20+0+560 -T konsole -e bash -c "cgx result.frd 2>&1 | tee $OUT/cgx.log" &
for i in $(seq 1 30); do wid=$(xdotool search --name "^cgx|result.frd|CalculiX" 2>/dev/null | head -1); [ -n "$wid" ] && break; sleep 1; done
echo "cgx window: ${wid:-none}"; xdotool search --name . getwindowname %@ 2>/dev/null | sort -u > "$OUT/windows.txt"
[ -z "${wid:-}" ] && { shot 00-nowindow; exit 1; }
xdotool windowmove "$wid" 0 0 windowsize "$wid" 900 540; sleep 1; shot 01-open

send() { # type a command with the pointer inside the graphics window (cgx needs that)
  xdotool mousemove --window "$wid" 450 270; xdotool type --delay 30 "$1"; xdotool key Return; sleep "${2:-1.5}"; }
send "ds 1 e 1" 3; shot 02-ds1e1
send "rot y" ; send "rot r 30"; shot 03-rot
send "view edge"; shot 04-edges
send "hcpy png probe" 3
send "prnt se" 1
# main menu: left button in the menu area (the whole window outside the drawing area)
xdotool mousemove --window "$wid" 20 20 mousedown 1; sleep 1; shot 05-menu; xdotool mouseup 1; sleep 1
send "quit" 2
cp -f probe.png "$OUT"/ 2>/dev/null; ls -la "$W" > "$OUT/files.txt"
echo "screens: $(ls "$OUT"/*.png | wc -l)"; tail -30 "$OUT/cgx.log"
