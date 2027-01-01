"""Round 5 harvest cases: cross-engine binary/glTF/PCK interop, audio asset import, and live X11 game input."""
from __future__ import annotations

import base64
import math
import struct
from typing import Any


def _make_pcm_wav_b64(freq_hz: float = 523.25, rate: int = 22050, duration_s: float = 0.25) -> str:
    n_samples = int(rate * duration_s)
    pcm = bytearray(n_samples * 2)
    for i in range(n_samples):
        val = round(math.sin(2.0 * math.pi * freq_hz * i / rate) * 14000.0)
        struct.pack_into("<h", pcm, i * 2, val)
    data_size = len(pcm)
    byte_rate = rate * 2
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        rate,
        byte_rate,
        2,
        16,
        b"data",
        data_size,
    )
    return "base64:" + base64.b64encode(hdr + bytes(pcm)).decode("ascii")


def build_round5_interop_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # 1. Bidirectional binary .scn and .res interoperability with stock Godot
    seed_scn_res_gd = r"""extends SceneTree
func _init():
    var root_n = Node3D.new()
    root_n.name = "InteropRoot"
    var mesh_n = MeshInstance3D.new()
    mesh_n.name = "InteropBox"
    mesh_n.position = Vector3(1.5, 2.25, -3.0)
    mesh_n.mesh = BoxMesh.new()
    var mat = StandardMaterial3D.new()
    mat.roughness = 0.35
    mat.metallic = 0.75
    mat.albedo_color = Color(0.2, 0.6, 0.9, 1.0)
    mesh_n.material_override = mat
    root_n.add_child(mesh_n)
    mesh_n.owner = root_n
    var ps = PackedScene.new()
    assert(ps.pack(root_n) == OK)
    assert(ResourceSaver.save(ps, "res://stock_scene.scn") == OK)
    assert(ResourceSaver.save(mat, "res://stock_mat.res") == OK)
    root_n.free()
    print("SEED_SCN_RES_OK")
    quit(0)
"""
    interop_scn_res_gd = r"""extends SceneTree
func _init():
    var ps = ResourceLoader.load("res://stock_scene.scn", "", ResourceLoader.CACHE_MODE_IGNORE)
    var mat = ResourceLoader.load("res://stock_mat.res", "", ResourceLoader.CACHE_MODE_IGNORE)
    var ok_ps = ps is PackedScene
    var inst = ps.instantiate() if ok_ps else null
    var box = inst.get_node("InteropBox") if inst != null and inst.has_node("InteropBox") else null
    var ok_mat = mat is StandardMaterial3D
    print("LOAD_STOCK scn=%s root=%s box=%s pos=%s mat=%s r=%.2f m=%.2f" % [
        str(ok_ps),
        inst.name if inst else "null",
        box.get_class() if box else "null",
        str(box.position.snapped(Vector3(0.01, 0.01, 0.01))) if box else "null",
        str(ok_mat),
        mat.roughness if ok_mat else -1.0,
        mat.metallic if ok_mat else -1.0,
    ])
    if inst != null:
        inst.free()
    # Now author a fresh binary .scn and .res that stock Godot will cross-load
    var out_root = Node2D.new()
    out_root.name = "SubRoot"
    var child = Node2D.new()
    child.name = "SubChild"
    child.position = Vector2(42.5, 19.25)
    out_root.add_child(child)
    child.owner = out_root
    var out_ps = PackedScene.new()
    var err_pack = out_ps.pack(out_root)
    var err_scn = ResourceSaver.save(out_ps, "res://sub_out.scn")
    var out_mat = StandardMaterial3D.new()
    out_mat.roughness = 0.25
    out_mat.metallic = 0.50
    var err_res = ResourceSaver.save(out_mat, "res://sub_out.res")
    out_root.free()
    print("SAVE_SUB pack=%d scn=%d res=%d" % [err_pack, err_scn, err_res])
    quit(0)
"""
    cases.append({
        "id": "classdb/cross_interop_binary_scn_res",
        "family": "classdb_sweep",
        "mode": "gdscript",
        "expect_rc": 0,
        "require_stdout": ["LOAD_STOCK scn=true", "SAVE_SUB pack=0 scn=0 res=0"],
        "seed_gold": {
            "id": "seed/binary_scn_res",
            "family": "classdb_sweep",
            "mode": "gdscript",
            "files": {
                "project.godot": 'config_version=5\n[application]\nconfig/name="SeedScnRes"\n',
                "seed.gd": seed_scn_res_gd,
            },
            "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://seed.gd"],
        },
        "files": {
            "project.godot": 'config_version=5\n[application]\nconfig/name="InteropScnRes"\n',
            "test.gd": interop_scn_res_gd,
        },
        "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://test.gd"],
    })

    # 2. Bidirectional glTF / GLB exchange with stock Godot
    seed_glb_gd = r"""extends SceneTree
func _init():
    var root_n = Node3D.new()
    root_n.name = "StockGltfRoot"
    var mi = MeshInstance3D.new()
    mi.name = "StockCube"
    mi.position = Vector3(2.0, 1.0, -1.5)
    mi.mesh = BoxMesh.new()
    root_n.add_child(mi)
    var doc = GLTFDocument.new()
    var st = GLTFState.new()
    assert(doc.append_from_scene(root_n, st) == OK)
    assert(doc.write_to_filesystem(st, ProjectSettings.globalize_path("res://stock_model.glb")) == OK)
    root_n.free()
    print("SEED_GLB_OK")
    quit(0)
"""
    interop_glb_gd = r"""extends SceneTree
func _init():
    var doc = GLTFDocument.new()
    var st = GLTFState.new()
    var err_in = doc.append_from_file(ProjectSettings.globalize_path("res://stock_model.glb"), st)
    var sc = doc.generate_scene(st) if err_in == OK else null
    print("GLB_IN err=%d nodes=%d meshes=%d root=%s" % [
        err_in,
        st.get_nodes().size(),
        st.get_meshes().size(),
        sc.name if sc else "null",
    ])
    if sc != null:
        sc.free()
    # Export a new GLB scene that stock Godot will independently load and verify
    var out_root = Node3D.new()
    out_root.name = "SubGltfRoot"
    var cyl = MeshInstance3D.new()
    cyl.name = "SubPillar"
    cyl.position = Vector3(-1.0, 0.5, 3.0)
    cyl.mesh = CylinderMesh.new()
    out_root.add_child(cyl)
    var doc2 = GLTFDocument.new()
    var st2 = GLTFState.new()
    var err_app = doc2.append_from_scene(out_root, st2)
    var err_w = doc2.write_to_filesystem(st2, ProjectSettings.globalize_path("res://sub_model.glb"))
    out_root.free()
    print("GLB_OUT app=%d write=%d" % [err_app, err_w])
    quit(0)
"""
    cases.append({
        "id": "nav_csg_mesh/cross_interop_gltf_glb",
        "family": "nav_csg_mesh",
        "mode": "gdscript",
        "expect_rc": 0,
        "require_stdout": ["GLB_IN err=0", "GLB_OUT app=0 write=0"],
        "seed_gold": {
            "id": "seed/gltf_glb",
            "family": "nav_csg_mesh",
            "mode": "gdscript",
            "files": {
                "project.godot": 'config_version=5\n[application]\nconfig/name="SeedGlb"\n',
                "seed.gd": seed_glb_gd,
            },
            "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://seed.gd"],
        },
        "files": {
            "project.godot": 'config_version=5\n[application]\nconfig/name="InteropGlb"\n',
            "test.gd": interop_glb_gd,
        },
        "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://test.gd"],
    })

    # 2b. Standalone text .gltf with external .bin companion buffer (bidirectional stock <-> sub exchange)
    seed_gltf_gd = r"""extends SceneTree
func _init():
    var root_n = Node3D.new()
    root_n.name = "StockTextGltf"
    var mi = MeshInstance3D.new()
    mi.name = "StockSphere"
    mi.position = Vector3(-1.5, 1.0, 2.0)
    mi.mesh = SphereMesh.new()
    var mat = StandardMaterial3D.new()
    mat.roughness = 0.4
    mat.metallic = 0.25
    mi.material_override = mat
    root_n.add_child(mi)
    var doc = GLTFDocument.new()
    var st = GLTFState.new()
    assert(doc.append_from_scene(root_n, st) == OK)
    assert(doc.write_to_filesystem(st, ProjectSettings.globalize_path("res://stock_text.gltf")) == OK)
    root_n.free()
    print("SEED_GLTF_TEXT_OK")
    quit(0)
"""
    interop_gltf_gd = r"""extends SceneTree
func _init():
    var doc = GLTFDocument.new()
    var st = GLTFState.new()
    var err_in = doc.append_from_file(ProjectSettings.globalize_path("res://stock_text.gltf"), st)
    var sc = doc.generate_scene(st) if err_in == OK else null
    var sp = sc.find_child("StockSphere", true, false) if sc != null else null
    var vcnt := 0
    if sp is MeshInstance3D and sp.mesh != null and sp.mesh.get_surface_count() > 0:
        var arr = sp.mesh.surface_get_arrays(0)
        if arr.size() > Mesh.ARRAY_VERTEX and arr[Mesh.ARRAY_VERTEX] != null:
            vcnt = arr[Mesh.ARRAY_VERTEX].size()
    print("GLTF_TEXT_IN err=%d nodes=%d meshes=%d verts=%d" % [err_in, st.get_nodes().size(), st.get_meshes().size(), vcnt])
    if sc != null:
        sc.free()
    var out_root = Node3D.new()
    out_root.name = "SubTextGltf"
    var prism = MeshInstance3D.new()
    prism.name = "SubPrism"
    prism.position = Vector3(0.5, 2.0, -2.5)
    prism.mesh = PrismMesh.new()
    out_root.add_child(prism)
    var doc2 = GLTFDocument.new()
    var st2 = GLTFState.new()
    var err_app = doc2.append_from_scene(out_root, st2)
    var err_w = doc2.write_to_filesystem(st2, ProjectSettings.globalize_path("res://sub_text.gltf"))
    out_root.free()
    print("GLTF_TEXT_OUT app=%d write=%d" % [err_app, err_w])
    quit(0)
"""
    cases.append({
        "id": "nav_csg_mesh/cross_interop_gltf_text_companion",
        "family": "nav_csg_mesh",
        "mode": "gdscript",
        "expect_rc": 0,
        "require_stdout": ["GLTF_TEXT_IN err=0", "GLTF_TEXT_OUT app=0 write=0"],
        "seed_gold": {
            "id": "seed/gltf_text",
            "family": "nav_csg_mesh",
            "mode": "gdscript",
            "files": {
                "project.godot": 'config_version=5\n[application]\nconfig/name="SeedGltfText"\n',
                "seed.gd": seed_gltf_gd,
            },
            "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://seed.gd"],
        },
        "files": {
            "project.godot": 'config_version=5\n[application]\nconfig/name="InteropGltfText"\n',
            "test.gd": interop_gltf_gd,
        },
        "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://test.gd"],
    })

    # 2c. Project asset --import of standalone .gltf (with companion .bin + texture) -> PackedScene instantiation
    seed_gltf_imp_gd = r"""extends SceneTree
func _init():
    var root_n = Node3D.new()
    root_n.name = "ImportGltfAsset"
    var mi = MeshInstance3D.new()
    mi.name = "AssetBox"
    mi.position = Vector3(1.0, 0.5, -2.0)
    mi.mesh = BoxMesh.new()
    var img = Image.create(16, 16, false, Image.FORMAT_RGBA8)
    img.fill(Color(0.15, 0.75, 0.35, 1.0))
    var mat = StandardMaterial3D.new()
    mat.albedo_texture = ImageTexture.create_from_image(img)
    mat.roughness = 0.5
    mi.material_override = mat
    root_n.add_child(mi)
    var doc = GLTFDocument.new()
    var st = GLTFState.new()
    assert(doc.append_from_scene(root_n, st) == OK)
    assert(doc.write_to_filesystem(st, ProjectSettings.globalize_path("res://asset.gltf")) == OK)
    root_n.free()
    print("SEED_GLTF_IMPORT_OK")
    quit(0)
"""
    verify_gltf_imp_gd = r"""extends SceneTree
func _init():
    var ps = ResourceLoader.load("res://asset.gltf")
    var ok_ps = ps is PackedScene
    var inst = ps.instantiate() if ok_ps else null
    var mi = inst.find_child("AssetBox", true, false) if inst != null else null
    var vcnt := 0
    if mi is MeshInstance3D and mi.mesh != null and mi.mesh.get_surface_count() > 0:
        var arr = mi.mesh.surface_get_arrays(0)
        if arr.size() > Mesh.ARRAY_VERTEX and arr[Mesh.ARRAY_VERTEX] != null:
            vcnt = arr[Mesh.ARRAY_VERTEX].size()
    print("GLTF_IMPORT_OK ps=%s node=%s verts=%d" % [str(ok_ps), mi.name if mi else "null", vcnt])
    if inst != null:
        inst.free()
    quit(0)
"""
    cases.append({
        "id": "cli/import_gltf_project_asset",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "expect_rc": 0,
        "require_stdout": ["GLTF_IMPORT_OK ps=true node=AssetBox"],
        "collect_import_products": True,
        "seed_gold": {
            "id": "seed/gltf_import_asset",
            "family": "cli_pack_mutate",
            "mode": "gdscript",
            "files": {
                "project.godot": 'config_version=5\n[application]\nconfig/name="SeedGltfImp"\n',
                "seed.gd": seed_gltf_imp_gd,
            },
            "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://seed.gd"],
        },
        "files": {
            "project.godot": 'config_version=5\n[application]\nconfig/name="GltfImportProj"\n',
            "verify.gd": verify_gltf_imp_gd,
        },
        "pre_args": ["--headless", "--path", "{WORK}", "--import", "--quit"],
        "args": ["--headless", "--quit", "--path", "{WORK}", "--script", "res://verify.gd"],
    })

    # 3. Launch a stock-exported .pck with ZERO loose source files (--main-pack)
    pack_main_tscn = (
        '[gd_scene load_steps=2 format=3]\n\n'
        '[ext_resource type="Script" path="res://main.gd" id="1_pck"]\n\n'
        '[node name="PackMain" type="Node"]\n'
        'script = ExtResource("1_pck")\n'
    )
    pack_main_gd = (
        "extends Node\n"
        "func _ready():\n"
        '\tvar txt = FileAccess.get_file_as_string("res://payload.json")\n'
        '\tvar parsed = JSON.parse_string(txt)\n'
        '\tprint("MAIN_PACK_BOOT_OK key=%s sum=%d" % [str(parsed.get("tag", "")), int(parsed.get("a", 0)) + int(parsed.get("b", 0))])\n'
        "\tget_tree().quit(0)\n"
    )
    cases.append({
        "id": "cli/launch_stock_main_pack",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "expect_rc": 0,
        "require_stdout": ["MAIN_PACK_BOOT_OK key=godot48 sum=11"],
        "seed_gold": {
            "id": "seed/main_pack",
            "family": "cli_pack_mutate",
            "mode": "cli",
            "files": {
                "project.godot": 'config_version=5\n[application]\nconfig/name="PackBoot"\nrun/main_scene="res://main.tscn"\n',
                "main.tscn": pack_main_tscn,
                "main.gd": pack_main_gd,
                "payload.json": '{"tag": "godot48", "a": 4, "b": 7}\n',
                "export_presets.cfg": (
                    '[preset.0]\nname="Linux"\nplatform="Linux"\nrunnable=true\n'
                    'export_filter="all_resources"\nexport_path="stock_game.pck"\n[preset.0.options]\n'
                ),
            },
            "args": ["--headless", "--path", "{WORK}", "--export-pack", "Linux", "{WORK}/stock_game.pck"],
        },
        "files": {},
        "args": ["--headless", "--quit", "--main-pack", "{WORK}/stock_game.pck"],
    })

    # 4. Audio asset import via --import + imported resource playback via --write-movie WAV
    wav_play_tscn = (
        '[gd_scene load_steps=2 format=3]\n\n'
        '[ext_resource type="Script" path="res://main.gd" id="1_wav"]\n\n'
        '[node name="Root" type="Node"]\n'
        'script = ExtResource("1_wav")\n'
    )
    wav_play_gd = r"""extends Node
func _ready():
    var stream = ResourceLoader.load("res://beep.wav")
    print("IMPORT_WAV_OK loaded=%s cls=%s" % [str(stream != null), stream.get_class() if stream else "null"])
    var asp = AudioStreamPlayer.new()
    asp.stream = stream
    add_child(asp)
    asp.play()
"""
    cases.append({
        "id": "audio_dsp/import_wav_and_play",
        "family": "audio_dsp",
        "mode": "movie_gl",
        "expect_rc": 0,
        "require_stdout": ["IMPORT_WAV_OK loaded=true cls=AudioStreamWAV"],
        "require_non_silent_wav": True,
        "files": {
            "project.godot": (
                'config_version=5\n[application]\nconfig/name="ImportWav"\nrun/main_scene="res://main.tscn"\n'
                '[display]\nwindow/size/viewport_width=64\nwindow/size/viewport_height=64\n'
                '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
                'renderer/rendering_method.mobile="gl_compatibility"\n'
            ),
            "beep.wav": _make_pcm_wav_b64(523.25, 22050, 0.25),
            "main.tscn": wav_play_tscn,
            "main.gd": wav_play_gd,
        },
        "pre_args": ["--headless", "--path", "{WORK}", "--import", "--quit"],
        "args": [
            "--rendering-driver", "opengl3",
            "--path", "{WORK}",
            "--write-movie", "{WORK}/frame.png",
            "--fixed-fps", "30",
            "--quit-after", "6",
        ],
    })

    # 5. Real X11 keyboard + pointer event delivery to a running game window (InputMap + Button + LineEdit)
    x11_game_tscn = (
        '[gd_scene load_steps=2 format=3]\n\n'
        '[ext_resource type="Script" path="res://main.gd" id="1_x11"]\n\n'
        '[node name="Root" type="Control"]\n'
        'layout_mode = 3\n'
        'anchors_preset = 15\n'
        'script = ExtResource("1_x11")\n'
    )
    x11_game_gd = r"""extends Control
var btn_clicks := 0
var fire_presses := 0
var edit: LineEdit
var elapsed := 0.0
var done := false

func _ready():
    if not InputMap.has_action("fire"):
        InputMap.add_action("fire")
    var ev = InputEventKey.new()
    ev.keycode = KEY_F
    InputMap.action_add_event("fire", ev)

    var btn = Button.new()
    btn.text = "ClickMe"
    btn.position = Vector2(20, 20)
    btn.size = Vector2(140, 48)
    btn.pressed.connect(func(): btn_clicks += 1)
    add_child(btn)

    edit = LineEdit.new()
    edit.position = Vector2(20, 90)
    edit.size = Vector2(240, 40)
    add_child(edit)

func _input(event: InputEvent):
    if event.is_action_pressed("fire") and not edit.has_focus():
        fire_presses += 1

func _process(delta):
    elapsed += delta
    if not done and btn_clicks >= 1 and fire_presses >= 1 and edit.text.length() == 4:
        done = true
        print("X11_INPUT_OK clicks=%d fire=%d text=%s" % [btn_clicks, fire_presses, edit.text])
        get_tree().quit(0)
    elif elapsed > 12.0 and not done:
        done = true
        print("X11_INPUT_TIMEOUT clicks=%d fire=%d text=%s" % [btn_clicks, fire_presses, edit.text])
        get_tree().quit(1)
"""
    cases.append({
        "id": "gui_controls/x11_game_input_focus",
        "family": "gui_controls",
        "mode": "game_x11",
        "expect_rc": 0,
        "require_stdout": ["X11_INPUT_OK clicks=1 fire=1 text="],
        "files": {
            "project.godot": (
                'config_version=5\n[application]\nconfig/name="X11InputGame"\nrun/main_scene="res://main.tscn"\n'
                '[display]\nwindow/size/viewport_width=320\nwindow/size/viewport_height=200\n'
                '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
                'renderer/rendering_method.mobile="gl_compatibility"\n'
            ),
            "main.tscn": x11_game_tscn,
            "main.gd": x11_game_gd,
        },
        "args": [
            "--rendering-driver", "opengl3",
            "--windowed", "--resolution", "320x200", "--position", "40,40",
            "--path", "{WORK}",
        ],
        "x11_actions": [
            "click 90 44",
            "sleep 0.25",
            "key f",
            "sleep 0.25",
            "click 100 110",
            "sleep 0.25",
            "type {X11_TOKEN}",
            "sleep 0.3",
        ],
    })

    return cases
