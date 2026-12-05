#!/usr/bin/env bash
# menu.sh NAME x1 y1 [x2 y2 ...]  : press at (20,20), hover each point, screenshot, release away
export DISPLAY=:30
name=$1; shift
xdotool mousemove 20 20 mousedown 1; sleep 0.4
while [ $# -ge 2 ]; do xdotool mousemove $1 $2; sleep 0.6; shift 2; done
import -window root /g/dev/$name.png; convert /g/dev/$name.png -crop 900x700+0+0 /g/dev/$name.png
if [ "$1" = "release" ]; then xdotool mouseup 1; else xdotool mousemove 600 650; sleep 0.3; xdotool mouseup 1; fi; sleep 0.5
