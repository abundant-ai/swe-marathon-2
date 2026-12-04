"""Build a changed-bay negative and an alternative X-braced positive for width calibration.

Run in authoring Blender with ``-- <final-oracle.blend> <scratch-directory>``.
The references to named structural members here only select source art for the controls.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

TRUSSES = ("North truss", "South truss")


def post_spacing() -> float:
    """Measure the distance in metres between the two inside posts on the north truss.

    Returns:
        The longitudinal spacing of the second and fourth post, determined from
        evaluated mesh vertices in the bridge coordinate frame at the current width.
    """
    graph = bpy.context.evaluated_depsgraph_get()
    frame = bpy.data.objects["Span Control"].matrix_world.inverted()
    centers = []
    for obj in bpy.data.objects["North truss"].children:
        if obj.name.startswith("End or panel post"):
            post = obj.evaluated_get(graph)
            points = post.data.vertices
            centers.append(
                sum((frame @ post.matrix_world @ v.co).x for v in points) / len(points)
            )
    centers.sort()
    assert len(centers) == 5
    return centers[3] - centers[1]


def change_bay_spacing() -> None:
    """Shift the interior stations symmetrically on the wide order, preserving both ends.

    A common longitudinal deformation moves gussets, bolts, posts and braces together.
    Walking width, eye positions, bearings, overall length and the entire nominal
    animation stay correct. The artist's required fixed interior stations move.
    """
    bpy.context.scene.frame_set(149)
    control = bpy.data.objects["Span Control"]
    for truss in TRUSSES:
        for part in bpy.data.objects[truss].children_recursive:
            if part.type != "MESH":
                continue
            part.data = part.data.copy()
            part.shape_key_add(name="Initial fabrication")
            changed = part.shape_key_add(name="Wider fabrication")
            relative = control.matrix_world.inverted() @ part.matrix_world
            local = relative.inverted()
            for vertex in changed.data:
                point = relative @ vertex.co
                point.x += 0.42 * math.sin(math.pi * point.x / 3.0)
                vertex.co = local @ point
            driver = changed.driver_add("value").driver
            variable = driver.variables.new()
            variable.name, variable.type = "w", "SINGLE_PROP"
            variable.targets[0].id = control
            variable.targets[0].data_path = '["clear_width_m"]'
            driver.expression = "(w - 1.6) / 0.4"


def cross_brace() -> None:
    """Install an opposite structural diagonal between existing gussets in each of eight bays.

    Both faces retain their four open bays with low end posts, raking shoulders
    and high middle chords. Adjacent gusset faces hold the two crossing diagonals.
    """
    stations = (-2.96, -1.48, 0.0, 1.48, 2.96)
    heights = (0.69, 1.38, 1.38, 1.38, 0.69)
    for truss in TRUSSES:
        diagonals = sorted(
            (
                part
                for part in bpy.data.objects[truss].children
                if part.name.startswith("Diagonal brace")
            ),
            key=lambda obj: obj.location.x,
        )
        assert len(diagonals) == 4
        for index, original in enumerate(diagonals):
            start_z, end_z = (
                (heights[index] - 0.07, 0.17)
                if index % 2 == 0
                else (0.17, heights[index + 1] - 0.07)
            )
            start, end = (
                Vector((stations[index], 0.035, start_z)),
                Vector((stations[index + 1], 0.035, end_z)),
            )
            direction = end - start
            part = original.copy()
            part.name = "Opposing structural brace"
            original.users_collection[0].objects.link(part)
            part.location = (start + end) * 0.5
            part.rotation_mode = "QUATERNION"
            part.rotation_quaternion = direction.to_track_quat("Z", "Y")
            elevations = [v.co.z for v in original.data.vertices]
            part.scale.z = direction.length / (max(elevations) - min(elevations))


def run(source: Path, out: Path) -> None:
    """Save two revised Blender files and reopen each to check its geometry independently.

    Args:
        source: Complete procedural reference site. The file is only read.
        out: Scratch directory for both control .blend files and spacing measurements.
    """
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for name, edit in (
        ("drifting-bays", change_bay_spacing),
        ("cross-braced-alternative", cross_brace),
    ):
        bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
        edit()
        bpy.context.scene.frame_set(1)
        bpy.context.preferences.filepaths.save_version = 0
        saved = out / f"{name}.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(saved), compress=True)
        bpy.ops.wm.open_mainfile(filepath=str(saved), use_scripts=False, load_ui=False)
        scene, control = bpy.context.scene, bpy.data.objects["Span Control"]
        span = bpy.data.collections["Span"]
        spacing = []
        for width in (1.6, 2.0, 1.6):
            control["clear_width_m"] = width
            control.update_tag()
            scene.frame_set(149)
            bpy.context.view_layer.update()
            spacing.append(post_spacing())
        assert abs(spacing[0] - spacing[2]) < 1e-4
        if name == "drifting-bays":
            assert spacing[1] - spacing[0] > 0.8
        else:
            assert max(spacing) - min(spacing) < 1e-4
            assert (
                sum(
                    part.name.startswith("Opposing structural brace")
                    for part in span.all_objects
                )
                == 8
            )
        results[name] = spacing
    (out / "bay-control-measurements.json").write_text(
        json.dumps(results, indent=2) + "\n"
    )


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    run(Path(args[0]), Path(args[1]))
