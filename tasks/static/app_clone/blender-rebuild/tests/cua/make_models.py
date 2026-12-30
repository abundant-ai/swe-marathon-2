#!/usr/bin/env python3
"""Generate per-trial randomized Blender scenes and params.json for the CUA GUI stage.

Usage:
  make_models.py <gold_blender_bin> <out_dir>
"""
from __future__ import annotations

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
    params = {
        "hero_name": rng.choice(["SculptPiece", "AssetCore", "DisplayMesh", "StageProp"]),
        "bevel_width": round(rng.uniform(0.04, 0.14), 2),
        "bevel_segments": rng.choice([2, 3]),
        "color_rgb": [round(rng.uniform(0.15, 0.9), 2) for _ in range(3)],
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
