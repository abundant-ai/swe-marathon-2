"""Harvest Round 4C: deterministic black-box EditorPlugin / EditorInterface cases
exercising Inspector/EditorProperties, SceneTreeDock, ScriptEditor, ShaderEditor,
ThemeEditor, Animation/TileSet docks, EditorUndoRedoManager, EditorFileSystem, and save_scene."""
from __future__ import annotations

from typing import Any


def build_editor_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    plugin_cfg = (
        '[plugin]\nname="ProbePlugin"\ndescription="Editor API verification"\n'
        'author="Suite"\nversion="1.0"\nscript="plugin.gd"\n'
    )

    rich_script = (
        "extends Node2D\n\n"
        "@export var speed: float = 12.5\n"
        "@export var tint: Color = Color(0.2, 0.6, 0.9, 1.0)\n"
        "@export var label_text: String = \"Hero\"\n\n"
        "func compute(a: int, b: int) -> int:\n"
        "\tvar total := a + b\n"
        "\treturn total * 2\n"
    )

    demo_shader = (
        "shader_type spatial;\n"
        "uniform vec4 albedo_tint : source_color = vec4(0.8, 0.3, 0.2, 1.0);\n"
        "uniform float rough : hint_range(0.0, 1.0) = 0.4;\n"
        "void fragment() {\n"
        "\tALBEDO = albedo_tint.rgb;\n"
        "\tROUGHNESS = rough;\n"
        "}\n"
    )

    rich_scene = (
        '[gd_scene load_steps=6 format=3]\n'
        '[ext_resource type="Script" path="res://rich_script.gd" id="1"]\n'
        '[ext_resource type="Shader" path="res://demo.gdshader" id="2"]\n'
        '[sub_resource type="BoxMesh" id="BoxMesh_00001"]\n'
        '[sub_resource type="StandardMaterial3D" id="StandardMaterial3D_00001"]\n'
        'albedo_color = Color(0.75, 0.25, 0.15, 1)\n'
        '[sub_resource type="ShaderMaterial" id="ShaderMaterial_00001"]\n'
        'shader = ExtResource("2")\n'
        '[node name="RichRoot" type="Node2D"]\n'
        'script = ExtResource("1")\n'
        '[node name="BoxRect" type="ColorRect" parent="."]\n'
        'offset_right = 120.0\n'
        'offset_bottom = 80.0\n'
        'color = Color(0.2, 0.7, 0.4, 1)\n'
        '[node name="Title" type="Label" parent="."]\n'
        'text = "InspectorTest"\n'
        '[node name="Rich" type="RichTextLabel" parent="."]\n'
        'text = "Hello"\n'
        '[node name="Tree" type="Tree" parent="."]\n'
        '[node name="Cam2D" type="Camera2D" parent="."]\n'
        '[node name="Audio" type="AudioStreamPlayer" parent="."]\n'
        '[node name="Anim" type="AnimationPlayer" parent="."]\n'
        '[node name="TileLayer" type="TileMapLayer" parent="."]\n'
        '[node name="Sub3D" type="Node3D" parent="."]\n'
        '[node name="Cube" type="MeshInstance3D" parent="Sub3D"]\n'
        'mesh = SubResource("BoxMesh_00001")\n'
        'surface_material_override/0 = SubResource("StandardMaterial3D_00001")\n'
        '[node name="ShaderCube" type="MeshInstance3D" parent="Sub3D"]\n'
        'mesh = SubResource("BoxMesh_00001")\n'
        'material_override = SubResource("ShaderMaterial_00001")\n'
        '[node name="Sun" type="DirectionalLight3D" parent="Sub3D"]\n'
        '[node name="Cam3D" type="Camera3D" parent="Sub3D"]\n'
        '[node name="Env" type="WorldEnvironment" parent="Sub3D"]\n'
        '[node name="Body3D" type="RigidBody3D" parent="Sub3D"]\n'
        '[node name="Skel" type="Skeleton3D" parent="Sub3D"]\n'
        '[node name="Csg" type="CSGBox3D" parent="Sub3D"]\n'
        '[node name="Grid" type="GridMap" parent="Sub3D"]\n'
        '[node name="Path" type="Path3D" parent="Sub3D"]\n'
    )

    plugin_gd_1 = r"""@tool
extends EditorPlugin

var _ticks := 0
var _done := false

func _process(_delta: float) -> void:
    if _done:
        return
    _ticks += 1
    if _ticks < 8:
        return
    _done = true
    _run_checks()

func _run_checks() -> void:
    var out := PackedStringArray()
    EditorInterface.open_scene_from_path("res://rich_scene.tscn")
    var root_node = EditorInterface.get_edited_scene_root()
    out.append("ROOT=%s" % (root_node.name if root_node else "NULL"))

    # Inspect every node in the tree to exercise EditorInspector & EditorProperties
    var sel = EditorInterface.get_selection()
    var visited := 0
    var stack: Array = []
    if root_node != null:
        stack.append(root_node)
    while not stack.is_empty():
        var n = stack.pop_back()
        visited += 1
        sel.clear()
        sel.add_node(n)
        EditorInterface.edit_node(n)
        EditorInterface.inspect_object(n)
        for c in n.get_children():
            stack.append(c)
    out.append("INSPECTED=%d" % visited)

    # Switch main workspaces
    for ws in ["2D", "3D", "Script", "AssetLib", "2D"]:
        EditorInterface.set_main_screen_editor(ws)
    out.append("WORKSPACES_OK=true")

    # Open GDScript in ScriptEditor + Class Help + Shader in ShaderEditor + Theme in ThemeEditor
    var scr = load("res://rich_script.gd") as Script
    EditorInterface.edit_script(scr, 4, 0)
    var se = EditorInterface.get_script_editor()
    var open_scrs = se.get_open_scripts()
    se.goto_help("class_name:Node")
    se.goto_help("class_name:CharacterBody3D")
    se.goto_help("class_name:AnimationPlayer")
    se.goto_help("class_name:VisualShader")
    out.append("OPEN_SCRIPTS=%d" % open_scrs.size())

    var sh = load("res://demo.gdshader")
    EditorInterface.edit_resource(sh)
    var th = Theme.new()
    th.set_color("font_color", "Label", Color(0.9, 0.8, 0.2))
    EditorInterface.edit_resource(th)
    EditorInterface.select_file("res://rich_scene.tscn")
    var prevs = EditorInterface.make_mesh_previews([BoxMesh.new(), SphereMesh.new()], 64)
    out.append("RESOURCES_EDITED=2 PREVS=%d" % prevs.size())

    # EditorUndoRedoManager create/commit/undo/redo
    var box = root_node.get_node("BoxRect") if root_node else null
    if box:
        var ur = get_undo_redo()
        ur.create_action("MoveBox")
        ur.add_do_property(box, "position", Vector2(77, 88))
        ur.add_undo_property(box, "position", box.position)
        ur.commit_action()
        var p_do = box.position
        var hid = ur.get_object_history_id(box)
        var hur = ur.get_history_undo_redo(hid)
        hur.undo()
        var p_un = box.position
        hur.redo()
        var p_re = box.position
        out.append("UNDOREDO do=%s un=%s re=%s" % [str(p_do), str(p_un), str(p_re)])

    # EditorCommandPalette + EditorSettings + EditorFileSystem
    var cp = EditorInterface.get_command_palette()
    cp.add_command("ProbeCmd", "probe/cmd", func(): pass)
    cp.remove_command("probe/cmd")
    var es = EditorInterface.get_editor_settings()
    var has_setting = es.has_setting("interface/editor/main_font_size")
    var efs = EditorInterface.get_resource_filesystem()
    var fs_dir = efs.get_filesystem()
    var fcount = fs_dir.get_file_count() if fs_dir else -1
    EditorInterface.save_scene_as("res://rich_scene_saved.tscn", false)
    EditorInterface.save_scene()
    out.append("META setting=%s files=%d saved=true" % [str(has_setting), fcount])

    var f = FileAccess.open("res://editor_report.txt", FileAccess.WRITE)
    for line in out:
        f.store_line(line)
    f.close()
    EditorInterface.close_scene()
    get_tree().quit(0)
"""

    cases.append({
        "id": "editor_plugins/inspector_script_shader_theme_undoredo",
        "family": "editor_plugins",
        "mode": "editor_gui",
        "files": {
            "project.godot": (
                'config_version=5\n[application]\nconfig/name="EdPlugin1"\n'
                '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
                'renderer/rendering_method.mobile="gl_compatibility"\n'
                '[editor_plugins]\nenabled=PackedStringArray("res://addons/probe/plugin.cfg")\n'
            ),
            "addons/probe/plugin.cfg": plugin_cfg,
            "addons/probe/plugin.gd": plugin_gd_1,
            "rich_script.gd": rich_script,
            "demo.gdshader": demo_shader,
            "rich_scene.tscn": rich_scene,
        },
        "args": [
            "--editor", "--path", "{WORK}", "--rendering-driver", "opengl3",
            "--single-window", "--windowed", "--resolution", "1024x720", "--quit-after", "45",
        ],
    })

    # Second EditorPlugin case: programmatic scene creation, Animation/TileSet inspection, ScriptEditor text ops
    plugin_gd_2 = r"""@tool
extends EditorPlugin

var _ticks := 0
var _done := false

func _process(_delta: float) -> void:
    if _done:
        return
    _ticks += 1
    if _ticks < 8:
        return
    _done = true
    _run_checks()

func _run_checks() -> void:
    var out := PackedStringArray()
    EditorInterface.open_scene_from_path("res://scene3d.tscn")
    var root_node = EditorInterface.get_edited_scene_root()

    # Add a new child node with UndoRedo and save as new scene
    var new_lbl = Label3D.new()
    new_lbl.name = "AddedTag"
    new_lbl.text = "EditorBuilt"
    new_lbl.position = Vector3(1, 2, 0)
    var ur = get_undo_redo()
    ur.create_action("AddLabel3D")
    ur.add_do_method(root_node, "add_child", new_lbl, true)
    ur.add_do_property(new_lbl, "owner", root_node)
    ur.add_undo_method(root_node, "remove_child", new_lbl)
    ur.commit_action()
    out.append("HAS_ADDED=%s" % str(root_node.has_node("AddedTag")))

    # Inspect AnimationPlayer + Animation + TileSet + Curve + Gradient + StyleBoxFlat + Environment
    var anim_p = root_node.get_node("Anim") as AnimationPlayer
    var anim = Animation.new(); anim.length = 1.0
    var tidx = anim.add_track(Animation.TYPE_VALUE)
    anim.track_set_path(tidx, NodePath("AddedTag:position"))
    anim.track_insert_key(tidx, 0.0, Vector3(0, 0, 0))
    anim.track_insert_key(tidx, 1.0, Vector3(2, 3, 0))
    var lib = AnimationLibrary.new(); lib.add_animation("slide", anim)
    anim_p.add_animation_library("", lib)
    EditorInterface.edit_node(anim_p)
    EditorInterface.inspect_object(anim)

    var ts = TileSet.new()
    EditorInterface.edit_resource(ts)
    var curv = Curve.new(); curv.add_point(Vector2(0, 0)); curv.add_point(Vector2(1, 1))
    EditorInterface.edit_resource(curv)
    var grad = Gradient.new()
    EditorInterface.edit_resource(grad)
    var sb = StyleBoxFlat.new(); sb.bg_color = Color(0.2, 0.3, 0.5)
    EditorInterface.edit_resource(sb)
    var env = Environment.new(); env.glow_enabled = true
    EditorInterface.edit_resource(env)

    # Open script in ScriptEditor and exercise its CodeEdit
    var scr = load("res://helper.gd") as Script
    EditorInterface.edit_script(scr, 2, 0)
    var se = EditorInterface.get_script_editor()
    var cur_ed = se.get_current_editor()
    var base_ed = cur_ed.get_base_editor() if cur_ed else null
    if base_ed is CodeEdit:
        base_ed.set_caret_line(2)
        base_ed.set_caret_column(10)
        base_ed.request_code_completion(true)
        out.append("CODE_EDIT_LINES=%d" % base_ed.get_line_count())

    EditorInterface.save_scene_as("res://scene3d_saved.tscn", false)
    EditorInterface.save_scene()
    out.append("SAVE_AS=ok")
    var f = FileAccess.open("res://editor_3d_report.txt", FileAccess.WRITE)
    for line in out:
        f.store_line(line)
    f.close()
    EditorInterface.close_scene()
    get_tree().quit(0)
"""

    cases.append({
        "id": "editor_plugins/scene_edit_resources_code_completion",
        "family": "editor_plugins",
        "mode": "editor_gui",
        "files": {
            "project.godot": (
                'config_version=5\n[application]\nconfig/name="EdPlugin2"\n'
                '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
                'renderer/rendering_method.mobile="gl_compatibility"\n'
                '[editor_plugins]\nenabled=PackedStringArray("res://addons/probe/plugin.cfg")\n'
            ),
            "addons/probe/plugin.cfg": plugin_cfg,
            "addons/probe/plugin.gd": plugin_gd_2,
            "helper.gd": "extends Node3D\nfunc _ready():\n\tvar v := Vector3.ONE\n\tprint(v.length())\n",
            "scene3d.tscn": (
                '[gd_scene load_steps=2 format=3]\n'
                '[ext_resource type="Script" path="res://helper.gd" id="1"]\n'
                '[node name="Scene3D" type="Node3D"]\nscript = ExtResource("1")\n'
                '[node name="Anim" type="AnimationPlayer" parent="."]\n'
            ),
        },
        "args": [
            "--editor", "--path", "{WORK}", "--rendering-driver", "opengl3",
            "--single-window", "--windowed", "--resolution", "1024x720", "--quit-after", "45",
        ],
    })

    return cases
