"""Run in Blender: blender -b --python-exit-code 1 --python check_render_settings.py -- OUTPUT."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector
from PIL import Image, ImageChops, ImageStat

TESTS = Path(__file__).resolve().parents[1] / "tests"
sys.path.insert(0, str(TESTS))
from render_scene import copy_color_management, render

VIEWS = {v["id"]: v for v in json.loads((TESTS / "views.json").read_text())}


def cube(
    name: str, center: tuple[float, float, float], size: tuple[float, float, float]
) -> bpy.types.Object:
    """Build a real solid at the supplied position and dimensions, in metres."""
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    return obj


def build_fixture(path: Path, custom: bool) -> None:
    """Save parked supports and frame-swapped upper parts, viewed under a calibrated sky.

    Args:
        path: Local output for a genuine Blender project.
        custom: Use a different display, view transform, look, animated exposure, gamma and RGB curves.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    world = bpy.data.worlds.new("Sky")
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.18, 0.38, 0.61, 1)
    cube("ground", (0, 0, -0.5), (48, 36, 1))
    cube("chassis", (-12, -7, 0.65), (5, 2.5, 1.3))
    low = cube("lower arm", (-13, -7, 2.5), (2, 2, 2))
    high = cube("upper arm", (-10, -7, 5), (2, 2, 2))
    for obj, hide_first in ((low, False), (high, True)):
        for frame, hidden in ((1, hide_first), (81, not hide_first)):
            obj.hide_render = hidden
            obj.keyframe_insert(data_path="hide_render", frame=frame)
            # The author may keep animated work-in-progress parts in the viewport.
            obj.hide_viewport = not hidden
            obj.keyframe_insert(data_path="hide_viewport", frame=frame)
    # Another valid pose representation only keyframes render visibility; the
    # viewport has both solids for editing at every frame.
    cube("parked dumper", (10, -8, 0.65), (5, 2.5, 1.3))
    flat = cube("flat bed", (10, -8, 2.2), (3, 2.5, 1))
    tipped = cube("tipped bed", (9, -8, 3.7), (2, 2.5, 3))
    for obj, hide_first in ((flat, False), (tipped, True)):
        for frame, hidden in ((1, hide_first), (81, not hide_first)):
            obj.hide_render = hidden
            obj.keyframe_insert(data_path="hide_render", frame=frame)
    hidden = bpy.data.collections.new("construction studies")
    scene.collection.children.link(hidden)
    hidden.hide_render = True
    extra = cube("out of shot", (200, 0, 5), (3, 3, 3))
    for collection in list(extra.users_collection):
        collection.objects.unlink(extra)
    hidden.objects.link(extra)
    if custom:
        scene.display_settings.display_device = "Display P3"
        settings = scene.view_settings
        settings.view_transform = "Standard"
        settings.look = "High Contrast"
        settings.gamma = 1.18
        settings.use_curve_mapping = True
        profile = settings.curve_mapping
        profile.black_level = (0.012, 0.013, 0.014)
        profile.white_level = (0.96, 0.97, 0.98)
        profile.extend = "HORIZONTAL"
        for i, curve in enumerate(profile.curves):
            point = curve.points.new(0.4, (0.3, 0.43, 0.49, 0.58)[i])
            point.handle_type = "VECTOR"
        profile.update()
        for frame, exposure in ((1, -1.3), (81, 0.9)):
            settings.exposure = exposure
            settings.keyframe_insert(data_path="exposure", frame=frame)
    scene.frame_set(81)
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def authored_picture(source: Path, view_id: str, output: Path) -> None:
    """Render a camera directly in the saved scene as an independent color witness.

    Args:
        source: Unmodified project, reopened before each observation.
        view_id: Fixed front camera at either pose, or the first crew tile.
        output: Destination for the independent Blender image.
    """
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    scene.frame_set(VIEWS[view_id].get("frame", 1))
    scene.render.engine = "CYCLES"
    sector = view_id == "crew_front_left"
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.samples = 64 if sector else 192
    scene.cycles.adaptive_min_samples = 16 if sector else 24
    scene.cycles.adaptive_threshold = 0.045 if sector else 0.025
    scene.cycles.max_bounces = 8
    scene.cycles.use_denoising = False
    scene.view_layers[0].cycles.use_denoising = False
    camera = bpy.data.cameras.new("author camera")
    obj = bpy.data.objects.new("author camera", camera)
    scene.collection.objects.link(obj)
    scene.camera = obj
    camera.type = "ORTHO"
    camera.clip_start, camera.clip_end = 0.04, 500
    if view_id == "crew_front_left":
        target = Vector(VIEWS[view_id]["target"])
        eye = Vector(VIEWS[view_id]["eyes"][0])
        camera.ortho_scale = VIEWS[view_id]["width"]
        scene.render.resolution_x, scene.render.resolution_y = VIEWS[view_id][
            "panel_pixels"
        ]
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_depth = "8"
    else:
        camera.ortho_scale = VIEWS[view_id]["width"]
        eye, target = Vector(VIEWS[view_id]["eye"]), Vector(VIEWS[view_id]["target"])
        scene.render.resolution_x, scene.render.resolution_y = 704, 528
        scene.render.image_settings.file_format = "JPEG"
        scene.render.image_settings.quality = 88
    obj.location = eye
    obj.rotation_euler = (target - eye).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(output)
    bpy.ops.render.render(write_still=True)


def mean_difference(
    a: Path, b: Path, crop: tuple[int, int, int, int] | None = None
) -> float:
    """Return mean absolute RGB byte error, cropping the second image for tile checks."""
    with Image.open(a) as first, Image.open(b) as second:
        pixels = second.crop(crop) if crop else second
        diff = ImageChops.difference(first.convert("RGB"), pixels.convert("RGB"))
        return sum(ImageStat.Stat(diff).mean) / 3


def check_disjoint_curve_clip() -> None:
    """Check OCIO curve bounds that Blender would clamp if assigned in the wrong order."""
    artist = bpy.data.scenes.new("artist curve clip")
    grader = bpy.data.scenes.new("grader curve clip")
    for scene in (artist, grader):
        scene.view_settings.use_curve_mapping = True
    src, dst = artist.view_settings.curve_mapping, grader.view_settings.curve_mapping
    src.clip_max_x, src.clip_min_x = 3, 2
    src.clip_min_y, src.clip_max_y = -3, -2
    copy_color_management(artist, grader)
    assert (dst.clip_min_x, dst.clip_max_x, dst.clip_min_y, dst.clip_max_y) == (
        2,
        3,
        -3,
        -2,
    )
    bpy.data.scenes.remove(artist)
    bpy.data.scenes.remove(grader)


def run(out: Path) -> None:
    """Check real renders, spatial probes and display encoding against independent images.

    Args:
        out: Fresh local evidence directory, including the projects and reference images.
    Raises:
        AssertionError: A bad pose, missing color transform, double exposure or lost
            geometry exclusion changes the observed native measurements or images.
    """
    out.mkdir(parents=True, exist_ok=True)
    metrics = {}
    check_disjoint_curve_clip()
    for variant in ("default", "custom"):
        blend = out / f"{variant}.blend"
        build_fixture(blend, variant == "custom")
        views = out / variant
        render(blend, views)
        evidence = json.loads((views / "scene.json").read_text())
        assert evidence["saved_frame"] == 81 and evidence["bounds_metres"][1][0] == 24.0
        assert evidence["ground"]["width"] == 48 and evidence["ground"]["depth"] == 36
        assert evidence["editable_machines"]["digger"]
        movement = evidence["pose_geometry"]["digger"]
        assert (
            movement["motion_supported"] and movement["base_changed_fraction"] == 0.0
        ), movement
        dumper = evidence["pose_geometry"]["tipper"]
        assert dumper["motion_supported"] and dumper["base_changed_fraction"] == 0.0, (
            dumper
        )
        metrics[variant] = {"digger_pose": movement, "tipper_pose": dumper}
        for view in ("front", "front_81", "crew_front_left"):
            author = (
                out
                / f"{variant}-{view}-author.{'png' if view == 'crew_front_left' else 'jpg'}"
            )
            authored_picture(blend, view, author)
            crop = (
                (0, 0, *VIEWS[view]["panel_pixels"])
                if view == "crew_front_left"
                else None
            )
            difference = mean_difference(author, views / f"{view}.jpg", crop)
            metrics[variant][view] = difference
            assert difference < (2 if crop else 0.05), (variant, view, difference)
    assert mean_difference(out / "default/front.jpg", out / "custom/front.jpg") > 5
    assert mean_difference(out / "custom/front.jpg", out / "custom/front_81.jpg") > 10
    metrics["neutral_difference"] = mean_difference(
        out / "default/geometry.jpg", out / "custom/geometry.jpg"
    )
    assert metrics["neutral_difference"] == 0, metrics
    (out / "results.json").write_text(json.dumps(metrics, indent=2))
    print("Native render and frame-visibility checks passed", json.dumps(metrics))


if __name__ == "__main__":
    run(Path(sys.argv[sys.argv.index("--") + 1]).resolve())
