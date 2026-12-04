"""Generate the original editable construction-site reference in headless Blender."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from site_crossing import install_crossing
from site_geometry import palette
from site_vehicles import crane, dump_truck, excavator, mixer
from site_works import crew, foundation, supplies, terrain


def aim(obj: bpy.types.Object, target: tuple[float, float, float]) -> None:
    """Orient a Blender camera or light at a world-space coordinate."""
    obj.rotation_euler = (
        (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
    )


def finish(path: Path) -> None:
    """Install daylight, an overview camera and a useful opening view, then save the native file."""
    s = bpy.context.scene
    s.frame_start = 1
    s.frame_end = 241
    s.timeline_markers.new("Set-up and approach", frame=1)
    s.timeline_markers.new("Lift, tip and discharge", frame=81)
    s.frame_set(1)
    s.unit_settings.system = "METRIC"
    s.unit_settings.scale_length = 1
    s.render.engine = "CYCLES"
    s.cycles.samples = 192
    s.cycles.use_adaptive_sampling = True
    s.cycles.adaptive_min_samples = 24
    s.cycles.adaptive_threshold = 0.025
    s.cycles.use_denoising = False
    s.render.resolution_x = 1200
    s.render.resolution_y = 900
    s.render.resolution_percentage = 100
    world = bpy.data.worlds.new("Bright overcast sky")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (
        0.73,
        0.83,
        0.91,
        1,
    )
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.72
    s.world = world
    light = bpy.data.lights.new("Warm site daylight", "SUN")
    light.energy = 3.0
    light.angle = math.radians(5)
    light.color = (1, 0.91, 0.76)
    sun = bpy.data.objects.new("Sun | south west", light)
    s.collection.objects.link(sun)
    sun.location = (-29, -24, 40)
    aim(sun, (0, 0, 0))
    for f in (1, 100):
        sun.keyframe_insert("rotation_euler", frame=f)
        light.keyframe_insert("angle", frame=f)
    sun.rotation_euler = Vector((5, 8, -30)).to_track_quat("-Z", "Y").to_euler()
    sun.keyframe_insert("rotation_euler", frame=101)
    light.angle = math.radians(0.55)
    light.keyframe_insert("angle", frame=101)
    camera = bpy.data.cameras.new("Site overview camera")
    view = bpy.data.objects.new("Camera | site overview", camera)
    s.collection.objects.link(view)
    view.location = (28, -53, 39)
    aim(view, (0, 0, 1.5))
    camera.type = "ORTHO"
    camera.ortho_scale = 61
    camera.clip_end = 500
    s.camera = view
    for area in bpy.context.screen.areas if bpy.context.screen else []:
        if area.type == "VIEW_3D":
            region = area.spaces.active.region_3d
            region.view_distance = 57
            region.view_location = (0, 0, 1.5)
            region.view_rotation = view.rotation_euler.to_quaternion()
            area.spaces.active.shading.color_type = "MATERIAL"
    path.parent.mkdir(parents=True, exist_ok=True)
    s.frame_set(1)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)


@dataclass(frozen=True)
class OracleContext:
    """Location in the artist workspace where the finished native file belongs."""

    output_file: Path


def oracle(context: OracleContext) -> None:
    """Build and save the complete construction site using the artist environment.

    Args:
        context: Destination of the editable Blender file.

    Raises:
        RuntimeError: Blender cannot create an assembly or save the scene.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    palette()
    terrain()
    excavator()
    dump_truck()
    crane_parts = crane()
    mixer()
    foundation()
    supplies()
    crew()
    install_crossing(*crane_parts)
    finish(context.output_file)


if __name__ == "__main__":
    target = (
        Path(sys.argv[sys.argv.index("--") + 1])
        if "--" in sys.argv
        else Path("/app/construction-site.blend")
    )
    oracle(OracleContext(target))
