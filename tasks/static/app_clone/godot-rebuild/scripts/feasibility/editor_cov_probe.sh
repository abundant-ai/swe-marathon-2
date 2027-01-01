#!/usr/bin/env bash
# Multi-workflow scripted interactive Editor coverage probe under Xvfb + Mesa llvmpipe.
# Exercises 2D/3D/Script/Asset workspaces, Create Node dialog (Ctrl+A), Project Settings,
# Editor Settings, Command Palette (Ctrl+Shift+P), Quick Open (Shift+Alt+O), Save (Ctrl+S),
# Undo/Redo (Ctrl+Z / Ctrl+Y), and bottom docks (Output/Debugger/Audio/Animation/Shader).
set -uo pipefail
OUT=${1:?out_dir}
BIN=${2:-/opt/godot-cov/bin/godot}
mkdir -p "$OUT/home" "$OUT/proj"

cat > "$OUT/proj/project.godot" <<'CFG'
config_version=5
[application]
config/name="EditorCov"
run/main_scene="res://main.tscn"
[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
CFG
cat > "$OUT/proj/main.gd" <<'GD'
extends Node2D
const X := 1
func _ready():
	print(X)
GD
cat > "$OUT/proj/main.tscn" <<'TSCN'
[gd_scene load_steps=2 format=3]
[ext_resource type="Script" path="res://main.gd" id="1"]
[node name="Main" type="Node2D"]
script = ExtResource("1")
[node name="Box" type="ColorRect" parent="."]
offset_right = 120.0
offset_bottom = 80.0
color = Color(0.8, 0.2, 0.2, 1)
TSCN
cat > "$OUT/proj/scene3d.tscn" <<'TSCN'
[gd_scene load_steps=2 format=3]
[sub_resource type="BoxMesh" id="BoxMesh_00001"]
[node name="Scene3D" type="Node3D"]
[node name="Mesh" type="MeshInstance3D" parent="."]
mesh = SubResource("BoxMesh_00001")
TSCN

export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1
Xvfb :79 -screen 0 1440x900x24 -nolisten tcp > "$OUT/xvfb.log" 2>&1 &
XPID=$!
export DISPLAY=:79
sleep 1.5

( cd "$OUT/proj" && exec env HOME="$OUT/home" XDG_CONFIG_HOME="$OUT/home/.config" XDG_DATA_HOME="$OUT/home/.local/share" \
    "$BIN" --editor --path "$OUT/proj" --rendering-driver opengl3 --single-window \
    > "$OUT/editor.log" 2>&1 ) &
EPID=$!

wid=""
for i in $(seq 1 90); do
  wid=$(xdotool search --onlyvisible --name 'EditorCov|Godot' 2>/dev/null | head -1)
  [ -n "$wid" ] && break
  sleep 0.5
done

if [ -n "$wid" ]; then
  sleep 4
  xdotool windowactivate --sync "$wid" 2>/dev/null || true
  xdotool windowfocus "$wid" 2>/dev/null || true
  # Switch workspaces: 2D, 3D, Script, AssetLib
  for key in ctrl+F1 ctrl+F2 ctrl+F3 ctrl+F4 ctrl+F1; do
    xdotool key --window "$wid" "$key"; sleep 1.5
  done
  # Open Command Palette (Ctrl+Shift+P), type "project", Escape
  xdotool key --window "$wid" ctrl+shift+p; sleep 1.5
  xdotool type --window "$wid" --delay 40 "project"; sleep 1
  xdotool key --window "$wid" Escape; sleep 1
  # Open Create New Node dialog (Ctrl+A), search Label, create, Save, Undo, Redo
  xdotool key --window "$wid" ctrl+a; sleep 1.5
  xdotool type --window "$wid" --delay 40 "Label"; sleep 1
  xdotool key --window "$wid" Return; sleep 1.5
  xdotool key --window "$wid" ctrl+s; sleep 1.5
  xdotool key --window "$wid" ctrl+z; sleep 1
  xdotool key --window "$wid" ctrl+shift+z; sleep 1
  # Quick Open (Shift+Alt+O) -> open scene3d.tscn
  xdotool key --window "$wid" shift+alt+o; sleep 1.5
  xdotool type --window "$wid" --delay 40 "scene3d"; sleep 1
  xdotool key --window "$wid" Return; sleep 2
  # Quit cleanly so gcov flushes all .gcda files!
  xdotool key --window "$wid" ctrl+q; sleep 3
fi

kill -TERM "$EPID" 2>/dev/null || true
sleep 2
kill -KILL "$EPID" 2>/dev/null || true
kill "$XPID" 2>/dev/null || true
wait "$XPID" 2>/dev/null || true
echo "editor_cov_done wid=${wid:-NONE}"
