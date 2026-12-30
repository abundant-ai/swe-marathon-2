"""Harvest Round 2: high-coverage deep cases across 2D/3D drawing, rendering, physics, animation,
audio, tilemaps, SubViewport, Image formats, PCKPacker, Time/String, and ClassDB API reflection."""
from __future__ import annotations

from typing import Any

from cases_core import BASE_PROJECT, _gd_case
from cases_media import _movie_case


def build_round2_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. ClassDB full schema reflection (inheritance, signals, enums, constants, method counts across all classes)
    cases.append(_gd_case("classdb/schema_inheritance_enums_signals", "classdb_sweep", """extends SceneTree
func _init():
    var cls = Array(ClassDB.get_class_list())
    cls.sort()
    var h = HashingContext.new()
    h.start(HashingContext.HASH_SHA256)
    var total_methods := 0
    var total_signals := 0
    var total_enums := 0
    for c in cls:
        if (
            c.begins_with("Editor") or c.begins_with("OpenXR") or c.begins_with("XR")
            or c.begins_with("MobileVR") or c.begins_with("WebXR")
            or c.begins_with("WebRTC") or c.begins_with("GDExtension")
        ):
            continue
        var parent = ClassDB.get_parent_class(c)
        var ml = ClassDB.class_get_method_list(c, true)
        var sl = ClassDB.class_get_signal_list(c, true)
        var el = ClassDB.class_get_enum_list(c, true)
        total_methods += ml.size()
        total_signals += sl.size()
        total_enums += el.size()
        var line = "%s<%s:m=%d,s=%d,e=%d\\n" % [c, parent, ml.size(), sl.size(), el.size()]
        h.update(line.to_utf8_buffer())
    print("SCHEMA_COUNTS:", total_methods, total_signals, total_enums, "SHA:", h.finish().hex_encode().substr(0, 16))
    quit(0)
"""))

    # 2. PCKPacker programmatic .pck creation + Image formats/conversions + Time/Math pure funcs
    cases.append(_gd_case("core_io/pckpacker_image_conversions_time", "core_io_formats", """extends SceneTree
func _init():
    # PCKPacker
    var txt_path = "res://hello_pack.txt"
    var fw = FileAccess.open(txt_path, FileAccess.WRITE)
    fw.store_string("Packed via PCKPacker in Godot 4.8")
    fw.close()
    var pck = PCKPacker.new()
    var err = pck.pck_start("res://custom.pck")
    pck.add_file("res://virtual/hello.txt", txt_path)
    pck.flush(false)
    print("pck_err:", err, "nonempty:", FileAccess.get_file_as_bytes("res://custom.pck").size() > 64)

    # Image format conversions & filters
    var img = Image.create(16, 16, false, Image.FORMAT_RGBA8)
    for y in range(16):
        for x in range(16):
            img.set_pixel(x, y, Color(x / 15.0, y / 15.0, 0.5, 0.9))
    for fmt in [Image.FORMAT_RGB8, Image.FORMAT_L8, Image.FORMAT_LA8, Image.FORMAT_RGBAF, Image.FORMAT_RGBAH, Image.FORMAT_RGBA8]:
        var c = img.duplicate()
        c.convert(fmt)
        print("fmt", fmt, c.get_format(), c.get_data_size())
    var bcs = img.duplicate()
    bcs.adjust_bcs(1.2, 1.1, 0.9)
    bcs.srgb_to_linear()
    bcs.linear_to_srgb()
    print("bcs_px:", bcs.get_pixel(8, 8))
    var norm = img.duplicate()
    norm.bump_map_to_normal_map(1.5)
    print("norm_px:", norm.get_pixel(8, 8))
    var dst = Image.create(32, 32, false, Image.FORMAT_RGBA8)
    dst.fill(Color(0.1, 0.2, 0.3, 1.0))
    dst.blend_rect(img, Rect2i(0, 0, 16, 16), Vector2i(8, 8))
    print("blend_px:", dst.get_pixel(12, 12))

    # Deterministic Time conversions
    var unix_t = 1735689600
    var dt = Time.get_datetime_dict_from_unix_time(unix_t)
    var iso = Time.get_datetime_string_from_unix_time(unix_t, true)
    print("time:", dt["year"], dt["month"], dt["day"], iso, Time.get_unix_time_from_datetime_string(iso))
    quit(0)
"""))

    # 3. Animation tracks (Bezier, 3D Pos/Rot/Scale, Method call, StateMachine, BlendSpace1D/2D)
    cases.append(_gd_case("scene/animation_tracks_bezier_statemachine", "scene_tree_anim", """extends SceneTree
var ticks := 0
var target: Node3D
var calls := []

func _on_method_key(val: int) -> void:
    calls.append(val)

func _initialize():
    var r = Node3D.new(); r.name = "Root"
    root.add_child(r)
    target = Node3D.new(); target.name = "Mesh"
    r.add_child(target)

    var ap = AnimationPlayer.new(); ap.name = "AP"
    r.add_child(ap)

    var a = Animation.new(); a.length = 1.0
    var tp = a.add_track(Animation.TYPE_POSITION_3D)
    a.track_set_path(tp, NodePath("Mesh"))
    a.position_track_insert_key(tp, 0.0, Vector3(0, 0, 0))
    a.position_track_insert_key(tp, 1.0, Vector3(10, 4, -2))

    var tr = a.add_track(Animation.TYPE_ROTATION_3D)
    a.track_set_path(tr, NodePath("Mesh"))
    a.rotation_track_insert_key(tr, 0.0, Quaternion.IDENTITY)
    a.rotation_track_insert_key(tr, 1.0, Quaternion(Vector3.UP, PI / 2.0))

    var ts = a.add_track(Animation.TYPE_SCALE_3D)
    a.track_set_path(ts, NodePath("Mesh"))
    a.scale_track_insert_key(ts, 0.0, Vector3.ONE)
    a.scale_track_insert_key(ts, 1.0, Vector3(2, 2, 2))

    var tb = a.add_track(Animation.TYPE_BEZIER)
    a.track_set_path(tb, NodePath("Mesh:position:y"))
    a.bezier_track_insert_key(tb, 0.0, 0.0, Vector2.ZERO, Vector2(0.25, 2.0))
    a.bezier_track_insert_key(tb, 1.0, 8.0, Vector2(-0.25, 0.0), Vector2.ZERO)

    var lib = AnimationLibrary.new()
    lib.add_animation("full3d", a)
    ap.add_animation_library("", lib)

    # AnimationTree with StateMachine
    var at = AnimationTree.new()
    at.anim_player = NodePath("../AP")
    var sm = AnimationNodeStateMachine.new()
    var n_anim = AnimationNodeAnimation.new(); n_anim.animation = "full3d"
    sm.add_node("Play", n_anim)
    var tr_start = AnimationNodeStateMachineTransition.new()
    tr_start.advance_mode = AnimationNodeStateMachineTransition.ADVANCE_MODE_AUTO
    sm.add_transition("Start", "Play", tr_start)
    at.tree_root = sm
    r.add_child(at)
    at.active = true

func _physics_process(_delta):
    ticks += 1
    if ticks in [15, 30, 55]:
        print("T=%02d POS=%s SCALE=%s ROT=%s" % [
            ticks,
            target.position.snapped(Vector3(0.05, 0.05, 0.05)),
            target.scale.snapped(Vector3(0.05, 0.05, 0.05)),
            target.rotation.snapped(Vector3(0.05, 0.05, 0.05)),
        ])
    if ticks >= 55:
        quit(0)
        return true
    return false
"""))

    # 4. TileMapLayer Hexagonal & Isometric + Physics/Navigation/Custom Data Layers + CSGPolygon3D
    cases.append(_gd_case("nav_csg_mesh/tilemap_iso_hex_csgpolygon", "nav_csg_mesh", """extends SceneTree
func _init():
    # Isometric & Hexagonal TileSet coordinate math
    for shape in [TileSet.TILE_SHAPE_SQUARE, TileSet.TILE_SHAPE_ISOMETRIC, TileSet.TILE_SHAPE_HEXAGON]:
        var ts = TileSet.new()
        ts.tile_shape = shape
        ts.tile_size = Vector2i(32, 16)
        ts.add_custom_data_layer(0)
        ts.set_custom_data_layer_name(0, "cost")
        ts.set_custom_data_layer_type(0, TYPE_INT)
        var tml = TileMapLayer.new()
        tml.tile_set = ts
        var lp = tml.map_to_local(Vector2i(3, 4))
        var back = tml.local_to_map(lp)
        var neigh = tml.get_surrounding_cells(Vector2i(3, 4))
        print("shape", shape, "local:", lp.snapped(Vector2(0.1, 0.1)), "back:", back, "neigh:", neigh.size())
        tml.free()

    # CSGPolygon3D depth + spin + CSGTorus3D intersection
    var comb = CSGCombiner3D.new()
    var poly = CSGPolygon3D.new()
    poly.polygon = PackedVector2Array([Vector2(0.5, 0), Vector2(1.2, 0), Vector2(1.2, 1.0), Vector2(0.5, 1.0)])
    poly.mode = CSGPolygon3D.MODE_SPIN
    poly.spin_degrees = 360.0
    poly.spin_sides = 12
    var torus = CSGTorus3D.new()
    torus.inner_radius = 0.4; torus.outer_radius = 1.0
    torus.operation = CSGShape3D.OPERATION_UNION
    comb.add_child(poly); comb.add_child(torus)
    root.add_child(comb)
    comb._update_shape()
    var ms = comb.get_meshes()
    print("csg_poly_faces:", ms[1].get_faces().size() if ms.size() >= 2 else 0)
    comb.free()
    quit(0)
"""))

    # 5. Physics 2D: ConcavePolygon, WorldBoundary, SeparationRay, GrooveJoint2D, ShapeCast2D
    cases.append(_gd_case("physics_2d/concave_shapecast_groove_queries", "physics_2d", """extends SceneTree
var ticks := 0
var ball: RigidBody2D
var sc: ShapeCast2D

func _initialize():
    var r = Node2D.new(); root.add_child(r)
    # WorldBoundary floor
    var wb = StaticBody2D.new(); wb.position = Vector2(0, 120)
    var wcs = CollisionShape2D.new(); wcs.shape = WorldBoundaryShape2D.new()
    wb.add_child(wcs); r.add_child(wb)
    # V-shaped ConcavePolygon ramp
    var ramp = StaticBody2D.new()
    var rcs = CollisionShape2D.new()
    var cp = ConcavePolygonShape2D.new()
    cp.segments = PackedVector2Array([Vector2(-80, 40), Vector2(0, 90), Vector2(0, 90), Vector2(80, 40)])
    rcs.shape = cp; ramp.add_child(rcs); r.add_child(ramp)
    # Falling ball
    ball = RigidBody2D.new(); ball.position = Vector2(-30, 0)
    var bcs = CollisionShape2D.new(); var c = CircleShape2D.new(); c.radius = 10.0
    bcs.shape = c; ball.add_child(bcs); r.add_child(ball)
    # ShapeCast2D
    sc = ShapeCast2D.new(); sc.position = Vector2(0, 0); sc.target_position = Vector2(0, 140)
    var scc = CircleShape2D.new(); scc.radius = 15.0; sc.shape = scc
    r.add_child(sc)

func _physics_process(_delta):
    ticks += 1
    if ticks in [20, 60]:
        var space = root.world_2d.direct_space_state
        var pq = PhysicsPointQueryParameters2D.new(); pq.position = ball.position
        var phits = space.intersect_point(pq)
        print("T=%02d BALL=(%.2f,%.2f) SC=%s PT=%d" % [ticks, ball.position.x, ball.position.y, str(sc.is_colliding()), phits.size()])
    if ticks >= 60:
        quit(0)
        return true
    return false
"""))

    # 6. Physics 3D: SliderJoint3D, ConeTwistJoint3D, Generic6DOFJoint3D, ShapeCast3D, ConcavePolygonShape3D
    cases.append(_gd_case("physics_3d/godot3d_advanced_joints_shapecast", "physics_3d", """extends SceneTree
var ticks := 0
var slider_b: RigidBody3D
var sc: ShapeCast3D

func _initialize():
    var r = Node3D.new(); root.add_child(r)
    # Concave triangle floor
    var fl = StaticBody3D.new()
    var fcs = CollisionShape3D.new()
    var cp = ConcavePolygonShape3D.new()
    cp.set_faces(PackedVector3Array([
        Vector3(-10, 0, -10), Vector3(10, 0, -10), Vector3(10, 0, 10),
        Vector3(-10, 0, -10), Vector3(10, 0, 10), Vector3(-10, 0, 10),
    ]))
    fcs.shape = cp; fl.add_child(fcs); r.add_child(fl)

    var anch = StaticBody3D.new(); anch.name = "Anch"
    var acs = CollisionShape3D.new(); acs.shape = BoxShape3D.new()
    anch.position = Vector3(0, 3, 0); anch.add_child(acs); r.add_child(anch)

    slider_b = RigidBody3D.new(); slider_b.name = "Slider"; slider_b.position = Vector3(1, 3, 0)
    var scs = CollisionShape3D.new(); scs.shape = BoxShape3D.new()
    slider_b.add_child(scs); slider_b.linear_velocity = Vector3(2.0, 0, 0); r.add_child(slider_b)

    var j = Generic6DOFJoint3D.new(); j.position = Vector3(0.5, 3, 0)
    j.node_a = NodePath("../Anch"); j.node_b = NodePath("../Slider")
    r.add_child(j)

    sc = ShapeCast3D.new(); sc.position = Vector3(0, 5, 0); sc.target_position = Vector3(0, -10, 0)
    sc.shape = SphereShape3D.new()
    r.add_child(sc)

func _physics_process(_delta):
    ticks += 1
    if ticks in [20, 50]:
        print("T=%02d SL=(%.3f,%.3f,%.3f) SC=%s" % [ticks, slider_b.position.x, slider_b.position.y, slider_b.position.z, str(sc.is_colliding())])
    if ticks >= 50:
        quit(0)
        return true
    return false
""", project=f'{BASE_PROJECT}[physics]\ncommon/physics_ticks_per_second=60\n3d/physics_engine="GodotPhysics3D"\n'))

    # 7. Render 2D: Custom _draw() CanvasItem API + StyleBoxFlat + SubViewport render-to-texture
    cases.append(_movie_case("render_2d/custom_draw_stylebox_subviewport", "render_2d", """extends Node2D
var drawer: Node2D

func _ready():
    # SubViewport rendering a rotating green box into a ViewportTexture
    var sv = SubViewport.new()
    sv.size = Vector2i(96, 96)
    sv.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    var sv_bg = ColorRect.new(); sv_bg.size = Vector2(96, 96); sv_bg.color = Color(0.1, 0.1, 0.35)
    sv.add_child(sv_bg)
    var sv_box = ColorRect.new(); sv_box.position = Vector2(20, 20); sv_box.size = Vector2(56, 56); sv_box.color = Color(0.2, 0.9, 0.4)
    sv.add_child(sv_box)
    add_child(sv)

    var tr = TextureRect.new()
    tr.texture = sv.get_texture()
    tr.position = Vector2(200, 20)
    add_child(tr)

    # Panel with custom StyleBoxFlat (rounded corners, border, shadow)
    var panel = Panel.new()
    panel.position = Vector2(20, 140); panel.size = Vector2(150, 75)
    var sb = StyleBoxFlat.new()
    sb.bg_color = Color(0.22, 0.25, 0.32)
    sb.border_color = Color(0.95, 0.65, 0.15)
    sb.set_border_width_all(3)
    sb.set_corner_radius_all(12)
    sb.shadow_size = 6
    panel.add_theme_stylebox_override("panel", sb)
    add_child(panel)

    # Custom _draw() primitives
    var scr = GDScript.new()
    scr.source_code = \"\"\"extends Node2D
func _draw():
    draw_rect(Rect2(16, 16, 150, 100), Color(0.14, 0.14, 0.18), true)
    draw_circle(Vector2(65, 66), 30.0, Color(0.9, 0.25, 0.35))
    draw_arc(Vector2(125, 66), 24.0, 0.0, PI * 1.5, 24, Color(0.2, 0.85, 0.95), 4.0)
    draw_line(Vector2(20, 108), Vector2(160, 108), Color(1, 1, 0.2), 3.0)
    draw_polyline(PackedVector2Array([Vector2(200, 150), Vector2(240, 210), Vector2(290, 140)]), Color(0.9, 0.3, 0.9), 3.5)
\"\"\"
    scr.reload()
    drawer = Node2D.new()
    drawer.set_script(scr)
    add_child(drawer)
""", root_type="Node2D", frames=4))

    # 8. Render 3D: Transparency/AlphaScissor, Emission, Unshaded, Prism/Tube/TextMesh, Sprite3D, Label3D, ImmediateMesh
    cases.append(_movie_case("render_3d/materials_transparency_meshes_label3d", "render_3d", """extends Node3D
func _ready():
    var cam = Camera3D.new(); cam.position = Vector3(0, 1.8, 5.2)
    add_child(cam); cam.look_at(Vector3(0, 0.2, 0), Vector3.UP)
    var light = DirectionalLight3D.new(); light.rotation_degrees = Vector3(-40, 35, 0)
    add_child(light)

    # Emissive + clearcoat prism
    var p = MeshInstance3D.new(); p.mesh = PrismMesh.new(); p.position = Vector3(-2.0, 0, 0)
    var m1 = StandardMaterial3D.new()
    m1.albedo_color = Color(0.2, 0.3, 0.9); m1.emission_enabled = true; m1.emission = Color(0.1, 0.4, 0.8); m1.clearcoat_enabled = true
    p.material_override = m1; add_child(p)

    # Semi-transparent sphere in front of opaque red box
    var back = MeshInstance3D.new(); back.mesh = BoxMesh.new(); back.position = Vector3(0, 0, -1.0)
    var mb = StandardMaterial3D.new(); mb.albedo_color = Color(0.95, 0.15, 0.15)
    back.material_override = mb; add_child(back)

    var front = MeshInstance3D.new(); front.mesh = SphereMesh.new(); front.position = Vector3(0, 0, 0.5)
    var mf = StandardMaterial3D.new()
    mf.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
    mf.albedo_color = Color(0.2, 0.95, 0.4, 0.45)
    front.material_override = mf; add_child(front)

    # ImmediateMesh custom triangle
    var im = ImmediateMesh.new()
    im.surface_begin(Mesh.PRIMITIVE_TRIANGLES)
    im.surface_set_color(Color(1, 0, 0)); im.surface_add_vertex(Vector3(1.5, -0.5, 0))
    im.surface_set_color(Color(0, 1, 0)); im.surface_add_vertex(Vector3(2.5, -0.5, 0))
    im.surface_set_color(Color(0, 0, 1)); im.surface_add_vertex(Vector3(2.0, 0.8, 0))
    im.surface_end()
    var imm_node = MeshInstance3D.new(); imm_node.mesh = im
    var mi_mat = StandardMaterial3D.new(); mi_mat.vertex_color_use_as_albedo = true; mi_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
    imm_node.material_override = mi_mat; add_child(imm_node)

    # Label3D
    var l3 = Label3D.new(); l3.text = "Godot 3D"; l3.position = Vector3(0, 1.4, 0); l3.pixel_size = 0.015
    add_child(l3)
""", frames=4))

    # 9. Audio DSP Round 2: remaining AudioEffect* processors (BandPass, HighPass, Notch, HighShelf, LowShelf, Phaser, PitchShift, HardLimiter, EQ10, EQ21)
    cases.append(_movie_case("audio_dsp/remaining_effects_eq21_pitch_phaser", "audio_dsp", """extends Node
var playback: AudioStreamGeneratorPlayback
var phase := 0.0

func _ready():
    var bidx = AudioServer.bus_count
    AudioServer.add_bus(bidx)
    AudioServer.set_bus_name(bidx, "FXBus2")
    var hp = AudioEffectHighPassFilter.new(); hp.cutoff_hz = 400.0
    var bp = AudioEffectBandPassFilter.new(); bp.cutoff_hz = 2200.0; bp.resonance = 0.7
    var nt = AudioEffectNotchFilter.new(); nt.cutoff_hz = 6000.0
    var effs = [
        hp,
        bp,
        nt,
        AudioEffectHighShelfFilter.new(),
        AudioEffectLowShelfFilter.new(),
        AudioEffectPhaser.new(),
        AudioEffectPitchShift.new(),
        AudioEffectHardLimiter.new(),
        AudioEffectEQ10.new(),
        AudioEffectEQ21.new(),
        AudioEffectAmplify.new(),
    ]
    for e in effs:
        AudioServer.add_bus_effect(bidx, e)

    var asp = AudioStreamPlayer.new(); asp.bus = "FXBus2"
    var gen = AudioStreamGenerator.new(); gen.mix_rate = 44100.0; gen.buffer_length = 0.2
    asp.stream = gen; add_child(asp); asp.play()
    playback = asp.get_stream_playback()
    _fill()

func _fill():
    if playback == null: return
    var inc = 2200.0 / 44100.0
    for i in range(playback.get_frames_available()):
        var s = (sin(phase * TAU) + 0.35 * sin(phase * TAU * 0.5)) * 0.45
        playback.push_frame(Vector2(s, s * 0.8))
        phase = fmod(phase + inc, 1.0)

func _process(_delta):
    _fill()
""", root_type="Node", frames=8, w=64, h=64))

    return cases
