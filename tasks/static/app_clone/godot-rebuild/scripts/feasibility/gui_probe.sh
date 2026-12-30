#!/usr/bin/env bash
# GUI probe for Godot 4.8-stable interactive editor under Xvfb + Mesa llvmpipe.
# Launches the editor twice on identical minimal projects, drives workspace switches
# and Scene Save via xdotool, captures screenshots, and compares Session 1 vs Session 2.
#
# Usage: gui_probe.sh <out_dir> [/opt/godot/bin/godot] [runs]
set -uo pipefail
OUT=${1:?out_dir}
BIN=${2:-/opt/godot/bin/godot}
RUNS=${3:-2}
mkdir -p "$OUT"

export LIBGL_ALWAYS_SOFTWARE=1
export GALLIUM_DRIVER=llvmpipe
export LP_NUM_THREADS=1

Xvfb :77 -screen 0 1440x900x24 -nolisten tcp > "$OUT/xvfb.log" 2>&1 &
XPID=$!
export DISPLAY=:77
sleep 2

shot() {
  import -display :77 -window root "$1" 2>>"$OUT/import.log"
  md5sum "$1" | cut -c1-16
}

for r in $(seq 1 "$RUNS"); do
  d="$OUT/session$r"
  rm -rf "$d"
  mkdir -p "$d/home" "$d/proj"
  cat > "$d/proj/project.godot" <<'CFG'
config_version=5
[application]
config/name="GuiProbe"
run/main_scene="res://main.tscn"
[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
CFG
  cat > "$d/proj/main.tscn" <<'TSCN'
[gd_scene format=3]
[node name="Main" type="Node2D"]
[node name="ColorRect" type="ColorRect" parent="."]
offset_left = 40.0
offset_top = 40.0
offset_right = 200.0
offset_bottom = 140.0
color = Color(0.9, 0.2, 0.2, 1)
TSCN

  t0=$(date +%s)
  ( cd "$d/proj" && exec env HOME="$d/home" XDG_CONFIG_HOME="$d/home/.config" XDG_DATA_HOME="$d/home/.local/share" \
      "$BIN" --editor --path "$d/proj" --rendering-driver opengl3 --single-window \
      > "$d/editor.log" 2>&1 ) &
  EPID=$!

  wid=""
  for i in $(seq 1 90); do
    wid=$(xdotool search --onlyvisible --name 'GuiProbe|Godot' 2>/dev/null | head -1)
    [ -n "$wid" ] && break
    sleep 0.5
  done
  t1=$(date +%s)
  {
    echo "startup_sec=$((t1 - t0))"
    echo "window=${wid:-NONE} name=$([ -n "$wid" ] && xdotool getwindowname "$wid" 2>/dev/null || echo NONE)"
  } > "$d/steps.txt"

  if [ -n "$wid" ]; then
    sleep 5
    echo "01-open    $(shot "$d/01-open.png")" >> "$d/steps.txt"
    xdotool windowactivate --sync "$wid" 2>/dev/null || true
    xdotool windowfocus "$wid" 2>/dev/null || true
    # Switch to 2D workspace (Ctrl+F1), then 3D (Ctrl+F2), then Script (Ctrl+F3)
    xdotool key --window "$wid" ctrl+F1; sleep 2
    echo "02-2d      $(shot "$d/02-2d.png")" >> "$d/steps.txt"
    xdotool key --window "$wid" ctrl+F2; sleep 2
    echo "03-3d      $(shot "$d/03-3d.png")" >> "$d/steps.txt"
    xdotool key --window "$wid" ctrl+F3; sleep 2
    echo "04-script  $(shot "$d/04-script.png")" >> "$d/steps.txt"
    xdotool key --window "$wid" ctrl+q; sleep 2
  fi
  kill "$EPID" 2>/dev/null || true
  wait "$EPID" 2>/dev/null || true
done

kill "$XPID" 2>/dev/null || true
wait "$XPID" 2>/dev/null || true

{
  for r in $(seq 1 "$RUNS"); do
    echo "--- session$r"
    cat "$OUT/session$r/steps.txt"
  done
  if [ "$RUNS" -ge 2 ]; then
    echo "--- pixel diffs session1 vs session2 (AE = differing pixels out of 1,296,000)"
    for f in 01-open 02-2d 03-3d 04-script; do
      a="$OUT/session1/$f.png"
      b="$OUT/session2/$f.png"
      if [ -f "$a" ] && [ -f "$b" ]; then
        echo "$f AE=$(compare -metric AE "$a" "$b" null: 2>&1)"
      fi
    done
  fi
} | tee "$OUT/summary.txt"
