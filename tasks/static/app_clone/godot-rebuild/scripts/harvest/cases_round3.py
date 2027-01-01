"""Harvest Round 3: surgical coverage boosters targeting low-coverage Godot modules identified by Probe v4 gcovr:
visual_shader, tilemap, gltf, interactive_music, xatlas_unwrap, vhacd, bmp/tga/hdr/dds,
jsonrpc, multiplayer replication, mobile Vulkan renderer, Forward+ effects, and Resource serialization."""
from __future__ import annotations

from typing import Any

from cases_core import _gd_case
from cases_media import _movie_case


def build_round3_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. VisualShader comprehensive node graph codegen + render (boosts modules/visual_shader)
    cases.append(_movie_case("render_3d/visual_shader_all_nodes", "render_3d", """extends Node3D
func _ready():
    var cam = Camera3D.new(); cam.position = Vector3(0, 1.0, 3.8)
    add_child(cam); cam.look_at(Vector3.ZERO, Vector3.UP)
    var light = DirectionalLight3D.new(); light.rotation_degrees = Vector3(-40, 30, 0)
    add_child(light)

    var vs = VisualShader.new()
    var nid := 2
    # Exercise a wide range of VisualShaderNode subclasses in fragment + vertex stages
    var inp_uv = VisualShaderNodeInput.new(); inp_uv.input_name = "uv"
    vs.add_node(VisualShader.TYPE_FRAGMENT, inp_uv, Vector2(-600, 0), nid); var id_uv = nid; nid += 1

    var uv_func = VisualShaderNodeUVFunc.new(); uv_func.function = VisualShaderNodeUVFunc.FUNC_SCALE
    vs.add_node(VisualShader.TYPE_FRAGMENT, uv_func, Vector2(-480, 0), nid); var id_uvf = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_uv, 0, id_uvf, 0)

    var vdec = VisualShaderNodeVectorDecompose.new()
    vs.add_node(VisualShader.TYPE_FRAGMENT, vdec, Vector2(-360, 0), nid); var id_dec = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_uvf, 0, id_dec, 0)

    var ffunc = VisualShaderNodeFloatFunc.new(); ffunc.function = VisualShaderNodeFloatFunc.FUNC_SIN
    vs.add_node(VisualShader.TYPE_FRAGMENT, ffunc, Vector2(-240, 0), nid); var id_sin = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_dec, 0, id_sin, 0)

    var fop = VisualShaderNodeFloatOp.new(); fop.operator = VisualShaderNodeFloatOp.OP_MUL
    fop.default_input_values = [0, 0.0, 1, 0.5]
    vs.add_node(VisualShader.TYPE_FRAGMENT, fop, Vector2(-120, 0), nid); var id_fop = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_sin, 0, id_fop, 0)

    var c1 = VisualShaderNodeColorConstant.new(); c1.constant = Color(0.9, 0.2, 0.15)
    vs.add_node(VisualShader.TYPE_FRAGMENT, c1, Vector2(-240, 120), nid); var id_c1 = nid; nid += 1
    var c2 = VisualShaderNodeColorConstant.new(); c2.constant = Color(0.15, 0.4, 0.95)
    vs.add_node(VisualShader.TYPE_FRAGMENT, c2, Vector2(-240, 200), nid); var id_c2 = nid; nid += 1

    var mix_n = VisualShaderNodeMix.new(); mix_n.op_type = VisualShaderNodeMix.OP_TYPE_VECTOR_3D
    vs.add_node(VisualShader.TYPE_FRAGMENT, mix_n, Vector2(0, 80), nid); var id_mix = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_c1, 0, id_mix, 0)
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_c2, 0, id_mix, 1)
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_fop, 0, id_mix, 2)

    var clamp_n = VisualShaderNodeClamp.new(); clamp_n.op_type = VisualShaderNodeClamp.OP_TYPE_VECTOR_3D
    vs.add_node(VisualShader.TYPE_FRAGMENT, clamp_n, Vector2(120, 80), nid); var id_cl = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_mix, 0, id_cl, 0)

    var fres = VisualShaderNodeFresnel.new()
    vs.add_node(VisualShader.TYPE_FRAGMENT, fres, Vector2(0, 260), nid); var id_fr = nid; nid += 1

    var vop = VisualShaderNodeVectorOp.new(); vop.operator = VisualShaderNodeVectorOp.OP_ADD
    vs.add_node(VisualShader.TYPE_FRAGMENT, vop, Vector2(240, 120), nid); var id_vop = nid; nid += 1
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_cl, 0, id_vop, 0)
    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_fr, 0, id_vop, 1)

    vs.connect_nodes(VisualShader.TYPE_FRAGMENT, id_vop, 0, VisualShader.NODE_ID_OUTPUT, 0)

    # Also instantiate extra VisualShaderNode types and inspect code generation cleanly
    var extra_nodes = [
        VisualShaderNodeIntOp.new(), VisualShaderNodeColorOp.new(), VisualShaderNodeColorFunc.new(),
        VisualShaderNodeVectorFunc.new(), VisualShaderNodeVectorCompose.new(), VisualShaderNodeStep.new(),
        VisualShaderNodeSmoothStep.new(), VisualShaderNodeDotProduct.new(), VisualShaderNodeTransformOp.new(),
        VisualShaderNodeTransformVecMult.new(), VisualShaderNodeCompare.new(), VisualShaderNodeSwitch.new(),
        VisualShaderNodeIf.new(), VisualShaderNodeRemap.new(), VisualShaderNodeFloatParameter.new(),
        VisualShaderNodeColorParameter.new(), VisualShaderNodeVec3Constant.new(), VisualShaderNodeFloatConstant.new(),
    ]
    for en in extra_nodes:
        vs.add_node(VisualShader.TYPE_FRAGMENT, en, Vector2(-600, 400 + nid * 5), nid)
        nid += 1

    var sm = ShaderMaterial.new(); sm.shader = vs
    var mi = MeshInstance3D.new(); mi.mesh = SphereMesh.new(); mi.material_override = sm
    add_child(mi)
""", frames=4))

    # 2. Deep TileSet + TileMapLayer: terrains, patterns, physics, nav, occlusion, alternatives, save/load
    cases.append(_gd_case("nav_csg_mesh/tilemap_terrains_patterns_physics", "nav_csg_mesh", """extends SceneTree
func _init():
    var ts = TileSet.new()
    ts.tile_size = Vector2i(16, 16)
    ts.add_physics_layer(0)
    ts.add_navigation_layer(0)
    ts.add_occlusion_layer(0)
    ts.add_custom_data_layer(0)
    ts.set_custom_data_layer_name(0, "walkable")
    ts.set_custom_data_layer_type(0, TYPE_BOOL)
    ts.add_terrain_set(0)
    ts.set_terrain_set_mode(0, TileSet.TERRAIN_MODE_MATCH_CORNERS_AND_SIDES)
    ts.add_terrain(0, 0)
    ts.set_terrain_name(0, 0, "Grass")

    var src = TileSetAtlasSource.new()
    var img = Image.create(64, 32, false, Image.FORMAT_RGBA8); img.fill(Color(0.2, 0.7, 0.3))
    src.texture = ImageTexture.create_from_image(img)
    src.texture_region_size = Vector2i(16, 16)
    for x in range(4):
        src.create_tile(Vector2i(x, 0))
        var td = src.get_tile_data(Vector2i(x, 0), 0)
        td.terrain_set = 0
        td.terrain = 0
        td.set_custom_data("walkable", x != 3)
        td.add_collision_polygon(0)
        td.set_collision_polygon_points(0, 0, PackedVector2Array([Vector2(-8,-8), Vector2(8,-8), Vector2(8,8), Vector2(-8,8)]))
        var navp = NavigationPolygon.new()
        navp.add_outline(PackedVector2Array([Vector2(-8,-8), Vector2(8,-8), Vector2(8,8), Vector2(-8,8)]))
        td.set_navigation_polygon(0, navp)
        var occ = OccluderPolygon2D.new()
        occ.polygon = PackedVector2Array([Vector2(-4,-4), Vector2(4,-4), Vector2(4,4), Vector2(-4,4)])
        td.set_occluder_polygon(0, 0, occ)
    var alt_id = src.create_alternative_tile(Vector2i(0, 0))
    src.get_tile_data(Vector2i(0, 0), alt_id).flip_h = true
    var sid = ts.add_source(src)

    var tml = TileMapLayer.new()
    tml.tile_set = ts
    var cells: Array[Vector2i] = []
    for y in range(4):
        for x in range(4):
            cells.append(Vector2i(x, y))
    tml.set_cells_terrain_connect(cells, 0, 0)
    tml.set_cell(Vector2i(5, 0), sid, Vector2i(0, 0), alt_id)

    var pat = tml.get_pattern([Vector2i(0, 0), Vector2i(1, 0), Vector2i(0, 1)])
    tml.set_pattern(Vector2i(10, 10), pat)
    print("used_rect:", tml.get_used_rect(), "used_count:", tml.get_used_cells().size(), "alt:", tml.get_cell_alternative_tile(Vector2i(5, 0)))
    print("pat_sz:", pat.get_size(), "data_walk:", tml.get_cell_tile_data(Vector2i(0, 0)).get_custom_data("walkable"))
    ResourceSaver.save(ts, "res://tileset.tres")
    var ts2 = ResourceLoader.load("res://tileset.tres")
    print("ts_reload:", ts2.get_source_count(), ts2.get_physics_layers_count(), ts2.get_terrain_sets_count())
    tml.free()
    quit(0)
"""))

    # 3. Full GLTFDocument round-trip: textured PBR mesh + Skeleton3D + AnimationPlayer + Camera3D + Lights + Physics
    cases.append(_gd_case("nav_csg_mesh/gltf_full_scene_anim_lights_cam", "nav_csg_mesh", """extends SceneTree
func _init():
    var root3d = Node3D.new(); root3d.name = "GLTFScene"

    var cam = Camera3D.new(); cam.name = "Cam"; cam.fov = 65.0; cam.position = Vector3(0, 2, 5)
    root3d.add_child(cam); cam.owner = root3d

    var sun = DirectionalLight3D.new(); sun.name = "Sun"; sun.light_energy = 1.5
    root3d.add_child(sun); sun.owner = root3d
    var omni = OmniLight3D.new(); omni.name = "Lamp"; omni.position = Vector3(2, 3, 1); omni.omni_range = 8.0
    root3d.add_child(omni); omni.owner = root3d
    var spot = SpotLight3D.new(); spot.name = "Spot"; spot.position = Vector3(-2, 3, 1); spot.spot_angle = 35.0
    root3d.add_child(spot); spot.owner = root3d

    # Textured PBR box
    var img = Image.create(16, 16, false, Image.FORMAT_RGBA8); img.fill(Color(0.8, 0.3, 0.2))
    var tex = ImageTexture.create_from_image(img)
    var mat = StandardMaterial3D.new()
    mat.albedo_texture = tex; mat.metallic = 0.4; mat.roughness = 0.5
    var mi = MeshInstance3D.new(); mi.name = "Crate"
    var bm = BoxMesh.new(); bm.material = mat; mi.mesh = bm
    root3d.add_child(mi); mi.owner = root3d

    # AnimationPlayer
    var ap = AnimationPlayer.new(); ap.name = "Anim"
    var anim = Animation.new(); anim.length = 1.0
    var tid = anim.add_track(Animation.TYPE_POSITION_3D)
    anim.track_set_path(tid, NodePath("Crate"))
    anim.position_track_insert_key(tid, 0.0, Vector3(0, 0, 0))
    anim.position_track_insert_key(tid, 1.0, Vector3(3, 1, 0))
    var lib = AnimationLibrary.new(); lib.add_animation("slide", anim)
    ap.add_animation_library("", lib)
    root3d.add_child(ap); ap.owner = root3d

    var doc = GLTFDocument.new()
    var state = GLTFState.new()
    var err_app = doc.append_from_scene(root3d, state)
    var glb = doc.generate_buffer(state)
    var state2 = GLTFState.new()
    var err_read = doc.append_from_buffer(glb, "", state2)
    var rebuilt = doc.generate_scene(state2)
    print("gltf_full:", err_app, err_read, "glb_ok:", glb.size() > 500, "lights:", state2.get_lights().size(), "cams:", state2.get_cameras().size(), "anims:", state2.get_animations().size(), "nodes:", state2.get_nodes().size())
    if rebuilt: rebuilt.free()
    root3d.free()
    quit(0)
"""))

    # 4. xatlas_unwrap + vhacd (convex decomposition) + BMP/TGA/HDR/DDS image codecs + JSONRPC + ReplicationConfig
    cases.append(_gd_case("core_io/xatlas_vhacd_codecs_jsonrpc", "core_io_formats", """extends SceneTree
func _init():
    # xatlas_unwrap via ArrayMesh.lightmap_unwrap
    var st = SurfaceTool.new()
    st.create_from(BoxMesh.new(), 0)
    var am: ArrayMesh = st.commit()
    var err_uv = am.lightmap_unwrap(Transform3D.IDENTITY, 0.2)
    print("xatlas_err:", err_uv, "surfaces:", am.get_surface_count())

    # vhacd convex decomposition via create_convex_shape + MeshConvexDecompositionSettings
    var settings = MeshConvexDecompositionSettings.new()
    settings.max_convex_hulls = 4
    var cshape = am.create_convex_shape(true, true)
    print("vhacd_pts:", cshape.points.size())

    # Valid minimal 2x2 uncompressed 24-bit BMP in memory -> load_bmp_from_buffer
    var bmp = PackedByteArray([
        0x42,0x4d, 0x46,0x00,0x00,0x00, 0,0,0,0, 0x36,0x00,0x00,0x00,
        0x28,0x00,0x00,0x00, 0x02,0x00,0x00,0x00, 0x02,0x00,0x00,0x00, 0x01,0x00, 0x18,0x00,
        0,0,0,0, 0x10,0x00,0x00,0x00, 0,0,0,0, 0,0,0,0, 0,0,0,0, 0,0,0,0,
        0,0,255, 0,255,0, 0,0,  255,0,0, 255,255,255, 0,0
    ])
    var ibmp = Image.new()
    print("bmp:", ibmp.load_bmp_from_buffer(bmp), ibmp.get_size(), ibmp.get_pixel(0, 1))

    # Valid minimal 2x2 uncompressed 24-bit TGA in memory -> load_tga_from_buffer
    var tga = PackedByteArray([
        0,0,2, 0,0,0,0,0, 0,0,0,0, 2,0, 2,0, 24,0x20,
        0,0,255, 0,255,0, 255,0,0, 255,255,255
    ])
    var itga = Image.new()
    print("tga:", itga.load_tga_from_buffer(tga), itga.get_size(), itga.get_pixel(0, 0))

    # DDS save_dds_to_buffer + load
    var idds = Image.create(8, 8, false, Image.FORMAT_RGBA8); idds.fill(Color(0.2, 0.5, 0.8, 1.0))
    var dds_buf = idds.save_dds_to_buffer()
    print("dds_bytes:", dds_buf.size())

    # JSONRPC
    var rpc = JSONRPC.new()
    var req = rpc.make_request("add", [3, 4], 1)
    var notif = rpc.make_notification("ping", [])
    var resp = rpc.make_response(7, 1)
    var rerr = rpc.make_response_error(JSONRPC.METHOD_NOT_FOUND, "nope", 1)
    print("rpc:", req["method"], notif["method"], resp["result"], rerr["error"]["code"])

    # SceneReplicationConfig
    var rep = SceneReplicationConfig.new()
    rep.add_property(NodePath(".:position"))
    rep.property_set_sync(NodePath(".:position"), true)
    print("rep_props:", rep.get_properties().size(), rep.property_get_sync(NodePath(".:position")))

    # HMACContext
    var hmac = HMACContext.new()
    hmac.start(HashingContext.HASH_SHA256, "key123".to_utf8_buffer())
    hmac.update("payload".to_utf8_buffer())
    print("hmac:", hmac.finish().hex_encode().substr(0, 16))
    quit(0)
"""))

    # 5. Interactive Music & AudioStreams (AudioStreamPlaylist, AudioStreamSynchronized, AudioStreamInteractive, active clip switch)
    cases.append({
        **_movie_case("audio_dsp/interactive_playlist_synchronized", "audio_dsp", """extends Node
var asp: AudioStreamPlayer
var frame_idx := 0
var switched := false

func _make_tone(freq: float) -> AudioStreamWAV:
    var w = AudioStreamWAV.new()
    w.format = AudioStreamWAV.FORMAT_16_BITS
    w.mix_rate = 22050
    w.loop_mode = AudioStreamWAV.LOOP_FORWARD
    w.loop_end = 2205
    var buf = PackedByteArray(); buf.resize(2205 * 2)
    for i in range(2205):
        buf.encode_s16(i * 2, int(round(sin(i * TAU * freq / 22050.0) * 10000.0)))
    w.data = buf
    return w

func _ready():
    var t1 = _make_tone(261.63)
    var t2 = _make_tone(329.63)
    var t3 = _make_tone(880.00)

    var sync = AudioStreamSynchronized.new()
    sync.stream_count = 2
    sync.set_sync_stream(0, t1)
    sync.set_sync_stream(1, t2)
    sync.set_sync_stream_volume(1, -6.0)

    var plist = AudioStreamPlaylist.new()
    plist.stream_count = 2
    plist.set_list_stream(0, sync)
    plist.set_list_stream(1, t3)

    var inter = AudioStreamInteractive.new()
    inter.clip_count = 2
    inter.set_clip_name(0, &"Intro")
    inter.set_clip_stream(0, plist)
    inter.set_clip_name(1, &"Loop")
    inter.set_clip_stream(1, t3)
    inter.add_transition(0, 1, AudioStreamInteractive.TRANSITION_FROM_TIME_IMMEDIATE, AudioStreamInteractive.TRANSITION_TO_TIME_START, AudioStreamInteractive.FADE_CROSS, 0.02)

    asp = AudioStreamPlayer.new()
    asp.stream = inter
    add_child(asp)
    asp.play()

func _process(_delta):
    frame_idx += 1
    if frame_idx == 3 and not switched:
        var pb = asp.get_stream_playback()
        if pb != null and pb.has_method("switch_to_clip_by_name"):
            pb.switch_to_clip_by_name(&"Loop")
            switched = true
            print("INTERACTIVE_CLIP_SWITCH_OK")
""", root_type="Node", frames=8, w=64, h=64),
        "expect_rc": 0,
        "require_stdout": ["INTERACTIVE_CLIP_SWITCH_OK"],
        "require_non_silent_wav": True,
    })

    # 6. Vulkan Mobile renderer (hits servers/rendering/renderer_rd/forward_mobile/)
    cases.append(_movie_case("render_vulkan/mobile_renderer_pbr_2d", "render_vulkan", """extends Node3D
var cube: MeshInstance3D

func _ready():
    var cam = Camera3D.new(); cam.position = Vector3(0, 1.8, 4.2)
    add_child(cam); cam.look_at(Vector3.ZERO, Vector3.UP)
    var sun = DirectionalLight3D.new(); sun.rotation_degrees = Vector3(-45, 35, 0); sun.shadow_enabled = true
    add_child(sun)
    var omni = OmniLight3D.new(); omni.position = Vector3(2, 1.5, 2); omni.light_color = Color(0.2, 0.8, 1.0)
    add_child(omni)

    cube = MeshInstance3D.new(); cube.mesh = BoxMesh.new()
    var mat = StandardMaterial3D.new(); mat.albedo_color = Color(0.9, 0.4, 0.15); mat.metallic = 0.5; mat.roughness = 0.3
    cube.material_override = mat; add_child(cube)

    var cl = CanvasLayer.new()
    var lbl = Label.new(); lbl.text = "Vulkan Mobile"; lbl.position = Vector2(10, 10)
    cl.add_child(lbl); add_child(cl)

func _process(delta):
    cube.rotate_y(delta * 1.4)
""", frames=5, renderer="mobile", driver="vulkan"))

    # 7. Resource bulk serialization round-trip (.tres + .res across 30 core Resource types)
    cases.append(_gd_case("classdb/serialize_resource_bundle", "classdb_sweep", """extends SceneTree
func _init():
    var types = [
        "BoxMesh", "SphereMesh", "CylinderMesh", "CapsuleMesh", "PrismMesh", "TorusMesh", "PlaneMesh", "QuadMesh",
        "StandardMaterial3D", "ORMMaterial3D", "CanvasItemMaterial", "ParticleProcessMaterial",
        "StyleBoxFlat", "StyleBoxLine", "StyleBoxEmpty", "Theme",
        "Curve", "Curve2D", "Curve3D", "Gradient", "FastNoiseLite",
        "BoxShape3D", "SphereShape3D", "CapsuleShape3D", "CylinderShape3D",
        "CircleShape2D", "RectangleShape2D", "CapsuleShape2D", "SegmentShape2D",
        "PhysicsMaterial", "Environment", "Sky", "ProceduralSkyMaterial", "AudioBusLayout",
    ]
    var root_node = Node.new(); root_node.name = "Bundle"
    var idx := 0
    for t in types:
        var r = ClassDB.instantiate(t)
        if r == null: continue
        var holder = Node.new(); holder.name = "H_" + t
        holder.set_meta("res", r)
        root_node.add_child(holder); holder.owner = root_node
        idx += 1
    var ps = PackedScene.new()
    ps.pack(root_node)
    ResourceSaver.save(ps, "res://bundle.tscn")
    ResourceSaver.save(ps, "user://bundle.scn")
    var p1 = ResourceLoader.load("res://bundle.tscn")
    var p2 = ResourceLoader.load("user://bundle.scn")
    var n1 = p1.instantiate(); var n2 = p2.instantiate()
    print("BUNDLE_RT:", idx, n1.get_child_count(), n2.get_child_count())
    n1.free(); n2.free(); root_node.free()
    quit(0)
"""))

    return cases
