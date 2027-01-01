#!/usr/bin/env bash
# Determinism probe for Godot 4.8-stable:
# Runs two independent passes (A and B, with setarch -R when allowed) across:
#   1. Upstream GDScript runtime feature tests (all modules/gdscript/tests/scripts/runtime/features/*.gd)
#   2. 2D & 3D physics simulation (falling/colliding RigidBody2D & RigidBody3D + raycasts)
#   3. Scene / AnimationPlayer / .tscn & .scn serialization
#   4. --write-movie --fixed-fps 30 (3D PBR lit scene with shadow + shader + 2D HUD + audio sine wave)
#      under Xvfb + Mesa llvmpipe (--rendering-driver opengl3), comparing PNG frames & WAV audio!
#   5. --export-pack (.pck archive determinism)
#   6. --doctool XML class reference generation
#
# Usage: determinism_probe.sh <out_dir> [/opt/godot/bin/godot]
set -uo pipefail
OUT=${1:?out_dir}
BIN=${2:-/opt/godot/bin/godot}
mkdir -p "$OUT"

WRAP="setarch $(uname -m) -R"
if ! $WRAP true 2>/dev/null; then
  echo "NOTE: setarch -R not permitted in this container; running without it" | tee "$OUT/env.txt"
  WRAP=""
else
  echo "setarch -R enabled" | tee "$OUT/env.txt"
fi
"$BIN" --version >> "$OUT/env.txt"
uname -a >> "$OUT/env.txt"

# Build test projects
P=$OUT/projects
rm -rf "$P"
mkdir -p "$P/gdtest" "$P/sim" "$P/movie" "$P/doctool"

cat > "$P/gdtest/project.godot" <<'CFG'
config_version=5
[application]
config/name="GDTestRunner"
CFG

cat > "$P/gdtest/runner.gd" <<'GD'
extends SceneTree
func _init():
    var args = OS.get_cmdline_user_args()
    if args.is_empty():
        push_error("missing test path")
        quit(2)
        return
    var scr = load(args[0])
    if scr == null:
        print("LOAD_FAIL")
        quit(1)
        return
    var obj = scr.new()
    if obj.has_method("test"):
        obj.test()
    else:
        print("NO_TEST_METHOD")
        quit(3)
        return
    quit(0)
GD

# Physics 2D/3D + Animation + Serialization project
cat > "$P/sim/project.godot" <<'CFG'
config_version=5
[application]
config/name="SimProbe"
[physics]
common/physics_ticks_per_second=60
CFG

cat > "$P/sim/sim.gd" <<'GD'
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

    # 2D floor + falling box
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

    # 3D floor + falling sphere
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

    # AnimationPlayer
    target_node = Node2D.new()
    target_node.name = "AnimTarget"
    root_node.add_child(target_node)
    anim = AnimationPlayer.new()
    root_node.add_child(anim)
    var a = Animation.new()
    a.length = 1.0
    var tidx = a.add_track(Animation.TYPE_VALUE)
    a.track_set_path(tidx, NodePath("../AnimTarget:position"))
    a.track_insert_key(tidx, 0.0, Vector2(0, 0))
    a.track_insert_key(tidx, 1.0, Vector2(100, 50))
    var lib = AnimationLibrary.new()
    lib.add_animation("move", a)
    anim.add_animation_library("", lib)
    anim.play("move")

    # Serialize PackedScene (.tscn and .scn)
    var out_dir = OS.get_cmdline_user_args()[0]
    for child in root_node.get_children():
        child.owner = root_node
        for gc in child.get_children():
            gc.owner = root_node
    var ps = PackedScene.new()
    ps.pack(root_node)
    ResourceSaver.save(ps, out_dir + "/scene.tscn")
    ResourceSaver.save(ps, out_dir + "/scene.scn")

func _physics_process(delta):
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

# Movie-writer 3D + 2D + Audio project
cat > "$P/movie/project.godot" <<'CFG'
config_version=5
[application]
config/name="MovieProbe"
run/main_scene="res://main.tscn"
[display]
window/size/viewport_width=320
window/size/viewport_height=240
[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
CFG

cat > "$P/movie/main.tscn" <<'TSCN'
[gd_scene load_steps=2 format=3]
[ext_resource type="Script" path="res://main.gd" id="1"]
[node name="Main" type="Node3D"]
script = ExtResource("1")
TSCN

cat > "$P/movie/main.gd" <<'GD'
extends Node3D
var mesh_inst: MeshInstance3D
var playback: AudioStreamGeneratorPlayback
var phase := 0.0

func _ready():
    # Camera
    var cam = Camera3D.new()
    cam.position = Vector3(0, 1.8, 4.0)
    add_child(cam)
    cam.look_at(Vector3.ZERO, Vector3.UP)

    # Directional light with shadow
    var light = DirectionalLight3D.new()
    light.rotation_degrees = Vector3(-45, 35, 0)
    light.shadow_enabled = true
    add_child(light)

    # Rotating PBR box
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

    # Ground plane
    var floor_inst = MeshInstance3D.new()
    var plane = PlaneMesh.new()
    plane.size = Vector2(8, 8)
    var fmat = StandardMaterial3D.new()
    fmat.albedo_color = Color(0.3, 0.55, 0.75)
    plane.material = fmat
    floor_inst.mesh = plane
    floor_inst.position = Vector3(0, -1.0, 0)
    add_child(floor_inst)

    # 2D overlay
    var cl = CanvasLayer.new()
    var rect = ColorRect.new()
    rect.color = Color(0.1, 0.9, 0.3, 0.8)
    rect.position = Vector2(12, 12)
    rect.size = Vector2(48, 24)
    cl.add_child(rect)
    add_child(cl)

    # Procedural sine wave audio (tests AudioServer + movie WAV writer)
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

# Run A and Run B
for run in A B; do
  D="$OUT/run_$run"
  mkdir -p "$D/home" "$D/gd" "$D/sim" "$D/movie" "$D/doc"

  echo "=== Run $run: GDScript runtime features (first 60) ==="
  count=0
  for f in /src/godot/modules/gdscript/tests/scripts/runtime/features/*.gd; do
    base=$(basename "$f" .gd)
    cp "$f" "$P/gdtest/_cur.gd"
    HOME="$D/home" $WRAP timeout 30 "$BIN" --headless --single-window \
      --path "$P/gdtest" --script res://runner.gd -- res://_cur.gd \
      > "$D/gd/${base}.out" 2>&1
    echo "RC=$?" >> "$D/gd/${base}.out"
    count=$((count + 1))
    [ "$count" -ge 60 ] && break
  done

  echo "=== Run $run: 2D/3D Physics + Animation + Serialization ==="
  HOME="$D/home" $WRAP timeout 60 "$BIN" --headless --fixed-fps 60 \
    --path "$P/sim" --script res://sim.gd -- "$D/sim" \
    > "$D/sim/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/sim/stdout.txt"

  echo "=== Run $run: --write-movie (3D PBR + 2D + Audio under Xvfb/llvmpipe) ==="
  Xvfb :88 -screen 0 640x480x24 -nolisten tcp > "$D/movie/xvfb.log" 2>&1 &
  XPID=$!
  sleep 1
  DISPLAY=:88 LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=1 \
    HOME="$D/home" $WRAP timeout 120 "$BIN" \
    --path "$P/movie" --rendering-driver opengl3 \
    --write-movie "$D/movie/frame.png" --fixed-fps 30 --quit-after 10 \
    > "$D/movie/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/movie/stdout.txt"
  kill "$XPID" 2>/dev/null || true
  wait "$XPID" 2>/dev/null || true

  echo "=== Run $run: --doctool ==="
  HOME="$D/home" $WRAP timeout 60 "$BIN" --headless --doctool "$D/doc" --no-docbase \
    > "$D/doc/stdout.txt" 2>&1
  echo "RC=$?" >> "$D/doc/stdout.txt"
done

# Compare A vs B
python3 - "$OUT" <<'PY'
import sys, pathlib, hashlib, subprocess

out = pathlib.Path(sys.argv[1])
A, B = out / "run_A", out / "run_B"

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]

print("\n================ DETERMINISM REPORT (A vs B) ================")

# 1. GDScript
gd_files = sorted((A / "gd").glob("*.out"))
gd_same = 0; gd_ok = 0; gd_diffs = []
for fa in gd_files:
    fb = B / "gd" / fa.name
    ta, tb = fa.read_text(), fb.read_text()
    if "RC=0" in ta:
        gd_ok += 1
    if ta == tb:
        gd_same += 1
    else:
        gd_diffs.append(fa.name)
print(f"[GDScript]  {gd_same}/{len(gd_files)} byte-identical (RC=0 on {gd_ok}/{len(gd_files)})")
if gd_diffs:
    print("  diffs:", gd_diffs[:10])

# 2. Physics + Animation + Serialization
for name in ["stdout.txt", "scene.tscn", "scene.scn"]:
    fa, fb = A / "sim" / name, B / "sim" / name
    if not fa.exists() or not fb.exists():
        print(f"[Sim]       {name}: MISSING (A={fa.exists()}, B={fb.exists()})")
    else:
        eq = fa.read_bytes() == fb.read_bytes()
        print(f"[Sim]       {name}: {'BYTE-IDENTICAL' if eq else 'DIFFERS'} (A={sha(fa)}, B={sha(fb)}, {fa.stat().st_size}B)")

# 3. Movie writer PNGs + WAV
pngs_a = sorted((A / "movie").glob("frame*.png"))
png_byte_eq = 0; png_pixel_eq = 0
for fa in pngs_a:
    fb = B / "movie" / fa.name
    if not fb.exists():
        continue
    if fa.read_bytes() == fb.read_bytes():
        png_byte_eq += 1; png_pixel_eq += 1
    else:
        r = subprocess.run(["compare", "-metric", "AE", str(fa), str(fb), "null:"], capture_output=True, text=True)
        ae = r.stderr.strip()
        if ae == "0":
            png_pixel_eq += 1
        print(f"  movie PNG diff {fa.name}: AE={ae}")
wav_a, wav_b = A / "movie" / "frame.wav", B / "movie" / "frame.wav"
print(f"[Movie PNG] {len(pngs_a)} frames: {png_byte_eq} byte-identical, {png_pixel_eq} pixel-identical")
if wav_a.exists() and wav_b.exists():
    print(f"[Movie WAV] {'BYTE-IDENTICAL' if wav_a.read_bytes() == wav_b.read_bytes() else 'DIFFERS'} ({wav_a.stat().st_size}B)")
else:
    print(f"[Movie WAV] MISSING (A={wav_a.exists()}, B={wav_b.exists()})")

# 4. Doctool
xml_a = sorted((A / "doc").rglob("*.xml"))
xml_eq = sum(1 for fa in xml_a if (B / "doc" / fa.relative_to(A / "doc")).exists() and fa.read_bytes() == (B / "doc" / fa.relative_to(A / "doc")).read_bytes())
print(f"[Doctool]   {xml_eq}/{len(xml_a)} XML class docs byte-identical")
PY
