#!/usr/bin/env bash
# Runs the full amd64 Probe v1 suite on Godot 4.8-stable:
#   1. Lockdown probe on BOTH stock /opt/godot/bin/godot and locked /opt/godot/bin/godot-locked
#   2. Determinism probe (Run A vs Run B, with setarch -R when allowed):
#      - Full upstream GDScript test suite (~636 black-box tests with utils.notest.gd & helpers)
#      - 2D + 3D GodotPhysics + 3D JoltPhysics simulation + AnimationPlayer + .tscn/.scn
#      - --write-movie 3D PBR + 2D HUD + WAV audio under BOTH opengl3 (llvmpipe) AND vulkan (lavapipe)
#      - --export-pack (.pck determinism) + --doctool (942 XMLs)
#   3. Interactive Editor GUI probe under BOTH opengl3 (llvmpipe) AND vulkan (lavapipe)
#   4. Coverage run (when /opt/godot-cov/bin/godot exists) + gcovr summary per directory
#
# Usage: probe_all.sh <out_dir> <probes_dir>
set -uo pipefail
OUT=${1:-/out}
PROBES=${2:-$(cd "$(dirname "$0")" && pwd)}
mkdir -p "$OUT"

{
  echo "=== HOST & BUILD INFO ==="
  uname -a
  nproc
  cat /opt/build-time.txt 2>/dev/null || true
  cat /opt/godot-version.txt 2>/dev/null || true
  vulkaninfo --summary 2>&1 | head -n 30 || true
} > "$OUT/host_info.txt" 2>&1

WRAP="setarch $(uname -m) -R"
if ! $WRAP true 2>/dev/null; then
  echo "setarch -R: NOT PERMITTED" >> "$OUT/host_info.txt"
  WRAP=""
else
  echo "setarch -R: ENABLED" >> "$OUT/host_info.txt"
fi

echo "=== 1A. LOCKDOWN (stock) ==="
bash "$PROBES/lockdown_probe.sh" /opt/godot/bin/godot > "$OUT/lockdown_stock.txt" 2>&1
echo "=== 1B. LOCKDOWN (locked) ==="
bash "$PROBES/lockdown_probe.sh" /opt/godot/bin/godot-locked > "$OUT/lockdown_locked.txt" 2>&1

# Prepare shared test projects
P="$OUT/projects"
rm -rf "$P"
mkdir -p "$P/gdsuite" "$P/sim" "$P/movie_gl" "$P/movie_vk" "$P/pack"

# 2A) Full upstream GDScript scripts copied cleanly (including utils.notest.gd & sibling helpers)
cp -a /src/godot/modules/gdscript/tests/scripts "$P/gdsuite/scripts"
cat > "$P/gdsuite/project.godot" <<'CFG'
config_version=5
[application]
config/name="GDSuite"
[autoload]
Utils="*res://scripts/utils.notest.gd"
CFG
# Wait: check if utils.notest.gd has class_name Utils (if so, autoload would conflict; detect!)
if grep -q "^class_name Utils" "$P/gdsuite/scripts/utils.notest.gd" 2>/dev/null; then
  sed -i '/^\[autoload\]/,$d' "$P/gdsuite/project.godot"
fi

cat > "$P/gdsuite/runner.gd" <<'GD'
extends SceneTree
func _init():
    var args = OS.get_cmdline_user_args()
    if args.is_empty():
        quit(2)
        return
    var scr = load(args[0])
    if scr == null:
        print("LOAD_FAIL")
        quit(1)
        return
    var obj = scr.new()
    if obj == null:
        print("INSTANTIATE_FAIL")
        quit(1)
        return
    if obj.has_method("test"):
        obj.test()
    else:
        print("NO_TEST_METHOD")
        quit(3)
        return
    quit(0)
GD

# Build list of runnable runtime/parser/analyzer tests (skip C++ Test* hooks & completion/lsp)
python3 - "$P/gdsuite/scripts" > "$P/gd_list.txt" <<'PY'
import sys, pathlib, re
root = pathlib.Path(sys.argv[1])
for sub in ["runtime/features", "runtime/errors", "parser/features", "parser/errors", "parser/warnings", "analyzer/features", "analyzer/errors", "analyzer/warnings"]:
    d = root / sub
    if not d.exists(): continue
    for gd in sorted(d.glob("*.gd")):
        if gd.name.endswith(".notest.gd"): continue
        txt = gd.read_text(errors="ignore")
        if re.search(r"\bTest[A-Z]\w+", txt): continue
        print(f"{sub}/{gd.name}")
PY
echo "GDSCRIPT_SELECTED=$(wc -l < "$P/gd_list.txt")" >> "$OUT/host_info.txt"

# 2B) Physics (GodotPhysics2D + GodotPhysics3D + JoltPhysics3D) + Animation + Serialization
make_sim_proj() {
  local dir=$1 phys3d=$2
  mkdir -p "$dir"
  cat > "$dir/project.godot" <<CFG
config_version=5
[application]
config/name="SimProbe"
[physics]
common/physics_ticks_per_second=60
3d/physics_engine="${phys3d}"
CFG
  cat > "$dir/sim.gd" <<'GD'
extends SceneTree
var tick := 0
var b2d: RigidBody2D
var b3d: RigidBody3D
var anim: AnimationPlayer
var target_node: Node2D

func _initialize():
    var root_node = Node.new()
    root_node.name = "SimRoot"
    root.add_child(root_node)

    var floor2d = StaticBody2D.new()
    var cs2d = CollisionShape2D.new()
    var rect = RectangleShape2D.new()
    rect.size = Vector2(200, 20)
    cs2d.shape = rect
    floor2d.position = Vector2(0, 100)
    floor2d.add_child(cs2d)
    root_node.add_child(floor2d)

    b2d = RigidBody2D.new()
    b2d.position = Vector2(10, 0)
    b2d.linear_velocity = Vector2(25, -10)
    var bcs2d = CollisionShape2D.new()
    var circ = CircleShape2D.new()
    circ.radius = 12.0
    bcs2d.shape = circ
    b2d.add_child(bcs2d)
    root_node.add_child(b2d)

    var floor3d = StaticBody3D.new()
    var cs3d = CollisionShape3D.new()
    var box = BoxShape3D.new()
    box.size = Vector3(20, 1, 20)
    cs3d.shape = box
    floor3d.position = Vector3(0, -2, 0)
    floor3d.add_child(cs3d)
    root_node.add_child(floor3d)

    b3d = RigidBody3D.new()
    b3d.position = Vector3(0.5, 4.0, -0.25)
    b3d.linear_velocity = Vector3(1.5, 0.0, 0.5)
    var bcs3d = CollisionShape3D.new()
    var sph = SphereShape3D.new()
    sph.radius = 0.5
    bcs3d.shape = sph
    b3d.add_child(bcs3d)
    root_node.add_child(b3d)

    target_node = Node2D.new()
    target_node.name = "AnimTarget"
    root_node.add_child(target_node)
    anim = AnimationPlayer.new()
    root_node.add_child(anim)
    var a = Animation.new()
    a.length = 1.0
    var tidx = a.add_track(Animation.TYPE_VALUE)
    a.track_set_path(tidx, NodePath("AnimTarget:position"))
    a.track_insert_key(tidx, 0.0, Vector2(0, 0))
    a.track_insert_key(tidx, 1.0, Vector2(100, 50))
    var lib = AnimationLibrary.new()
    lib.add_animation("move", a)
    anim.add_animation_library("", lib)
    anim.play("move")

    var out_dir = OS.get_cmdline_user_args()[0]
    for child in root_node.get_children():
        child.owner = root_node
        for gc in child.get_children():
            gc.owner = root_node
    var ps = PackedScene.new()
    ps.pack(root_node)
    ResourceSaver.save(ps, out_dir + "/scene.tscn")
    ResourceSaver.save(ps, out_dir + "/scene.scn")

func _physics_process(_delta):
    tick += 1
    if tick % 15 == 0:
        print("T=%03d 2D=(%.6f,%.6f) 3D=(%.6f,%.6f,%.6f) ANIM=(%.4f,%.4f)" % [
            tick, b2d.position.x, b2d.position.y,
            b3d.position.x, b3d.position.y, b3d.position.z,
            target_node.position.x, target_node.position.y
        ])
    if tick >= 90:
        quit(0)
        return true
    return false
GD
}
make_sim_proj "$P/sim_godot3d" "GodotPhysics3D"
make_sim_proj "$P/sim_jolt3d" "Jolt Physics"

# 2C) Movie projects (gl_compatibility AND forward_plus)
make_movie_proj() {
  local dir=$1 method=$2
  mkdir -p "$dir"
  cat > "$dir/project.godot" <<CFG
config_version=5
[application]
config/name="MovieProbe"
run/main_scene="res://main.tscn"
[display]
window/size/viewport_width=320
window/size/viewport_height=240
[rendering]
renderer/rendering_method="${method}"
renderer/rendering_method.mobile="${method}"
CFG
  cat > "$dir/main.tscn" <<'TSCN'
[gd_scene load_steps=2 format=3]
[ext_resource type="Script" path="res://main.gd" id="1"]
[node name="Main" type="Node3D"]
script = ExtResource("1")
TSCN
  cat > "$dir/main.gd" <<'GD'
extends Node3D
var mesh_inst: MeshInstance3D
var playback: AudioStreamGeneratorPlayback
var phase := 0.0

func _ready():
    var cam = Camera3D.new()
    cam.position = Vector3(0, 1.8, 4.0)
    add_child(cam)
    cam.look_at(Vector3.ZERO, Vector3.UP)

    var light = DirectionalLight3D.new()
    light.rotation_degrees = Vector3(-45, 35, 0)
    light.shadow_enabled = true
    add_child(light)

    mesh_inst = MeshInstance3D.new()
    var box = BoxMesh.new()
    box.size = Vector3(1.2, 1.2, 1.2)
    var mat = StandardMaterial3D.new()
    mat.albedo_color = Color(0.85, 0.25, 0.15)
    mat.metallic = 0.2
    mat.roughness = 0.4
    box.material = mat
    mesh_inst.mesh = box
    add_child(mesh_inst)

    var floor_inst = MeshInstance3D.new()
    var plane = PlaneMesh.new()
    plane.size = Vector2(8, 8)
    var fmat = StandardMaterial3D.new()
    fmat.albedo_color = Color(0.3, 0.55, 0.75)
    plane.material = fmat
    floor_inst.mesh = plane
    floor_inst.position = Vector3(0, -1.0, 0)
    add_child(floor_inst)

    var cl = CanvasLayer.new()
    var rect = ColorRect.new()
    rect.color = Color(0.1, 0.9, 0.3, 0.8)
    rect.position = Vector2(12, 12)
    rect.size = Vector2(48, 24)
    cl.add_child(rect)
    add_child(cl)

    var asp = AudioStreamPlayer.new()
    var gen = AudioStreamGenerator.new()
    gen.mix_rate = 44100.0
    gen.buffer_length = 0.2
    asp.stream = gen
    add_child(asp)
    asp.play()
    playback = asp.get_stream_playback()
    _fill_audio()

func _fill_audio():
    if playback == null:
        return
    var inc = 440.0 / 44100.0
    var frames = playback.get_frames_available()
    for i in range(frames):
        var s = sin(phase * TAU) * 0.25
        playback.push_frame(Vector2(s, s))
        phase = fmod(phase + inc, 1.0)

func _process(delta):
    mesh_inst.rotate_y(delta * 1.5)
    mesh_inst.rotate_x(delta * 0.7)
    _fill_audio()
GD
}
make_movie_proj "$P/movie_gl" "gl_compatibility"
make_movie_proj "$P/movie_vk" "forward_plus"

# 2D) Export-pack project
cat > "$P/pack/project.godot" <<'CFG'
config_version=5
[application]
config/name="PackTest"
CFG
cat > "$P/pack/main.gd" <<'GD'
extends Node
func _ready(): print("PACK_OK")
GD
cat > "$P/pack/export_presets.cfg" <<'CFG'
[preset.0]
name="Linux"
platform="Linux"
runnable=true
export_filter="all_resources"
export_path="out.pck"
[preset.0.options]
CFG

run_suite_once() {
  local D=$1 BIN=$2 JOBS_GD=${3:-6}
  mkdir -p "$D/home" "$D/gd" "$D/sim_godot3d" "$D/sim_jolt3d" "$D/movie_gl" "$D/movie_vk" "$D/pack" "$D/doc"

  # Import GDSuite once so class_name Utils cache exists cleanly
  HOME="$D/home" $WRAP timeout 60 "$BIN" --headless --path "$P/gdsuite" --import --quit >/dev/null 2>&1 || true

  # Run all selected GDScript tests in parallel
  xargs -P "$JOBS_GD" -I{} bash -c '
    rel="{}"
    safe="${rel//\//__}"
    HOME="'"$D"'/home" '"$WRAP"' timeout 20 "'"$BIN"'" --headless --path "'"$P"'/gdsuite" \
      --script res://runner.gd -- "res://scripts/$rel" > "'"$D"'/gd/${safe}.out" 2>&1
    echo "RC=$?" >> "'"$D"'/gd/${safe}.out"
  ' < "$P/gd_list.txt"

  # Physics: GodotPhysics3D and Jolt Physics
  for eng in sim_godot3d sim_jolt3d; do
    HOME="$D/home" $WRAP timeout 60 "$BIN" --headless --fixed-fps 60 \
      --path "$P/$eng" --script res://sim.gd -- "$D/$eng" > "$D/$eng/stdout.txt" 2>&1
    echo "RC=$?" >> "$D/$eng/stdout.txt"
  done

  # --write-movie: opengl3 (llvmpipe) AND vulkan (lavapipe)
  Xvfb :88 -screen 0 640x480x24 -nolisten tcp > "$D/xvfb.log" 2>&1 &
  XPID=$!
  sleep 1

  DISPLAY=:88 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
    HOME="$D/home" $WRAP timeout 120 "$BIN" \
    --path "$P/movie_gl" --rendering-driver opengl3 \
    --write-movie "$D/movie_gl/frame.png" --fixed-fps 30 --quit-after 10 \
    > "$D/movie_gl/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/movie_gl/stdout.txt"

  DISPLAY=:88 LP_NUM_THREADS=1 VK_LOADER_DRIVERS_SELECT='*lvp*' \
    HOME="$D/home" $WRAP timeout 180 "$BIN" \
    --path "$P/movie_vk" --rendering-driver vulkan \
    --write-movie "$D/movie_vk/frame.png" --fixed-fps 30 --quit-after 10 \
    > "$D/movie_vk/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/movie_vk/stdout.txt"

  kill "$XPID" 2>/dev/null || true
  wait "$XPID" 2>/dev/null || true

  # --export-pack
  cp -a "$P/pack" "$D/pack_work"
  HOME="$D/home" $WRAP timeout 60 "$BIN" --headless --path "$D/pack_work" \
    --export-pack "Linux" "$D/pack/out.pck" > "$D/pack/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/pack/stdout.txt"
  rm -rf "$D/pack_work"

  # --doctool
  HOME="$D/home" $WRAP timeout 90 "$BIN" --headless --doctool "$D/doc" --no-docbase \
    > "$D/doc/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/doc/stdout.txt"

  # Multi-family harvest cases (34 deep feature cases: math, io, classdb, scene, gui, physics, nav/csg/gltf, 2D/3D render, audio DSP)
  if [ -f "$PROBES/harvest/gen_cases.py" ]; then
    python3 "$PROBES/harvest/gen_cases.py" --out "$D/hmanifest" >/dev/null
    Xvfb :89 -screen 0 1280x800x24 -nolisten tcp > "$D/xvfb_h.log" 2>&1 &
    HPID=$!
    sleep 1
    python3 - "$BIN" "$D/hmanifest/cases.json" "$D/harvest" "$D/home" <<'HPY'
import hashlib, json, os, pathlib, re, shutil, subprocess, sys
bin_path, manifest, out_root, home_base = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]
cases = json.loads(manifest.read_text())["cases"]
out_root.mkdir(parents=True, exist_ok=True)
for i, c in enumerate(cases):
    work = out_root / f"w_{i}"
    work.mkdir(parents=True, exist_ok=True)
    initial = set()
    for rel, content in c.get("files", {}).items():
        p = work / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(content)
        initial.add(rel)
    cmd = [bin_path] + [a.replace("{WORK}", str(work)) for a in c["args"]]
    env = dict(os.environ, HOME=home_base, LIBGL_ALWAYS_SOFTWARE="1", GALLIUM_DRIVER="llvmpipe", LP_NUM_THREADS="1", VK_LOADER_DRIVERS_SELECT="*lvp*")
    if c["mode"].startswith("movie_") or c["mode"] == "editor_gui":
        env["DISPLAY"] = ":89"
    try:
        r = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, errors="replace", timeout=90, check=False)
        rc, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = -1, "", "TIMEOUT"
    files_hash = {}
    for root_d, dirs, fnames in os.walk(work):
        dirs[:] = [d for d in dirs if d != ".godot"]
        for fn in sorted(fnames):
            p = pathlib.Path(root_d) / fn
            rel = str(p.relative_to(work))
            if rel in initial:
                continue
            if p.suffix in (".png", ".wav", ".pck", ".json", ".h", ".xml", ".txt", ".tscn", ".res"):
                raw = p.read_bytes()
                if p.suffix == ".tscn":
                    txt = raw.decode("utf-8", errors="replace")
                    txt = re.sub(r'([A-Za-z0-9]+)_([a-z0-9]{5})\b', r'\1_ID', txt)
                    txt = re.sub(r'unique_id=\d+', 'unique_id=N', txt)
                    txt = re.sub(r'uid="uid://[a-z0-9]+"', 'uid="uid://NORM"', txt)
                    raw = txt.encode()
                files_hash[rel] = hashlib.sha256(raw).hexdigest()[:16]
    (out_root / f"c_{i}.json").write_text(json.dumps({
        "id": c["id"], "family": c["family"], "mode": c["mode"], "rc": rc,
        "out": out.replace(str(work), "/WORK").replace(bin_path, "godot"),
        "err": err.replace(str(work), "/WORK").replace(bin_path, "godot"),
        "files": files_hash,
    }))
    shutil.rmtree(work, ignore_errors=True)
HPY
    kill "$HPID" 2>/dev/null || true
    wait "$HPID" 2>/dev/null || true
  fi
}

echo "=== 2. DETERMINISM RUN A ==="
t0=$(date +%s)
run_suite_once "$OUT/run_A" /opt/godot/bin/godot 6
echo "RUN_A_SECONDS=$(( $(date +%s) - t0 ))" >> "$OUT/host_info.txt"

echo "=== 2. DETERMINISM RUN B ==="
t0=$(date +%s)
run_suite_once "$OUT/run_B" /opt/godot/bin/godot 6
echo "RUN_B_SECONDS=$(( $(date +%s) - t0 ))" >> "$OUT/host_info.txt"

# Compare A vs B
python3 - "$OUT" <<'PY' | tee "$OUT/determinism_report.txt"
import sys, pathlib, hashlib, subprocess, re

out = pathlib.Path(sys.argv[1])
A, B = out / "run_A", out / "run_B"

def norm_tscn(txt):
    # Normalize random 5-char sub_resource suffixes and unique_id integers by first appearance
    id_map = {}
    def sub_id(m):
        k = m.group(0)
        if k not in id_map:
            id_map[k] = f"{m.group(1)}_ID{len(id_map)}"
        return id_map[k]
    txt = re.sub(r'([A-Za-z0-9]+)_([a-z0-9]{5})\b', sub_id, txt)
    uid_map = {}
    def sub_uid(m):
        k = m.group(1)
        if k not in uid_map:
            uid_map[k] = str(len(uid_map) + 1)
        return f"unique_id={uid_map[k]}"
    txt = re.sub(r'unique_id=(\d+)', sub_uid, txt)
    return txt

print("================ DETERMINISM REPORT (A vs B) ================")

# 1. GDScript
gd_files = sorted((A / "gd").glob("*.out"))
by_cat = {}
for fa in gd_files:
    fb = B / "gd" / fa.name
    cat = "__".join(fa.name.split("__")[:2])
    ta, tb = fa.read_text(errors="replace"), fb.read_text(errors="replace")
    st = by_cat.setdefault(cat, [0, 0, 0])
    st[0] += 1
    if "RC=0" in ta: st[1] += 1
    if ta == tb: st[2] += 1
tot = sum(v[0] for v in by_cat.values())
tot_ok = sum(v[1] for v in by_cat.values())
tot_eq = sum(v[2] for v in by_cat.values())
print(f"[GDScript]  {tot_eq}/{tot} byte-identical (RC=0 on {tot_ok}/{tot})")
for cat, (n, ok, eq) in sorted(by_cat.items()):
    print(f"   {cat:28s} eq={eq:3d}/{n:3d}  rc0={ok:3d}/{n:3d}")

# 2. Physics
for eng in ["sim_godot3d", "sim_jolt3d"]:
    fa, fb = A / eng / "stdout.txt", B / eng / "stdout.txt"
    eq = fa.read_bytes() == fb.read_bytes()
    ta = A / eng / "scene.tscn"
    tb = B / eng / "scene.tscn"
    tscn_norm_eq = ta.exists() and tb.exists() and (norm_tscn(ta.read_text()) == norm_tscn(tb.read_text()))
    print(f"[{eng:11s}] stdout={'BYTE-IDENTICAL' if eq else 'DIFFERS'}  tscn_norm={'IDENTICAL' if tscn_norm_eq else 'DIFFERS'}")

# 3. Movies (GL3 and Vulkan)
for tag in ["movie_gl", "movie_vk"]:
    pngs = sorted((A / tag).glob("frame*.png"))
    beq = peq = 0
    aes = []
    for fa in pngs:
        fb = B / tag / fa.name
        if not fb.exists(): continue
        if fa.read_bytes() == fb.read_bytes():
            beq += 1; peq += 1
        else:
            r = subprocess.run(["compare", "-metric", "AE", str(fa), str(fb), "null:"], capture_output=True, text=True)
            ae = r.stderr.strip()
            aes.append(f"{fa.name}:{ae}")
            if ae == "0": peq += 1
    wa, wb = A / tag / "frame.wav", B / tag / "frame.wav"
    weq = wa.exists() and wb.exists() and wa.read_bytes() == wb.read_bytes()
    rc_line = [l for l in (A / tag / "stdout.txt").read_text(errors="replace").splitlines() if l.startswith("RC=")]
    print(f"[{tag:11s}] frames={len(pngs)} byte_eq={beq} px_eq={peq} wav={'BYTE-EQ' if weq else ('DIFF' if wa.exists() else 'MISSING')} {rc_line}")
    if aes:
        print(f"   AE diffs: {aes[:5]}")

# 4. Pack & Doctool
pa, pb = A / "pack" / "out.pck", B / "pack" / "out.pck"
print(f"[export-pack] {'BYTE-IDENTICAL' if (pa.exists() and pb.exists() and pa.read_bytes() == pb.read_bytes()) else 'DIFFERS/MISSING'} (A={pa.stat().st_size if pa.exists() else 0}B, B={pb.stat().st_size if pb.exists() else 0}B)")
xmls = sorted((A / "doc").rglob("*.xml"))
xeq = sum(1 for fa in xmls if (B / "doc" / fa.relative_to(A / "doc")).exists() and fa.read_bytes() == (B / "doc" / fa.relative_to(A / "doc")).read_bytes())
print(f"[doctool]     {xeq}/{len(xmls)} XML files byte-identical")

# 5. Harvest cases A vs B
import json as _json
h_a = sorted((A / "harvest").glob("c_*.json")) if (A / "harvest").is_dir() else []
h_eq = 0; h_diffs = []; h_nz = []
for fa in h_a:
    fb = B / "harvest" / fa.name
    if not fb.exists(): continue
    da, db = _json.loads(fa.read_text()), _json.loads(fb.read_text())
    if da["rc"] != 0 and "bad_option" not in da["id"] and "syntax_error" not in da["id"] and "malformed" not in da["id"]:
        h_nz.append(f"{da['id']}(rc={da['rc']},err={da['err'][:120]!r})")
    if da["mode"].startswith("movie_") or da["mode"] == "editor_gui":
        same = (da["rc"] == db["rc"]) and (da["files"] == db["files"]) and bool(da["files"])
    else:
        same = (da["rc"] == db["rc"]) and (da["out"] == db["out"]) and (da["err"] == db["err"]) and (da["files"] == db["files"])
    if same: h_eq += 1
    else: h_diffs.append(f"{da['id']}(rcA={da['rc']},rcB={db['rc']},fA={list(da['files'].keys())},fB={list(db['files'].keys())})")
if h_a:
    print(f"[harvest-{len(h_a)}]  {h_eq}/{len(h_a)} byte-identical")
    if h_diffs:
        print("   diffs:", h_diffs[:20])
    if h_nz:
        print("   nonzero_rc:", h_nz[:20])
PY

echo "=== 3. EDITOR GUI PROBE (opengl3) ==="
bash "$PROBES/gui_probe.sh" "$OUT/gui_gl" /opt/godot/bin/godot 2 > "$OUT/gui_gl.txt" 2>&1

# Also test editor GUI with vulkan (lavapipe)
echo "=== 3B. EDITOR GUI PROBE (vulkan lavapipe) ==="
sed 's/--rendering-driver opengl3/--rendering-driver vulkan/g; s/gl_compatibility/forward_plus/g' \
  "$PROBES/gui_probe.sh" > /tmp/gui_vk.sh
LP_NUM_THREADS=1 VK_LOADER_DRIVERS_SELECT='*lvp*' bash /tmp/gui_vk.sh "$OUT/gui_vk" /opt/godot/bin/godot 2 > "$OUT/gui_vk.txt" 2>&1

# 4. Coverage run (PROFILE=ON)
if [ -x /opt/godot-cov/bin/godot ]; then
  echo "=== 4. COVERAGE RUN ==="
  find /b/cov -name '*.gcda' -delete
  t0=$(date +%s)
  # GCC 14 uses fcntl locking on .gcda files; 4 workers cuts coverage runtime ~4x
  run_suite_once "$OUT/run_cov" /opt/godot-cov/bin/godot 4
  bash "$PROBES/gui_probe.sh" "$OUT/gui_cov" /opt/godot-cov/bin/godot 1 > "$OUT/gui_cov.txt" 2>&1
  bash "$PROBES/editor_cov_probe.sh" "$OUT/ed_cov" /opt/godot-cov/bin/godot > "$OUT/ed_cov.txt" 2>&1
  echo "COV_RUN_SECONDS=$(( $(date +%s) - t0 ))" >> "$OUT/host_info.txt"

  echo "=== 4B. GCOVR REPORT ==="
  cd /b/cov
  gcovr -j 8 -r /b/cov \
    --filter '^(core|servers|scene|editor|main|modules|drivers|platform)/' \
    --exclude 'thirdparty/.*' --exclude 'tests/.*' --exclude '.*\.gen\..*' \
    --exclude-unreachable-branches --exclude-throw-branches \
    --gcov-ignore-errors=all --gcov-ignore-parse-errors=all \
    --json-summary "$OUT/cov_summary.json" \
    --txt "$OUT/cov_txt.txt" 2> "$OUT/gcovr.err" || true

  python3 - "$OUT/cov_summary.json" <<'PY' | tee "$OUT/cov_by_dir.txt"
import sys, json
p = sys.argv[1]
try:
    d = json.load(open(p))
except Exception as e:
    print("Failed to load cov_summary.json:", e)
    sys.exit(0)
print(f"OVERALL FIRST-PARTY: lines={d.get('line_covered',0):,}/{d.get('line_total',0):,} ({d.get('line_percent',0):.1f}%)  funcs={d.get('function_covered',0):,}/{d.get('function_total',0):,} ({d.get('function_percent',0):.1f}%)")
buckets = {}
for f in d.get("files", []):
    fn = f["filename"]
    parts = fn.split("/")
    key = parts[0]
    if key == "modules" and len(parts) > 1:
        key = f"modules/{parts[1]}"
    elif key == "drivers" and len(parts) > 1:
        key = f"drivers/{parts[1]}"
    b = buckets.setdefault(key, [0, 0, 0, 0])
    b[0] += f.get("line_covered", 0)
    b[1] += f.get("line_total", 0)
    b[2] += f.get("function_covered", 0)
    b[3] += f.get("function_total", 0)
for k, (lc, lt, fc, ft) in sorted(buckets.items(), key=lambda kv: -kv[1][1]):
    lp = 100.0 * lc / lt if lt else 0.0
    fp = 100.0 * fc / ft if ft else 0.0
    print(f"  {k:28s} lines={lc:7,}/{lt:7,} ({lp:5.1f}%)  funcs={fc:6,}/{ft:6,} ({fp:5.1f}%)")
PY
fi

# Clean bulky intermediates before artifact collection (keep reports, logs, sample PNGs)
rm -rf "$OUT/run_A/doc" "$OUT/run_B/doc" "$OUT/run_cov" "$OUT/projects" "$OUT/gui_cov"
cat "$OUT/host_info.txt" "$OUT/lockdown_locked.txt" "$OUT/determinism_report.txt" "$OUT/gui_gl.txt" "$OUT/gui_vk.txt" "$OUT/cov_by_dir.txt" 2>/dev/null || true
python3 -c 'import json; open("/out/summary.json","w").write(json.dumps({"done": True}))'
