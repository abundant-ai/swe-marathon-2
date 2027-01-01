#!/usr/bin/env python3
"""Generate per-trial randomized Blender scenes and params.json for the CUA GUI stage.

Usage:
  make_models.py <gold_blender_bin> <out_dir>
"""
from __future__ import annotations

import colorsys
import json
import random
import subprocess
import sys
from pathlib import Path


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(f"usage: {sys.argv[0]} <gold_blender> <out_dir>")
    gold = Path(sys.argv[1])
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)

    rng = random.SystemRandom()
    # Generate a reliably chromatic hero color (high saturation) so grayscale/BW saves are always distinct
    cr, cg, cb = colorsys.hsv_to_rgb(rng.uniform(0.0, 1.0), rng.uniform(0.75, 0.95), rng.uniform(0.68, 0.90))
    params = {
        "hero_name": rng.choice(["SculptPiece", "AssetCore", "DisplayMesh", "StageProp"]),
        "bevel_width": round(rng.uniform(0.04, 0.14), 2),
        "bevel_segments": rng.choice([2, 3]),
        "color_rgb": [round(cr, 2), round(cg, 2), round(cb, 2)],
        "anim_mid_frame": rng.choice([8, 12, 16]),
        "anim_end_x": round(rng.uniform(2.0, 4.5), 1),
        "move_x": round(rng.uniform(1.2, 2.8), 1),
        "rot_z": rng.choice([30, 45, 60]),
    }

    gen_py = out / "_gen.py"
    gen_py.write_text(
        f"""
import bpy, os

p = {json.dumps(params)}
out = {json.dumps(str(out))}

# 1. hero.blend: torus + cube with material, camera, light
bpy.ops.wm.read_factory_settings(use_empty=False)
bpy.ops.object.select_all(action='DESELECT')
bpy.data.objects["Cube"].select_set(True)
bpy.ops.object.delete()
bpy.ops.mesh.primitive_torus_add(location=(0, 0, 0.5))
hero = bpy.context.active_object
hero.name = p["hero_name"]
mat = bpy.data.materials.new("HeroMat")
mat.use_nodes = True
bsdf = mat.node_tree.nodes["Principled BSDF"]
bsdf.inputs["Base Color"].default_value = (*p["color_rgb"], 1.0)
bsdf.inputs["Metallic"].default_value = 0.6
bsdf.inputs["Roughness"].default_value = 0.3
hero.data.materials.append(mat)
sc = bpy.context.scene
sc.render.engine = 'CYCLES'
sc.cycles.device = 'CPU'
sc.cycles.samples = 8
sc.cycles.use_denoising = False
sc.cycles.seed = 42
sc.render.resolution_x = 320
sc.render.resolution_y = 240
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "hero.blend"))

# 2. anim.blend: keyframed cube moving along X
bpy.ops.wm.read_factory_settings(use_empty=False)
cube = bpy.data.objects["Cube"]
cube.location = (0.0, 0.0, 0.0)
cube.keyframe_insert("location", frame=1)
cube.location = (p["anim_end_x"], 0.0, 1.0)
cube.keyframe_insert("location", frame=24)
bpy.context.scene.frame_end = 24
bpy.context.scene.frame_set(1)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "anim.blend"))

# 3. part.obj: cone + icosphere export
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cone_add(location=(-1.0, 0.0, 0.5))
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, location=(1.2, 0.0, 0.5))
bpy.ops.wm.obj_export(filepath=os.path.join(out, "part.obj"))

# 4. paint.blend: UV-mapped cube with packed white PaintTex + local PaintDraw brush asset
bpy.ops.wm.read_factory_settings(use_empty=False)
cube = bpy.data.objects["Cube"]
img = bpy.data.images.new("PaintTex", width=256, height=256)
img.pixels = [0.92, 0.92, 0.92, 1.0] * (256 * 256)
img.pack()
mat = bpy.data.materials.new("PaintMat")
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes["Principled BSDF"]
tex_node = nt.nodes.new("ShaderNodeTexImage")
tex_node.image = img
nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
nt.nodes.active = tex_node
cube.data.materials.clear()
cube.data.materials.append(mat)
tb = bpy.data.brushes.new("PaintDraw", mode='TEXTURE_PAINT')
tb.color = (0.05, 0.05, 0.05)
tb.strength = 1.0
tb.size = 24
tb.use_fake_user = True
tb.asset_mark()
bpy.context.scene.tool_settings.image_paint.brush = tb
bpy.context.scene.tool_settings.unified_paint_settings.size = 24
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "paint.blend"))

# 5. sculpt.blend: smooth subdivided sphere with local SculptDraw brush asset for CUA sculpt strokes
bpy.ops.wm.read_factory_settings(use_empty=False)
bpy.ops.object.select_all(action='DESELECT')
bpy.data.objects["Cube"].select_set(True)
bpy.ops.object.delete()
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=1.5, location=(0, 0, 0.5))
sc_obj = bpy.context.active_object
sc_obj.name = p["hero_name"]
for poly in sc_obj.data.polygons:
    poly.use_smooth = True
sb = bpy.data.brushes.new("SculptDraw", mode='SCULPT')
if hasattr(sb, "sculpt_brush_type"):
    sb.sculpt_brush_type = 'DRAW'
sb.size = 75
sb.strength = 0.85
sb.use_fake_user = True
sb.asset_mark()
bpy.context.scene.tool_settings.sculpt.brush = sb
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "sculpt.blend"))

# 6. transform.blend: visibly asymmetric mesh (torus + prominent +X pointer fin) for Z-rotation visibility
bpy.ops.wm.read_factory_settings(use_empty=False)
bpy.ops.object.select_all(action='DESELECT')
bpy.data.objects["Cube"].select_set(True)
bpy.ops.object.delete()
bpy.ops.mesh.primitive_torus_add(location=(0, 0, 0.5))
torus = bpy.context.active_object
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.5, 0, 0.5))
fin = bpy.context.active_object
fin.scale = (1.1, 0.25, 0.35)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
bpy.ops.object.select_all(action='DESELECT')
fin.select_set(True)
torus.select_set(True)
bpy.context.view_layer.objects.active = torus
bpy.ops.object.join()
torus.name = p["hero_name"]
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "transform.blend"))
""",
        encoding="utf-8",
    )

    r = subprocess.run(
        [str(gold), "-b", "--factory-startup", "-noaudio", "--threads", "1", "--python-exit-code", "1", "--python", str(gen_py)],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    gen_py.unlink(missing_ok=True)
    if r.returncode != 0:
        raise RuntimeError(f"make_models failed (rc={r.returncode}):\n{r.stdout}\n{r.stderr}")

    (out / "params.json").write_text(json.dumps(params, indent=2, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
