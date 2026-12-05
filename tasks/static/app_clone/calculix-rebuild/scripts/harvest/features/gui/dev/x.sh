#!/usr/bin/env bash
# dev helper: x.sh shot NAME | x.sh cmd "text" | x.sh xdo args...
export DISPLAY=:30
case $1 in
 shot) import -window root /g/dev/$2.png;;
 cmd) xdotool mousemove 450 300; xdotool type --delay 20 "$2"; xdotool key Return; sleep ${3:-1.5};;
 xdo) shift; xdotool "$@";;
 log) tail -${2:-30} /tmp/w/term.log;;
esac
