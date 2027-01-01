#!/usr/bin/env python3
"""Generate per-trial randomized Godot projects for the CUA editor rubric."""
from __future__ import annotations

import json
import secrets
import struct
import sys
import zlib
from pathlib import Path


def _write_solid_png(path: Path, w: int, h: int, rgba: bytes) -> None:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + rgba * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b""))


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    rng = secrets.SystemRandom()

    title_text = f"Stage-{rng.randint(100, 999)}"
    new_x = rng.randint(95, 165)
    new_y = rng.randint(75, 125)
    added_node = f"Tag_{rng.randint(10, 99)}"
    init_score = rng.randint(10, 95)
    script_val = rng.randint(200, 899)
    project_name = f"Arena_{rng.randint(10, 99)}"
    anim_name = f"slide_{rng.randint(10, 99)}"
    bus_name = f"FX_{rng.randint(10, 99)}"
    help_class = rng.choice(["CharacterBody3D", "RigidBody2D", "AnimationPlayer", "TileMapLayer"])
    dup_name = f"SubLabel_{rng.randint(10, 99)}"
    first_node = f"HeroLabel_{rng.randint(10, 99)}"
    renamed_script = f"logic_{rng.randint(10, 99)}"
    pack_name = f"game_{rng.randint(10, 99)}"
    box_r = round(rng.uniform(0.80, 0.95), 2)
    box_g = round(rng.uniform(0.24, 0.38), 2)
    box_b = round(rng.uniform(0.08, 0.16), 2)
    sh_r = round(rng.uniform(0.10, 0.25), 2)
    sh_g = round(rng.uniform(0.75, 0.95), 2)
    sh_b = round(rng.uniform(0.20, 0.40), 2)

    # 1. demo_2d
    d2 = out / "demo_2d"
    d2.mkdir(parents=True, exist_ok=True)
    (d2 / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="Demo2D"\nrun/main_scene="res://main.tscn"\n\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        'renderer/rendering_method.mobile="gl_compatibility"\n'
    )
    (d2 / "main.gd").write_text(
        "extends Node2D\n\n"
        f"const SCORE_VALUE := {init_score}\n\n"
        "func _ready() -> void:\n"
        "\tprint(\"SCORE=\", SCORE_VALUE)\n"
    )
    (d2 / "main.tscn").write_text(
        '[gd_scene load_steps=2 format=3 uid="uid://cua2dmain0001"]\n\n'
        '[ext_resource type="Script" path="res://main.gd" id="1"]\n\n'
        '[node name="Main" type="Node2D"]\n'
        'script = ExtResource("1")\n\n'
        '[node name="Box" type="ColorRect" parent="."]\n'
        'offset_left = 40.0\n'
        'offset_top = 40.0\n'
        'offset_right = 160.0\n'
        'offset_bottom = 120.0\n'
        f'color = Color({box_r}, {box_g}, {box_b}, 1)\n\n'
        '[node name="Title" type="Label" parent="."]\n'
        'offset_left = 40.0\n'
        'offset_top = 140.0\n'
        'offset_right = 240.0\n'
        'offset_bottom = 170.0\n'
        f'text = "{title_text}"\n'
    )
    (d2 / "alt_scene.tscn").write_text(
        '[gd_scene format=3 uid="uid://cua2daltscn01"]\n\n'
        '[node name="AltMain" type="Node2D"]\n\n'
        '[node name="AltBanner" type="ColorRect" parent="."]\n'
        'offset_left = 40.0\n'
        'offset_top = 40.0\n'
        'offset_right = 220.0\n'
        'offset_bottom = 120.0\n'
        'color = Color(0.20, 0.35, 0.85, 1)\n\n'
        '[node name="AltLabel" type="Label" parent="."]\n'
        'offset_left = 40.0\n'
        'offset_top = 180.0\n'
        'offset_right = 280.0\n'
        'offset_bottom = 210.0\n'
        f'text = "ALT-{title_text}"\n'
    )
    _write_solid_png(d2 / "swatch.png", 16, 16, bytes([48, 160, 224, 255]))

    # 2. demo_3d
    d3 = out / "demo_3d"
    d3.mkdir(parents=True, exist_ok=True)
    (d3 / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="Demo3D"\nrun/main_scene="res://scene3d.tscn"\n\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        'renderer/rendering_method.mobile="gl_compatibility"\n'
    )
    cube_x = round(rng.uniform(-0.55, 0.30), 2)
    (d3 / "scene3d.tscn").write_text(
        '[gd_scene load_steps=5 format=3 uid="uid://cua3dscene001"]\n\n'
        '[sub_resource type="StandardMaterial3D" id="StandardMaterial3D_box01"]\n'
        f'albedo_color = Color({box_r}, {box_g}, {box_b}, 1)\n\n'
        '[sub_resource type="BoxMesh" id="BoxMesh_box01"]\n'
        'material = SubResource("StandardMaterial3D_box01")\n'
        'size = Vector3(1.2, 1.2, 1.2)\n\n'
        '[sub_resource type="StandardMaterial3D" id="StandardMaterial3D_flr01"]\n'
        'albedo_color = Color(0.28, 0.52, 0.72, 1)\n\n'
        '[sub_resource type="PlaneMesh" id="PlaneMesh_flr01"]\n'
        'material = SubResource("StandardMaterial3D_flr01")\n'
        'size = Vector2(8, 8)\n\n'
        '[node name="Scene3D" type="Node3D"]\n\n'
        '[node name="Sun" type="DirectionalLight3D" parent="."]\n'
        'transform = Transform3D(0.866, -0.354, 0.354, 0, 0.707, 0.707, -0.5, -0.612, 0.612, 0, 4, 0)\n'
        'shadow_enabled = true\n\n'
        '[node name="Camera3D" type="Camera3D" parent="."]\n'
        'transform = Transform3D(1, 0, 0, 0, 0.924, 0.383, 0, -0.383, 0.924, 0, 2.0, 4.5)\n\n'
        '[node name="Cube" type="MeshInstance3D" parent="."]\n'
        f'transform = Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, {cube_x}, 0.6, 0)\n'
        'mesh = SubResource("BoxMesh_box01")\n\n'
        '[node name="Floor" type="MeshInstance3D" parent="."]\n'
        'mesh = SubResource("PlaneMesh_flr01")\n'
    )

    # 3. demo_anim (2D scene with AnimationPlayer + track for Animation dock session)
    da = out / "demo_anim"
    da.mkdir(parents=True, exist_ok=True)
    (da / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="DemoAnim"\nrun/main_scene="res://anim_scene.tscn"\n\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        'renderer/rendering_method.mobile="gl_compatibility"\n'
    )
    (da / "anim_scene.tscn").write_text(
        '[gd_scene load_steps=3 format=3 uid="uid://cuaanimscn001"]\n\n'
        '[sub_resource type="Animation" id="Animation_mv001"]\n'
        f'resource_name = "{anim_name}"\n'
        'length = 1.0\n'
        'tracks/0/type = "value"\n'
        'tracks/0/imported = false\n'
        'tracks/0/enabled = true\n'
        'tracks/0/path = NodePath("Mover:position")\n'
        'tracks/0/interp = 1\n'
        'tracks/0/loop_wrap = true\n'
        'tracks/0/keys = {\n'
        '"times": PackedFloat32Array(0, 1),\n'
        '"transitions": PackedFloat32Array(1, 1),\n'
        '"update": 0,\n'
        '"values": [Vector2(40, 60), Vector2(280, 60)]\n'
        '}\n\n'
        '[sub_resource type="AnimationLibrary" id="AnimationLibrary_lb001"]\n'
        '_data = {\n'
        f'&"{anim_name}": SubResource("Animation_mv001")\n'
        '}\n\n'
        '[node name="AnimRoot" type="Node2D"]\n\n'
        '[node name="Mover" type="ColorRect" parent="."]\n'
        'offset_left = 40.0\n'
        'offset_top = 60.0\n'
        'offset_right = 120.0\n'
        'offset_bottom = 120.0\n'
        'color = Color(0.2, 0.75, 0.9, 1)\n\n'
        '[node name="AnimPlayer" type="AnimationPlayer" parent="."]\n'
        'libraries = {\n'
        '&"": SubResource("AnimationLibrary_lb001")\n'
        '}\n'
    )

    # 4. demo_shader (3D scene with external .gdshader for live Shader Editor session)
    ds = out / "demo_shader"
    ds.mkdir(parents=True, exist_ok=True)
    (ds / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="DemoShader"\nrun/main_scene="res://shader_scene.tscn"\n\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        'renderer/rendering_method.mobile="gl_compatibility"\n'
    )
    (ds / "cube.gdshader").write_text(
        "shader_type spatial;\n\n"
        "void fragment() {\n"
        "\tALBEDO = vec3(0.85, 0.15, 0.15);\n"
        "}\n"
    )
    (ds / "shader_scene.tscn").write_text(
        '[gd_scene load_steps=4 format=3 uid="uid://cuashaderscn1"]\n\n'
        '[ext_resource type="Shader" path="res://cube.gdshader" id="1"]\n\n'
        '[sub_resource type="ShaderMaterial" id="ShaderMaterial_sh001"]\n'
        'render_priority = 0\n'
        'shader = ExtResource("1")\n\n'
        '[sub_resource type="BoxMesh" id="BoxMesh_sh001"]\n'
        'size = Vector3(1.6, 1.6, 1.6)\n\n'
        '[node name="ShaderRoot" type="Node3D"]\n\n'
        '[node name="Sun" type="DirectionalLight3D" parent="."]\n'
        'transform = Transform3D(0.866, -0.354, 0.354, 0, 0.707, 0.707, -0.5, -0.612, 0.612, 0, 4, 0)\n\n'
        '[node name="Camera3D" type="Camera3D" parent="."]\n'
        'transform = Transform3D(1, 0, 0, 0, 0.924, 0.383, 0, -0.383, 0.924, 0, 1.8, 4.0)\n\n'
        '[node name="ShaderBox" type="MeshInstance3D" parent="."]\n'
        'mesh = SubResource("BoxMesh_sh001")\n'
        'surface_material_override/0 = SubResource("ShaderMaterial_sh001")\n'
    )

    # 5. demo_empty (minimal project with zero scenes for first-scene creation/save/reopen)
    de = out / "demo_empty"
    de.mkdir(parents=True, exist_ok=True)
    (de / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="EmptyProject"\n\n'
        '[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
        'renderer/rendering_method.mobile="gl_compatibility"\n'
    )

    params = {
        "title_text": title_text,
        "new_x": str(new_x),
        "new_y": str(new_y),
        "new_right": str(new_x + 120),
        "new_bottom": str(new_y + 80),
        "added_node": added_node,
        "init_score": str(init_score),
        "script_val": str(script_val),
        "project_name": project_name,
        "anim_name": anim_name,
        "bus_name": bus_name,
        "help_class": help_class,
        "dup_name": dup_name,
        "first_node": first_node,
        "renamed_script": renamed_script,
        "pack_name": pack_name,
        "shader_rgb": f"vec3({sh_r}, {sh_g}, {sh_b})",
    }
    (out / "params.json").write_text(json.dumps(params, indent=2) + "\n")


if __name__ == "__main__":
    main()
