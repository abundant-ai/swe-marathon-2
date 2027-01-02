#!/usr/bin/env bash
# amd64 runtime, determinism, OpenGL/GUI, and upstream self-contained Python test probe.
set -uo pipefail
OUT=${1:-/out}
P=${2:-/opt/blender}
mkdir -p "$OUT"

WRAP="setarch $(uname -m) -R"
$WRAP true 2>/dev/null || { echo "setarch -R not allowed"; WRAP=""; }

{
  "$P/blender" --version
  uname -a
  nproc
  cat /opt/blender-build-time.txt 2>/dev/null || true
  echo "WRAP=$WRAP"
} > "$OUT/version.txt" 2>&1

# 1. Headless + Xvfb rendering determinism (Cycles CPU, Workbench, EEVEE Next, OBJ/STL/PLY/GLB/FBX)
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp > "$OUT/xvfb.log" 2>&1 &
XPID=$!
trap 'kill $XPID 2>/dev/null || true' EXIT
sleep 2

DISPLAY=:99 LIBGL_ALWAYS_SOFTWARE=1 glxinfo -B > "$OUT/glxinfo.txt" 2>&1 || true

cat > /tmp/det_scene.py <<'PY'
import bpy, os, sys
out = sys.argv[-1]
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=False)
bpy.ops.mesh.primitive_torus_add(location=(0, 0, 0.5))
t = bpy.context.active_object
t.modifiers.new("Sub", "SUBSURF").render_levels = 2
t.modifiers.new("Bev", "BEVEL").width = 0.02
mat = bpy.data.materials.new("RedMetal"); mat.use_nodes = True
b = mat.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.85, 0.15, 0.1, 1.0)
b.inputs["Metallic"].default_value = 0.8
b.inputs["Roughness"].default_value = 0.2
t.data.materials.append(mat)
t.rotation_euler = (0, 0, 0); t.keyframe_insert("rotation_euler", frame=1)
t.rotation_euler = (0, 0, 1.57); t.keyframe_insert("rotation_euler", frame=10)
bpy.context.scene.frame_set(5)

bpy.ops.wm.obj_export(filepath=os.path.join(out, "s.obj"))
bpy.ops.wm.stl_export(filepath=os.path.join(out, "s.stl"))
bpy.ops.wm.ply_export(filepath=os.path.join(out, "s.ply"))
bpy.ops.export_scene.gltf(filepath=os.path.join(out, "s.glb"), export_format='GLB')
bpy.ops.export_scene.fbx(filepath=os.path.join(out, "s.fbx"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "s.blend"))

sc = bpy.context.scene
sc.render.resolution_x = 320; sc.render.resolution_y = 240
for eng, fn in [("CYCLES", "cycles.png"), ("BLENDER_WORKBENCH", "workbench.png"), ("BLENDER_EEVEE_NEXT", "eevee.png")]:
    sc.render.engine = eng
    if eng == "CYCLES":
        sc.cycles.device = "CPU"; sc.cycles.samples = 16; sc.cycles.use_denoising = False; sc.cycles.seed = 42
    elif eng == "BLENDER_EEVEE_NEXT":
        sc.eevee.taa_render_samples = 16
    sc.render.filepath = os.path.join(out, fn)
    bpy.ops.render.render(write_still=True)
PY

echo "=== DETERMINISM (A vs B) ===" > "$OUT/determinism.txt"
for run in A B; do
  t0=$(date +%s%3N)
  DISPLAY=:99 LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=1 OMP_NUM_THREADS=1 HOME="/tmp/det_$run" \
    $WRAP "$P/blender" -b --factory-startup --threads 1 --python-exit-code 1 --python /tmp/det_scene.py -- "$OUT/det_$run" \
    > "$OUT/det_${run}.log" 2>&1
  rc=$?
  t1=$(date +%s%3N)
  echo "Run $run: rc=$rc time=$((t1 - t0))ms" >> "$OUT/determinism.txt"
done

for f in s.obj s.mtl s.stl s.ply s.glb s.fbx s.blend cycles.png workbench.png eevee.png; do
  if [ -f "$OUT/det_A/$f" ] && [ -f "$OUT/det_B/$f" ]; then
    if cmp -s "$OUT/det_A/$f" "$OUT/det_B/$f"; then
      echo "  $f: BYTE-IDENTICAL ($(stat -c%s "$OUT/det_A/$f") B)" >> "$OUT/determinism.txt"
    elif [[ "$f" == *.png ]]; then
      ae=$(compare -metric AE "$OUT/det_A/$f" "$OUT/det_B/$f" null: 2>&1 || true)
      echo "  $f: PNG pixel AE=$ae ($(stat -c%s "$OUT/det_A/$f") B)" >> "$OUT/determinism.txt"
    else
      echo "  $f: DIFFERS (A=$(stat -c%s "$OUT/det_A/$f") B=$(stat -c%s "$OUT/det_B/$f"))" >> "$OUT/determinism.txt"
    fi
  else
    echo "  $f: MISSING" >> "$OUT/determinism.txt"
  fi
done

# 2. Interactive GUI determinism
echo "=== GUI PROBE (A vs B) ===" > "$OUT/gui.txt"
for run in A B; do
  mkdir -p "/tmp/gui_$run"
  DISPLAY=:99 LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=1 HOME="/tmp/gui_$run" \
    $WRAP "$P/blender" --factory-startup -noaudio --window-geometry 0 0 1280 800 --threads 1 \
    > "$OUT/gui_${run}.log" 2>&1 &
  BPID=$!
  sleep 8
  DISPLAY=:99 xdotool mousemove 500 400 click 1
  sleep 3
  DISPLAY=:99 xdotool key n
  sleep 3
  DISPLAY=:99 import -window root "$OUT/gui_${run}_sidebar.png"
  DISPLAY=:99 xdotool key Tab
  sleep 3
  DISPLAY=:99 import -window root "$OUT/gui_${run}_editmode.png"
  kill $BPID 2>/dev/null || true; wait $BPID 2>/dev/null || true
done
for st in sidebar editmode; do
  ae=$(compare -metric AE "$OUT/gui_A_${st}.png" "$OUT/gui_B_${st}.png" null: 2>&1 || true)
  echo "  GUI ${st}: pixel AE=$ae (size=$(stat -c%s "$OUT/gui_A_${st}.png") B)" >> "$OUT/gui.txt"
done

# 3. Upstream self-contained Python test suites from /src/blender/tests/python
echo "=== UPSTREAM SELF-CONTAINED PYTHON TESTS ===" > "$OUT/upstream_py.txt"
for t in bl_pyapi_bpy_path.py bl_pyapi_bpy_utils_units.py bl_pyapi_idprop.py \
         bl_pyapi_mathutils.py bl_pyapi_prop_array.py bl_pyapi_text.py \
         bl_keymap_validate.py bl_keymap_completeness.py bl_load_addons.py \
         bl_load_py_modules.py bl_bundled_modules.py bl_rna_defaults.py \
         bl_pyapi_bpy_driver_secure_eval.py bl_id_management.py; do
  p="/src/blender/tests/python/$t"
  [ -f "$p" ] || continue
  t0=$(date +%s%3N)
  out=$(HOME="/tmp/ut_$t" PYTHONPATH="/src/blender/tests/python/modules" \
        timeout 120 $WRAP "$P/blender" -b --factory-startup --threads 1 --python-exit-code 1 --python "$p" 2>&1)
  rc=$?
  t1=$(date +%s%3N)
  sum=$(echo "$out" | grep -E '^(Ran [0-9]+|OK|FAILED|Error)' | tr '\n' ' ' | cut -c1-80)
  printf "  %-36s rc=%-3d %5dms  %s\n" "$t" "$rc" "$((t1 - t0))" "$sum" >> "$OUT/upstream_py.txt"
done
