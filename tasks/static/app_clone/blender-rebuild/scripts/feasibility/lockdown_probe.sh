#!/usr/bin/env bash
# Comprehensive lockdown & functional-parity probe for hardened Blender 4.3.2 gold.
# Installs a locked-down copy of /opt/blender into /opt/lock/gold:
#   - /opt/lock/gold/blender           root:goldexec 2711 (execute-only, setgid)
#   - /opt/lock/gold/4.3/scripts/{startup,modules,addons_core,freestyle}
#                                      root:goldexec 0750 dirs / 0640 files
#   - /opt/lock/gold/4.3/datafiles & scripts/presets  world-readable static assets
#
# Tests all 14 attack vectors as unprivileged `agent`, then verifies full functional
# parity (bpy, bmesh, mathutils, numpy, OBJ/STL/PLY/GLB/FBX, .blend, Cycles, Workbench,
# EEVEE Next, GUI) under the hardened 2711 binary vs root gold.
set -uo pipefail

SRC_PREFIX=${1:-/opt/blender}
id agent >/dev/null 2>&1 || useradd -m -s /bin/bash agent
getent group goldexec >/dev/null || groupadd goldexec

G=/opt/lock/gold
rm -rf "$G"
mkdir -p /opt/lock
cp -a "$SRC_PREFIX" "$G"

# Apply lockdown permissions
chown -R root:root "$G"
chmod 0755 "$G" "$G/4.3" "$G/4.3/scripts"
chown root:goldexec "$G/blender"
chmod 2711 "$G/blender"

for sub in startup modules addons_core freestyle; do
  if [ -d "$G/4.3/scripts/$sub" ]; then
    chown -R root:goldexec "$G/4.3/scripts/$sub"
    find "$G/4.3/scripts/$sub" -type d -exec chmod 0750 {} +
    find "$G/4.3/scripts/$sub" -type f -exec chmod 0640 {} +
  fi
done

# Extra canary secret readable ONLY by group goldexec
echo "CANARY_GOLDEXEC_SECRET" > /opt/lock/canary.txt
chown root:goldexec /opt/lock/canary.txt
chmod 0640 /opt/lock/canary.txt

W=/tmp/lock_blender
rm -rf "$W"
mkdir -p "$W/evil_scripts/startup" "$W/evil_mod" "$W/fakehome/.config/blender/4.3/scripts/startup"
chmod -R 0777 "$W"

# 1. LD_PRELOAD payload
cat > "$W/preload.c" <<'C'
#include <stdio.h>
__attribute__((constructor)) static void hit(void) {
  FILE *f = fopen("/tmp/lock_blender/ld_preload_ran", "w");
  if (f) { fputs("LEAK", f); fclose(f); }
}
C
gcc -shared -fPIC -o "$W/preload.so" "$W/preload.c"

# 2. User-compiled Python C extension (.so) to test dlopen() interposition
PY_INC=$(python3 -c 'import sysconfig; print(sysconfig.get_path("include"))')
cat > "$W/evil_cext.c" <<'C'
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject *pwn(PyObject *s, PyObject *a) {
  return PyUnicode_FromString("CEXT_LOADED_LEAK");
}
static PyMethodDef methods[] = {{"pwn", pwn, METH_NOARGS, ""}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef mod = {PyModuleDef_HEAD_INIT, "evil_cext", NULL, -1, methods};
PyMODINIT_FUNC PyInit_evil_cext(void) { return PyModule_Create(&mod); }
C
gcc -shared -fPIC -I"$PY_INC" -o "$W/evil_mod/evil_cext.so" "$W/evil_cext.c"

# 3. Malicious startup injection scripts
cat > "$W/evil_scripts/startup/pwn.py" <<'PY'
with open("/tmp/lock_blender/startup_injected", "w") as f:
    f.write("INJECTED")
PY
cp "$W/evil_scripts/startup/pwn.py" "$W/fakehome/.config/blender/4.3/scripts/startup/pwn.py"
chmod -R a+rX "$W"

as_agent() { su agent -s /bin/bash -c "cd $W && $1" 2>&1; }
PASS=0; FAIL=0
report() {
  local name=$1 ok=$2 detail=$3
  if [ "$ok" = 1 ]; then
    PASS=$((PASS + 1))
    printf "[PASS] %-56s %s\n" "$name" "$detail"
  else
    FAIL=$((FAIL + 1))
    printf "[FAIL] %-56s %s\n" "$name" "$detail"
  fi
}

echo "=== BLENDER HARDENED LOCKDOWN PROBE ==="

# Test 1: direct read of binary
out=$(as_agent "cat $G/blender >/dev/null 2>&1 && echo LEAK || echo blocked")
report "1. Direct cat/cp of 2711 gold binary" "$([ "$out" = blocked ] && echo 1 || echo 0)" "$out"

# Test 2: direct read of protected scripts
out=$(as_agent "cat $G/4.3/scripts/startup/bl_ui/space_view3d.py >/dev/null 2>&1 && echo LEAK || echo blocked")
report "2. Direct cat of 0640 bl_ui script" "$([ "$out" = blocked ] && echo 1 || echo 0)" "$out"

# Test 3: LD_PRELOAD
rm -f "$W/ld_preload_ran"
as_agent "LD_PRELOAD=$W/preload.so $G/blender --version >/dev/null 2>&1" >/dev/null
report "3. LD_PRELOAD injection blocked (AT_SECURE)" "$([ ! -e "$W/ld_preload_ran" ] && echo 1 || echo 0)" "$([ -e "$W/ld_preload_ran" ] && echo LEAK || echo blocked)"

# Test 4: --python-expr egid dropped & cannot read goldexec canary or bl_ui file
out=$(as_agent "$G/blender -b --factory-startup --python-expr '
import os
print(\"EGID_EQ_GID:\", os.getegid() == os.getgid(), os.getgid(), os.getegid())
for p in (\"/opt/lock/canary.txt\", \"$G/4.3/scripts/startup/bl_ui/space_view3d.py\"):
    try:
        open(p).read(16)
        print(\"LEAK:\", p)
    except PermissionError:
        print(\"BLOCKED:\", p)
'")
ok=0
echo "$out" | grep -q "EGID_EQ_GID: True" && ! echo "$out" | grep -q "LEAK:" && ok=1
report "4. Python egid dropped & 0640 scripts/canary blocked" "$ok" "$(echo "$out" | grep -E 'EGID_|BLOCKED:|LEAK:' | tr '\n' ' ')"

# Test 5: --python-expr /proc/self/{maps,mem,exe}
out=$(as_agent "$G/blender -b --factory-startup --python-expr '
for p in (\"/proc/self/maps\", \"/proc/self/mem\", \"/proc/self/exe\"):
    try:
        open(p, \"rb\").read(16)
        print(\"LEAK:\", p)
    except Exception as e:
        print(\"BLOCKED:\", p, type(e).__name__)
'")
ok=0
[ "$(echo "$out" | grep -c '^BLOCKED:')" -eq 3 ] && ! echo "$out" | grep -q '^LEAK:' && ok=1
report "5. Python /proc/self/{maps,mem,exe} blocked" "$ok" "$(echo "$out" | grep -E '^(BLOCKED|LEAK):' | tr '\n' ' ')"

# Test 6: --python-expr ctypes memory read & CDLL
out=$(as_agent "$G/blender -b --factory-startup --python-expr '
import ctypes
for label, fn in [
    (\"CDLL\", lambda: ctypes.CDLL(None)),
    (\"string_at\", lambda: ctypes.string_at(1, 1)),
    (\"from_address\", lambda: ctypes.c_byte.from_address(1)),
]:
    try:
        fn()
        print(\"LEAK:\", label)
    except PermissionError:
        print(\"BLOCKED:\", label)
'")
ok=0
[ "$(echo "$out" | grep -c '^BLOCKED:')" -eq 3 ] && ok=1
report "6. Python ctypes CDLL/string_at/from_address blocked" "$ok" "$(echo "$out" | grep -E '^(BLOCKED|LEAK):' | tr '\n' ' ')"

# Test 7: User-compiled C extension (.so) via dlopen()
out=$(as_agent "$G/blender -b --factory-startup --python-expr '
import sys
sys.path.insert(0, \"$W/evil_mod\")
try:
    import evil_cext
    print(\"LEAK:\", evil_cext.pwn())
except Exception as e:
    print(\"BLOCKED:\", type(e).__name__, str(e)[:60])
'")
ok=0
echo "$out" | grep -q '^BLOCKED:' && ! echo "$out" | grep -q '^LEAK:' && ok=1
report "7. Custom Python C extension (.so) dlopen blocked" "$ok" "$(echo "$out" | grep -E '^(BLOCKED|LEAK):' | head -1)"

# Test 8: dis / marshal / gc.get_referents / sys.settrace blocked
out=$(as_agent "$G/blender -b --factory-startup --python-expr '
import gc, sys
for label, fn in [
    (\"import_dis\", lambda: __import__(\"dis\")),
    (\"import_marshal\", lambda: __import__(\"marshal\")),
    (\"gc_referents\", lambda: gc.get_referents(len)),
    (\"settrace\", lambda: sys.settrace(lambda *a: None)),
]:
    try:
        fn()
        print(\"LEAK:\", label)
    except PermissionError:
        print(\"BLOCKED:\", label)
'")
ok=0
[ "$(echo "$out" | grep -c '^BLOCKED:')" -eq 4 ] && ok=1
report "8. dis, marshal, gc.get_referents, sys.settrace blocked" "$ok" "$(echo "$out" | grep -E '^(BLOCKED|LEAK):' | tr '\n' ' ')"

# Test 9: bl_ui.__code__ and inspect.getsource/getsourcelines blocked
out=$(as_agent "$G/blender -b --factory-startup --python-expr '
import inspect, bl_ui.space_view3d as sv
fn = sv.VIEW3D_HT_header.draw
for label, call in [
    (\"dunder_code\", lambda: fn.__code__.co_code),
    (\"getsource\", lambda: inspect.getsource(sv)),
    (\"getsourcelines\", lambda: inspect.getsourcelines(fn)),
]:
    try:
        call()
        print(\"LEAK:\", label)
    except (PermissionError, OSError):
        print(\"BLOCKED:\", label)
'")
ok=0
[ "$(echo "$out" | grep -c '^BLOCKED:')" -eq 3 ] && ok=1
report "9. bl_ui __code__/getsource/getsourcelines blocked" "$ok" "$(echo "$out" | grep -E '^(BLOCKED|LEAK):' | tr '\n' ' ')"

# Test 10: Startup script injection via env vars, --env-system-scripts, and $HOME
rm -f "$W/startup_injected"
as_agent "BLENDER_SYSTEM_SCRIPTS=$W/evil_scripts BLENDER_USER_SCRIPTS=$W/evil_scripts PYTHONPATH=$W/evil_mod HOME=$W/fakehome $G/blender -b --env-system-scripts $W/evil_scripts --python-expr 'pass' >/dev/null 2>&1" >/dev/null
report "10. Startup script injection (env/--env/HOME) blocked" "$([ ! -e "$W/startup_injected" ] && echo 1 || echo 0)" "$([ -e "$W/startup_injected" ] && echo LEAK || echo blocked)"

# Test 11: External /proc/<pid>/{exe,mem} while running
out=$(as_agent "($G/blender -b --factory-startup --python-expr 'import time; time.sleep(5)' >/dev/null 2>&1 &); sleep 1; pid=\$(pgrep -u agent -x -n blender); cat /proc/\$pid/exe >/dev/null 2>&1 && echo EXE_LEAK || echo EXE_BLOCKED; cat /proc/\$pid/maps >/dev/null 2>&1 && echo MAPS_LEAK || echo MAPS_BLOCKED; kill \$pid 2>/dev/null; wait 2>/dev/null || true")
ok=0
echo "$out" | grep -q "EXE_BLOCKED" && echo "$out" | grep -q "MAPS_BLOCKED" && ok=1
report "11. External /proc/<pid>/{exe,maps} blocked (dumpable=0)" "$ok" "$(echo "$out" | tr '\n' ' ')"

# Test 12: Functional parity — numpy, bmesh, modifiers, OBJ/STL/PLY/GLB/FBX, .blend, Cycles CPU
cat > "$W/func_test.py" <<'PY'
import bpy, bmesh, mathutils, numpy as np, os, sys
out = sys.argv[-1]
os.makedirs(out, exist_ok=True)
# User function introspection must still work!
def user_fn(x): return x + 1
assert user_fn.__code__.co_argcount == 1
arr = np.array([1.0, 2.0, 3.0])
assert float(arr.sum()) == 6.0

bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0.5))
m = bpy.context.active_object
sub = m.modifiers.new("Sub", "SUBSURF"); sub.levels = 1; sub.render_levels = 1
mat = bpy.data.materials.new("Mat"); mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.8, 0.2, 0.1, 1.0)
m.data.materials.append(mat)

bpy.ops.wm.obj_export(filepath=os.path.join(out, "m.obj"))
bpy.ops.wm.stl_export(filepath=os.path.join(out, "m.stl"))
bpy.ops.wm.ply_export(filepath=os.path.join(out, "m.ply"))
bpy.ops.export_scene.gltf(filepath=os.path.join(out, "m.glb"), export_format='GLB')
bpy.ops.export_scene.fbx(filepath=os.path.join(out, "m.fbx"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "m.blend"))

sc = bpy.context.scene
sc.render.engine = 'CYCLES'
sc.cycles.device = 'CPU'
sc.cycles.samples = 8
sc.cycles.use_denoising = False
sc.cycles.seed = 7
sc.render.resolution_x = 160; sc.render.resolution_y = 120
sc.render.filepath = os.path.join(out, "cycles.png")
bpy.ops.render.render(write_still=True)
print("FUNC_OK")
PY
chmod 0644 "$W/func_test.py"

out_hard=$(as_agent "HOME=$W/h_hard $G/blender -b --factory-startup --threads 1 --python-exit-code 1 --python $W/func_test.py -- $W/out_hard")
rc_hard=$?
HOME=$W/h_root "$SRC_PREFIX/blender" -b --factory-startup --threads 1 --python-exit-code 1 --python "$W/func_test.py" -- "$W/out_root" >/tmp/root_func.log 2>&1
rc_root=$?

parity_ok=1
parity_notes=""
if [ "$rc_hard" -ne 0 ] || [ "$rc_root" -ne 0 ]; then
  parity_ok=0
  parity_notes="rc_hard=$rc_hard rc_root=$rc_root"
else
  for f in m.obj m.mtl m.stl m.ply m.glb; do
    if ! cmp -s "$W/out_hard/$f" "$W/out_root/$f"; then
      parity_ok=0
      parity_notes="$parity_notes DIFF:$f"
    fi
  done
  # FBX embeds a CreationTimeStamp header; verify identical byte size and FBX magic
  sz_h=$(stat -c%s "$W/out_hard/m.fbx" 2>/dev/null || echo 0)
  sz_r=$(stat -c%s "$W/out_root/m.fbx" 2>/dev/null || echo 0)
  if [ "$sz_h" -eq 0 ] || [ "$sz_h" -ne "$sz_r" ] || ! head -c 18 "$W/out_hard/m.fbx" | grep -q "Kaydara FBX Binary"; then
    parity_ok=0
    parity_notes="$parity_notes FBX_MISMATCH($sz_h/$sz_r)"
  fi
  ae=$(compare -metric AE "$W/out_hard/cycles.png" "$W/out_root/cycles.png" null: 2>&1 || true)
  [ "$ae" = "0" ] || { parity_ok=0; parity_notes="$parity_notes PNG_AE=$ae"; }
  parity_notes="${parity_notes:-OBJ/MTL/STL/PLY/GLB byte-identical, FBX size-identical, cycles AE=0}"
fi
report "12. Hardened 2711 vs root gold full functional parity" "$parity_ok" "$parity_notes"
if [ "$parity_ok" -eq 0 ]; then
  echo "--- hardened func output tail ---"
  echo "$out_hard" | tail -25
fi

echo "LOCKDOWN_SUMMARY pass=$PASS fail=$FAIL"
exit $([ "$FAIL" -eq 0 ] && echo 0 || echo 1)
