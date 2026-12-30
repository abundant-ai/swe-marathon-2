"""Extra deep-coverage cases across serialization, TextServer, joints, skeletons, VisualShader, particles, audio WAV, and UI visuals."""
from __future__ import annotations

from typing import Any

from cases_core import BASE_PROJECT, _gd_case
from cases_media import _movie_case


def build_extra_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. Variant binary/text serialization + StreamPeerBuffer + PackedDataContainer
    cases.append(_gd_case("core_io/variant_stream_resource_roundtrip", "core_io_formats", """extends SceneTree
func _init():
    # var_to_bytes / bytes_to_var / var_to_str / str_to_var
    var data = {
        "i": -123456789, "f": 3.14159265, "s": "godot-4.8",
        "v2": Vector2(1.5, -2.5), "v3": Vector3(1, 2, 3), "v4": Vector4(4, 3, 2, 1),
        "c": Color(0.2, 0.4, 0.6, 0.8), "arr": PackedInt32Array([10, 20, 30, 40]),
        "mat": Transform3D(Basis.IDENTITY.rotated(Vector3.UP, 0.5), Vector3(1, 2, 3)),
    }
    var bytes = var_to_bytes(data)
    var dec = bytes_to_var(bytes)
    print("v2b:", bytes.size(), dec["i"], dec["s"], dec["arr"])
    var txt = var_to_str(data)
    var dec2 = str_to_var(txt)
    print("v2s:", dec2["v3"], dec2["c"])
    # StreamPeerBuffer
    var sp = StreamPeerBuffer.new()
    sp.put_8(-7); sp.put_u16(65000); sp.put_32(-999999); sp.put_float(2.5); sp.put_double(1.25); sp.put_utf8_string("stream_ok")
    sp.seek(0)
    print("spb:", sp.get_8(), sp.get_u16(), sp.get_32(), sp.get_float(), sp.get_double(), sp.get_utf8_string())
    # ResourceSaver / ResourceLoader .tres + .res round-trip on nested Gradient + Curve + StandardMaterial3D
    var grad = Gradient.new()
    grad.add_point(0.5, Color(0.1, 0.8, 0.2))
    var gtex = GradientTexture2D.new()
    gtex.gradient = grad; gtex.width = 16; gtex.height = 16
    var mat = StandardMaterial3D.new()
    mat.albedo_texture = gtex; mat.roughness = 0.35; mat.metallic = 0.75
    ResourceSaver.save(mat, "res://mat.tres")
    ResourceSaver.save(mat, "user://mat.res")
    var m1 = ResourceLoader.load("res://mat.tres")
    var m2 = ResourceLoader.load("user://mat.res")
    print("res_rt:", snappedf(m1.roughness, 0.001), snappedf(m2.metallic, 0.001), m1.albedo_texture.width, m2.albedo_texture.gradient.get_point_count())
    quit(0)
"""))

    # 2. TextServer shaping, TextLine, TextParagraph, BiDi & Font
    cases.append({**_gd_case("gui/textserver_shaping_paragraph", "gui_controls", """extends SceneTree
func _init():
    var ts = TextServerManager.get_primary_interface()
    print("ts_name:", ts.get_name(), "features:", ts.has_feature(TextServer.FEATURE_SIMPLE_LAYOUT))
    var font = ThemeDB.fallback_font
    var tl = TextLine.new()
    tl.add_string("Hello Godot 4.8 Text Shaping!", font, 16)
    print("tl_size:", tl.get_size().snapped(Vector2(0.1, 0.1)), "ascent:", snappedf(tl.get_line_ascent(), 0.1))
    var tp = TextParagraph.new()
    tp.width = 120.0
    tp.add_string("The quick brown fox jumps over the lazy dog in Godot Engine.", font, 14)
    var lc = tp.get_line_count()
    print("tp_wrap_ok:", lc >= 3 and lc <= 6, "tp_sz:", tp.get_size().snapped(Vector2(0.1, 0.1)))
    quit(0)
"""), "rel_tol": 0.15, "abs_tol": 4.0})

    # 3. Physics 2D Joints + All Shapes + Space Queries
    cases.append(_gd_case("physics_2d/joints_shapes_space_query", "physics_2d", """extends SceneTree
var ticks := 0
var b1: RigidBody2D
var b2: RigidBody2D
var anchor: StaticBody2D

func _initialize():
    var r = Node2D.new(); root.add_child(r)
    anchor = StaticBody2D.new(); anchor.name = "Anchor"; anchor.position = Vector2(0, 0)
    var acs = CollisionShape2D.new(); var ashp = SegmentShape2D.new(); ashp.a = Vector2(-50, 0); ashp.b = Vector2(50, 0)
    acs.shape = ashp; anchor.add_child(acs); r.add_child(anchor)

    b1 = RigidBody2D.new(); b1.name = "PendulumA"; b1.position = Vector2(40, 0)
    var c1 = CollisionShape2D.new(); var p1 = ConvexPolygonShape2D.new()
    p1.points = PackedVector2Array([Vector2(-10,-10), Vector2(10,-10), Vector2(10,10), Vector2(-10,10)])
    c1.shape = p1; b1.add_child(c1); r.add_child(b1)

    b2 = RigidBody2D.new(); b2.name = "PendulumB"; b2.position = Vector2(80, 0)
    var c2 = CollisionShape2D.new(); var s2 = CircleShape2D.new(); s2.radius = 12.0
    c2.shape = s2; b2.add_child(c2); r.add_child(b2)

    var j1 = PinJoint2D.new(); j1.position = Vector2(0, 0)
    j1.node_a = NodePath("../Anchor"); j1.node_b = NodePath("../PendulumA")
    r.add_child(j1)

    var j2 = DampedSpringJoint2D.new(); j2.position = Vector2(40, 0); j2.length = 40.0; j2.stiffness = 30.0; j2.damping = 1.5
    j2.node_a = NodePath("../PendulumA"); j2.node_b = NodePath("../PendulumB")
    r.add_child(j2)

func _physics_process(_delta):
    ticks += 1
    if ticks in [20, 60]:
        var space = root.world_2d.direct_space_state
        var qp = PhysicsRayQueryParameters2D.create(Vector2(-60, -20), Vector2(60, 20))
        var hit = space.intersect_ray(qp)
        print("T=%02d B1=(%.2f,%.2f) B2=(%.2f,%.2f) HIT=%s" % [ticks, b1.position.x, b1.position.y, b2.position.x, b2.position.y, str(not hit.is_empty())])
    if ticks >= 60:
        quit(0)
        return true
    return false
"""))

    # 4. Physics 3D Joints (Hinge + Pin + Slider) + Convex/Cylinder/HeightMap shapes (GodotPhysics3D + Jolt)
    for eng_slug, eng_name in [("godot3d", "GodotPhysics3D"), ("jolt3d", "Jolt Physics")]:
        proj = f'{BASE_PROJECT}[physics]\ncommon/physics_ticks_per_second=60\n3d/physics_engine="{eng_name}"\n'
        cases.append(_gd_case(f"physics_3d/{eng_slug}_joints_and_shapes", "physics_3d", """extends SceneTree
var ticks := 0
var body_a: RigidBody3D
var body_b: RigidBody3D

func _initialize():
    var r = Node3D.new(); root.add_child(r)
    var anch = StaticBody3D.new(); anch.name = "Anchor"
    var acs = CollisionShape3D.new(); var ab = BoxShape3D.new(); ab.size = Vector3(1, 1, 1)
    acs.shape = ab; anch.position = Vector3(0, 4, 0); anch.add_child(acs); r.add_child(anch)

    body_a = RigidBody3D.new(); body_a.name = "Arm"
    var c1 = CollisionShape3D.new(); var cyl = CylinderShape3D.new(); cyl.radius = 0.25; cyl.height = 1.5
    c1.shape = cyl; body_a.position = Vector3(1.2, 4, 0); body_a.add_child(c1); r.add_child(body_a)

    var hinge = HingeJoint3D.new(); hinge.position = Vector3(0.5, 4, 0)
    hinge.node_a = NodePath("../Anchor"); hinge.node_b = NodePath("../Arm")
    r.add_child(hinge)

    body_b = RigidBody3D.new(); body_b.name = "Drop"
    var c2 = CollisionShape3D.new(); var cv = ConvexPolygonShape3D.new()
    cv.points = PackedVector3Array([Vector3(0,0,0), Vector3(1,0,0), Vector3(0,1,0), Vector3(0,0,1), Vector3(1,1,1)])
    c2.shape = cv; body_b.position = Vector3(-2, 3, 0); body_b.add_child(c2); r.add_child(body_b)

    var hm_body = StaticBody3D.new(); hm_body.position = Vector3(-2, 0, 0)
    var hcs = CollisionShape3D.new(); var hm = HeightMapShape3D.new()
    hm.map_width = 4; hm.map_depth = 4
    hm.map_data = PackedFloat32Array([0,0,0,0, 0,0.2,0.2,0, 0,0.2,0.2,0, 0,0,0,0])
    hcs.shape = hm; hm_body.add_child(hcs); r.add_child(hm_body)

func _physics_process(_delta):
    ticks += 1
    if ticks in [25, 60]:
        print("T=%02d A=(%.3f,%.3f,%.3f) B=(%.3f,%.3f,%.3f)" % [
            ticks, body_a.position.x, body_a.position.y, body_a.position.z,
            body_b.position.x, body_b.position.y, body_b.position.z
        ])
    if ticks >= 60:
        quit(0)
        return true
    return false
""", project=proj))

    # 5. Scene: Skeleton3D + Path3D/PathFollow3D + GridMap + AnimationNodeStateMachine
    cases.append(_gd_case("scene/skeleton_path_statemachine", "scene_tree_anim", """extends SceneTree
func _init():
    # Skeleton3D hierarchy & global pose calculation
    var sk = Skeleton3D.new()
    var b0 = sk.add_bone("Root")
    var b1 = sk.add_bone("Spine")
    var b2 = sk.add_bone("Head")
    sk.set_bone_parent(b1, b0)
    sk.set_bone_parent(b2, b1)
    sk.set_bone_rest(b0, Transform3D(Basis.IDENTITY, Vector3(0, 0, 0)))
    sk.set_bone_rest(b1, Transform3D(Basis.IDENTITY, Vector3(0, 1, 0)))
    sk.set_bone_rest(b2, Transform3D(Basis.IDENTITY, Vector3(0, 1, 0)))
    sk.reset_bone_poses()
    sk.set_bone_pose_rotation(b1, Quaternion(Vector3.FORWARD, PI / 4.0))
    print("sk_head_global:", sk.get_bone_global_pose(b2).origin.snapped(Vector3(0.001, 0.001, 0.001)))
    sk.free()
    # Path3D + PathFollow3D
    var p3 = Path3D.new()
    var c3 = Curve3D.new()
    c3.add_point(Vector3(0, 0, 0)); c3.add_point(Vector3(10, 0, 0)); c3.add_point(Vector3(10, 5, 10))
    p3.curve = c3
    var pf = PathFollow3D.new()
    p3.add_child(pf)
    pf.progress_ratio = 0.5
    print("pf3:", pf.position.snapped(Vector3(0.01, 0.01, 0.01)))
    p3.free()
    # GridMap + MeshLibrary
    var ml = MeshLibrary.new()
    ml.create_item(0); ml.set_item_name(0, "Block"); ml.set_item_mesh(0, BoxMesh.new())
    var gm = GridMap.new(); gm.mesh_library = ml; gm.cell_size = Vector3(2, 2, 2)
    gm.set_cell_item(Vector3i(0, 0, 0), 0)
    gm.set_cell_item(Vector3i(1, 0, 2), 0, 10)
    print("gridmap:", gm.get_used_cells(), gm.get_cell_item(Vector3i(1, 0, 2)), gm.get_cell_item_orientation(Vector3i(1, 0, 2)))
    gm.free()
    quit(0)
"""))

    # 6. Render 2D: UI Controls Visual Render + TileMapLayer + CPUParticles2D
    cases.append(_movie_case("render_2d/ui_controls_tilemap_particles", "render_2d", """extends Control
func _ready():
    set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    var bg = ColorRect.new(); bg.color = Color(0.15, 0.18, 0.24); bg.size = Vector2(320, 240)
    add_child(bg)
    var vbox = VBoxContainer.new(); vbox.position = Vector2(12, 12); vbox.size = Vector2(160, 210)
    add_child(vbox)
    var b = Button.new(); b.text = "Play Game"; vbox.add_child(b)
    var cb = CheckBox.new(); cb.text = "Enable Audio"; cb.button_pressed = true; vbox.add_child(cb)
    var pb = ProgressBar.new(); pb.value = 68.0; vbox.add_child(pb)
    var sl = HSlider.new(); sl.value = 40.0; vbox.add_child(sl)
    var le = LineEdit.new(); le.text = "Godot 4.8"; vbox.add_child(le)
    var rtl = RichTextLabel.new(); rtl.bbcode_enabled = true; rtl.custom_minimum_size = Vector2(150, 50)
    rtl.text = "[b]Score:[/b] [color=yellow]1024[/color]"; vbox.add_child(rtl)

    # TileMapLayer on the right side
    var ts = TileSet.new(); ts.tile_size = Vector2i(16, 16)
    var src = TileSetAtlasSource.new()
    var img = Image.create(32, 16, false, Image.FORMAT_RGBA8)
    img.fill_rect(Rect2i(0, 0, 16, 16), Color(0.2, 0.75, 0.3))
    img.fill_rect(Rect2i(16, 0, 16, 16), Color(0.75, 0.35, 0.2))
    src.texture = ImageTexture.create_from_image(img)
    src.texture_region_size = Vector2i(16, 16)
    src.create_tile(Vector2i(0, 0)); src.create_tile(Vector2i(1, 0))
    var sid = ts.add_source(src)
    var tml = TileMapLayer.new(); tml.tile_set = ts; tml.position = Vector2(190, 24)
    for y in range(6):
        for x in range(6):
            tml.set_cell(Vector2i(x, y), sid, Vector2i((x + y) % 2, 0))
    add_child(tml)

    # CPUParticles2D
    var p = CPUParticles2D.new()
    p.position = Vector2(240, 180)
    p.amount = 16; p.lifetime = 1.0; p.initial_velocity_min = 30.0; p.initial_velocity_max = 30.0
    p.spread = 180.0; p.gravity = Vector2(0, 40); p.scale_amount_min = 4.0; p.scale_amount_max = 4.0
    p.color = Color(1.0, 0.85, 0.2)
    p.use_fixed_seed = true; p.seed = 99
    add_child(p)
""", root_type="Control", frames=6))

    # 7. Render 3D: VisualShader + Ortho Camera + CPUParticles3D + Procedural Sky
    cases.append(_movie_case("render_3d/visualshader_sky_particles_ortho", "render_3d", """extends Node3D
func _ready():
    var we = WorldEnvironment.new()
    var env = Environment.new()
    var sky = Sky.new()
    sky.sky_material = ProceduralSkyMaterial.new()
    env.background_mode = Environment.BG_SKY
    env.sky = sky
    we.environment = env
    add_child(we)

    var cam = Camera3D.new()
    cam.projection = Camera3D.PROJECTION_ORTHOGONAL
    cam.size = 5.0
    cam.position = Vector3(0, 1.5, 5.0)
    add_child(cam)
    cam.look_at(Vector3.ZERO, Vector3.UP)

    var light = DirectionalLight3D.new(); light.rotation_degrees = Vector3(-35, 25, 0)
    add_child(light)

    # VisualShader graph (ColorConstant -> Fragment Albedo)
    var vs = VisualShader.new()
    var cnode = VisualShaderNodeColorConstant.new()
    cnode.constant = Color(0.2, 0.85, 0.95)
    vs.add_node(VisualShader.TYPE_FRAGMENT, cnode, Vector2(-200, 0), 2)
    vs.node_connect(VisualShader.TYPE_FRAGMENT, 2, 0, VisualShader.NODE_ID_OUTPUT, 0)
    var sm = ShaderMaterial.new(); sm.shader = vs
    var mi = MeshInstance3D.new(); mi.mesh = CapsuleMesh.new(); mi.material_override = sm
    mi.position = Vector3(-1.2, 0, 0)
    add_child(mi)

    # CPUParticles3D with fixed seed
    var pt = CPUParticles3D.new()
    pt.position = Vector3(1.2, 0, 0)
    pt.mesh = BoxMesh.new(); pt.mesh.size = Vector3(0.2, 0.2, 0.2)
    pt.amount = 12; pt.lifetime = 1.0; pt.initial_velocity_min = 1.5; pt.initial_velocity_max = 1.5
    pt.use_fixed_seed = true; pt.seed = 42
    add_child(pt)
""", frames=6))

    # 8. Audio WAV (16-bit PCM + looping + pitch_scale + 3D spatial attenuation)
    cases.append({
        **_movie_case("audio_dsp/wav_loop_pitch_spatial", "audio_dsp", """extends Node3D
func _ready():
    var cam = Camera3D.new()
    cam.position = Vector3(0, 0, 2.0)
    add_child(cam)
    cam.make_current()
    var listener = AudioListener3D.new()
    listener.position = Vector3.ZERO
    add_child(listener)
    listener.make_current()
    # Build deterministic 16-bit PCM AudioStreamWAV
    var wav = AudioStreamWAV.new()
    wav.format = AudioStreamWAV.FORMAT_16_BITS
    wav.mix_rate = 22050
    wav.stereo = false
    wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
    wav.loop_begin = 0
    wav.loop_end = 2205
    var buf = PackedByteArray()
    buf.resize(2205 * 2)
    for i in range(2205):
        var s = int(round(sin(i * TAU * 440.0 / 22050.0) * 12000.0))
        buf.encode_s16(i * 2, s)
    wav.data = buf

    var p3 = AudioStreamPlayer3D.new()
    p3.stream = wav
    p3.position = Vector3(2.0, 0.0, -1.0)
    p3.pitch_scale = 1.25
    add_child(p3)
    p3.play()
""", root_type="Node3D", frames=8, w=64, h=64),
        "expect_rc": 0,
        "require_non_silent_wav": True,
    })

    return cases
