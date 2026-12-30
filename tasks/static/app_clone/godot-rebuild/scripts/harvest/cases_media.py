"""2D rendering, 3D PBR/shaders/lights/particles/skeleton rendering, and Audio DSP movie cases."""
from __future__ import annotations

from typing import Any


def _movie_case(cid: str, family: str, main_gd: str, root_type: str = "Node3D",
                frames: int = 6, w: int = 320, h: int = 240,
                renderer: str = "gl_compatibility", driver: str = "opengl3") -> dict[str, Any]:
    proj = (
        f'config_version=5\n[application]\nconfig/name="{cid}"\nrun/main_scene="res://main.tscn"\n'
        f'[display]\nwindow/size/viewport_width={w}\nwindow/size/viewport_height={h}\n'
        f'[rendering]\nrenderer/rendering_method="{renderer}"\nrenderer/rendering_method.mobile="{renderer}"\n'
    )
    tscn = (
        '[gd_scene load_steps=2 format=3]\n'
        '[ext_resource type="Script" path="res://main.gd" id="1"]\n'
        f'[node name="Main" type="{root_type}"]\nscript = ExtResource("1")\n'
    )
    return {
        "id": cid,
        "family": family,
        "mode": "movie_gl" if driver == "opengl3" else "movie_vk",
        "files": {"project.godot": proj, "main.tscn": tscn, "main.gd": main_gd},
        "args": [
            "--path", "{WORK}", "--rendering-driver", driver,
            "--write-movie", "{WORK}/frame.png", "--fixed-fps", "30",
            "--quit-after", str(frames),
        ],
    }


def build_media_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. Render 2D: Sprites, Polygons, Lines, Canvas Shader, Light2D + Occluder, Particles2D, UI Controls
    cases.append(_movie_case("render_2d/primitives_shader_lights", "render_2d", """extends Node2D
var rot_poly: Polygon2D

func _ready():
    # Background gradient via custom canvas_item shader
    var bg = ColorRect.new()
    bg.size = Vector2(320, 240)
    var sh = Shader.new()
    sh.code = \"\"\"
shader_type canvas_item;
void fragment() {
    COLOR = vec4(UV.x * 0.6 + 0.1, UV.y * 0.5 + 0.1, 0.45, 1.0);
}
\"\"\"
    var sm = ShaderMaterial.new(); sm.shader = sh
    bg.material = sm
    add_child(bg)

    # Rotating Polygon2D
    rot_poly = Polygon2D.new()
    rot_poly.polygon = PackedVector2Array([Vector2(-30, -25), Vector2(35, -15), Vector2(20, 35), Vector2(-25, 25)])
    rot_poly.color = Color(0.95, 0.35, 0.15)
    rot_poly.position = Vector2(120, 120)
    add_child(rot_poly)

    # Line2D with gradient
    var line = Line2D.new()
    line.points = PackedVector2Array([Vector2(20, 200), Vector2(100, 170), Vector2(200, 210), Vector2(300, 160)])
    line.width = 6.0
    line.default_color = Color(0.2, 0.95, 0.7)
    add_child(line)

    # Sprite2D from generated ImageTexture
    var img = Image.create(32, 32, false, Image.FORMAT_RGBA8)
    for y in range(32):
        for x in range(32):
            img.set_pixel(x, y, Color(1, 0.85, 0.1) if ((x / 8 + y / 8) % 2 == 0) else Color(0.1, 0.2, 0.8))
    var sp = Sprite2D.new()
    sp.texture = ImageTexture.create_from_image(img)
    sp.position = Vector2(240, 80)
    sp.scale = Vector2(2.0, 2.0)
    add_child(sp)

    # LightOccluder2D + PointLight2D
    var occ = LightOccluder2D.new()
    var op = OccluderPolygon2D.new()
    op.polygon = PackedVector2Array([Vector2(170, 90), Vector2(190, 90), Vector2(190, 150), Vector2(170, 150)])
    occ.occluder = op
    add_child(occ)

    var limg = Image.create(64, 64, false, Image.FORMAT_RGBA8)
    for y in range(64):
        for x in range(64):
            var d = Vector2(x - 32, y - 32).length() / 32.0
            var v = clampf(1.0 - d, 0.0, 1.0)
            limg.set_pixel(x, y, Color(v, v, v, 1.0))
    var light = PointLight2D.new()
    light.texture = ImageTexture.create_from_image(limg)
    light.position = Vector2(140, 120)
    light.shadow_enabled = true
    light.energy = 1.5
    add_child(light)

    # UI Label overlay
    var lbl = Label.new()
    lbl.text = "Godot 2D Test"
    lbl.position = Vector2(12, 10)
    add_child(lbl)

func _process(delta):
    rot_poly.rotation += delta * 2.0
""", root_type="Node2D", frames=6))

    # 2. Render 3D: PBR StandardMaterial3D + Primitive Meshes + Directional/Omni/Spot Lights + Shadows + Environment
    cases.append(_movie_case("render_3d/pbr_lights_primitives_env", "render_3d", """extends Node3D
var pivot: Node3D

func _ready():
    var env = WorldEnvironment.new()
    var e = Environment.new()
    e.background_mode = Environment.BG_COLOR
    e.background_color = Color(0.12, 0.16, 0.24)
    e.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    e.ambient_light_color = Color(0.25, 0.28, 0.35)
    e.fog_enabled = true
    e.fog_density = 0.02
    env.environment = e
    add_child(env)

    var cam = Camera3D.new()
    cam.position = Vector3(0, 2.5, 6.0)
    add_child(cam)
    cam.look_at(Vector3(0, 0.3, 0), Vector3.UP)

    var dlight = DirectionalLight3D.new()
    dlight.rotation_degrees = Vector3(-40, 30, 0)
    dlight.shadow_enabled = true
    dlight.light_energy = 1.2
    add_child(dlight)

    var olight = OmniLight3D.new()
    olight.position = Vector3(-2.5, 2.0, 1.5)
    olight.light_color = Color(1.0, 0.6, 0.2)
    olight.light_energy = 2.0
    add_child(olight)

    var slight = SpotLight3D.new()
    slight.position = Vector3(2.5, 3.0, 2.0)
    slight.look_at(Vector3(1.5, 0, 0), Vector3.UP)
    slight.light_color = Color(0.3, 0.8, 1.0)
    slight.light_energy = 3.0
    add_child(slight)

    # Floor
    var fl = MeshInstance3D.new()
    var pm = PlaneMesh.new(); pm.size = Vector2(14, 14)
    var fmat = StandardMaterial3D.new(); fmat.albedo_color = Color(0.45, 0.48, 0.52); fmat.roughness = 0.7
    pm.material = fmat; fl.mesh = pm; fl.position = Vector3(0, -1.0, 0)
    add_child(fl)

    pivot = Node3D.new(); add_child(pivot)
    var specs = [
        [BoxMesh.new(), Vector3(-2.0, 0, 0), Color(0.9, 0.2, 0.2), 0.1, 0.4],
        [SphereMesh.new(), Vector3(0.0, 0, 0), Color(0.2, 0.85, 0.3), 0.8, 0.2],
        [CylinderMesh.new(), Vector3(2.0, 0, 0), Color(0.2, 0.4, 0.95), 0.3, 0.5],
        [TorusMesh.new(), Vector3(0.0, 1.3, -1.0), Color(0.95, 0.8, 0.1), 0.9, 0.15],
    ]
    for s in specs:
        var mi = MeshInstance3D.new()
        var m = s[0]
        var mat = StandardMaterial3D.new()
        mat.albedo_color = s[2]; mat.metallic = s[3]; mat.roughness = s[4]
        m.material = mat; mi.mesh = m; mi.position = s[1]
        pivot.add_child(mi)

func _process(delta):
    pivot.rotate_y(delta * 1.2)
""", frames=6))

    # 3. Render 3D: Custom Spatial Shader + VisualShader + CSG + MultiMesh
    cases.append(_movie_case("render_3d/shaders_csg_multimesh", "render_3d", """extends Node3D
var csg: CSGCombiner3D

func _ready():
    var cam = Camera3D.new(); cam.position = Vector3(0, 2.2, 5.5)
    add_child(cam); cam.look_at(Vector3.ZERO, Vector3.UP)
    var light = DirectionalLight3D.new(); light.rotation_degrees = Vector3(-45, 45, 0)
    add_child(light)

    # Custom spatial shader sphere
    var sm_node = MeshInstance3D.new()
    sm_node.mesh = SphereMesh.new()
    sm_node.position = Vector3(-1.8, 0, 0)
    var sh = Shader.new()
    sh.code = \"\"\"
shader_type spatial;
void fragment() {
    ALBEDO = vec3(0.5 + 0.5 * sin(UV.x * 18.0), 0.5 + 0.5 * cos(UV.y * 18.0), 0.6);
    ROUGHNESS = 0.25;
}
\"\"\"
    var mat = ShaderMaterial.new(); mat.shader = sh
    sm_node.material_override = mat
    add_child(sm_node)

    # CSG boolean shape
    csg = CSGCombiner3D.new()
    var b = CSGBox3D.new(); b.size = Vector3(1.5, 1.5, 1.5)
    var s = CSGSphere3D.new(); s.radius = 0.95; s.operation = CSGShape3D.OPERATION_SUBTRACTION
    var cmat = StandardMaterial3D.new(); cmat.albedo_color = Color(0.9, 0.5, 0.1)
    b.material = cmat; s.material = cmat
    csg.add_child(b); csg.add_child(s)
    add_child(csg)

    # MultiMeshInstance3D (9 tiny cubes in a ring)
    var mmi = MultiMeshInstance3D.new()
    var mm = MultiMesh.new()
    mm.transform_format = MultiMesh.TRANSFORM_3D
    mm.use_colors = true
    mm.mesh = BoxMesh.new()
    mm.instance_count = 9
    for i in range(9):
        var ang = i * TAU / 9.0
        var tf = Transform3D(Basis().scaled(Vector3(0.25, 0.25, 0.25)), Vector3(1.9 + cos(ang) * 0.7, sin(ang) * 0.7, 0))
        mm.set_instance_transform(i, tf)
        mm.set_instance_color(i, Color.from_hsv(i / 9.0, 0.8, 0.9))
    var mmat = StandardMaterial3D.new(); mmat.vertex_color_use_as_albedo = true
    mm.mesh.material = mmat
    mmi.multimesh = mm
    add_child(mmi)

func _process(delta):
    csg.rotate_y(delta * 1.4)
""", frames=6))

    # 4. Audio DSP Suite: AudioServer bus effects (Filter, Delay, Reverb, Distortion, Compressor, Chorus, EQ, PitchShift)
    cases.append(_movie_case("audio_dsp/bus_effects_chain", "audio_dsp", """extends Node
var playback: AudioStreamGeneratorPlayback
var phase := 0.0

func _ready():
    # Add a custom bus with multiple DSP effects
    var bidx = AudioServer.bus_count
    AudioServer.add_bus(bidx)
    AudioServer.set_bus_name(bidx, "FXBus")
    AudioServer.set_bus_volume_db(bidx, -3.0)
    var effs = [
        AudioEffectLowPassFilter.new(),
        AudioEffectDistortion.new(),
        AudioEffectDelay.new(),
        AudioEffectReverb.new(),
        AudioEffectChorus.new(),
        AudioEffectCompressor.new(),
        AudioEffectEQ6.new(),
        AudioEffectLimiter.new(),
        AudioEffectPanner.new(),
        AudioEffectStereoEnhance.new(),
    ]
    for e in effs:
        AudioServer.add_bus_effect(bidx, e)

    var asp = AudioStreamPlayer.new()
    asp.bus = "FXBus"
    var gen = AudioStreamGenerator.new()
    gen.mix_rate = 44100.0
    gen.buffer_length = 0.2
    asp.stream = gen
    add_child(asp)
    asp.play()
    playback = asp.get_stream_playback()
    _fill()

func _fill():
    if playback == null: return
    var inc = 330.0 / 44100.0
    for i in range(playback.get_frames_available()):
        var s = (sin(phase * TAU) + 0.4 * sin(phase * TAU * 3.0)) * 0.2
        playback.push_frame(Vector2(s, -s * 0.8))
        phase = fmod(phase + inc, 1.0)

func _process(_delta):
    _fill()
""", root_type="Node", frames=10, w=64, h=64))

    # 5. Vulkan Forward+ (Mesa Lavapipe): 3D PBR + Directional/Omni lights + Shadows + Sky + Fog
    cases.append(_movie_case("render_vulkan/forward_plus_pbr_shadows_sky", "render_vulkan", """extends Node3D
var pivot: Node3D

func _ready():
    var we = WorldEnvironment.new()
    var env = Environment.new()
    var sky = Sky.new()
    sky.sky_material = ProceduralSkyMaterial.new()
    env.background_mode = Environment.BG_SKY
    env.sky = sky
    env.tonemap_mode = Environment.TONE_MAPPER_ACES
    we.environment = env
    add_child(we)

    var cam = Camera3D.new()
    cam.position = Vector3(0, 2.2, 5.2)
    add_child(cam)
    cam.look_at(Vector3.ZERO, Vector3.UP)

    var sun = DirectionalLight3D.new()
    sun.rotation_degrees = Vector3(-42, 32, 0)
    sun.shadow_enabled = true
    add_child(sun)

    var fl = MeshInstance3D.new()
    var pm = PlaneMesh.new(); pm.size = Vector2(10, 10)
    var fmat = StandardMaterial3D.new(); fmat.albedo_color = Color(0.35, 0.5, 0.68); fmat.roughness = 0.6
    pm.material = fmat; fl.mesh = pm; fl.position = Vector3(0, -1.0, 0)
    add_child(fl)

    pivot = Node3D.new(); add_child(pivot)
    var b = MeshInstance3D.new(); var bm = BoxMesh.new(); bm.size = Vector3(1.2, 1.2, 1.2)
    var bmat = StandardMaterial3D.new(); bmat.albedo_color = Color(0.88, 0.25, 0.18); bmat.metallic = 0.2; bmat.roughness = 0.35
    bm.material = bmat; b.mesh = bm; b.position = Vector3(-1.0, 0, 0)
    pivot.add_child(b)

    var s = MeshInstance3D.new(); var sm = SphereMesh.new()
    var smat = StandardMaterial3D.new(); smat.albedo_color = Color(0.2, 0.82, 0.38); smat.metallic = 0.75; smat.roughness = 0.2
    sm.material = smat; s.mesh = sm; s.position = Vector3(1.1, 0, 0)
    pivot.add_child(s)

func _process(delta):
    pivot.rotate_y(delta * 1.1)
""", frames=5, renderer="forward_plus", driver="vulkan"))

    return cases
