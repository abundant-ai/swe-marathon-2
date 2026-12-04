"""Make physical omissions and an alternate valid crew placement for calibration."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy


def save_detached_load(source: Path, destination: Path) -> None:
    """Raise the beam alone while the crane's hook and sling stay at the opening height.

    Args:
        source: Complete, independently saved oracle.
        destination: Blender file used to check whether the visual judge follows the lifting chain.
    """
    bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    scene = bpy.context.scene
    scene.frame_set(1)
    lift = bpy.data.objects["Crane • suspended load"]
    for part in list(lift.children):
        if part.name.startswith(
            ("Hook block", "Forged lifting hook", "Two-leg lifting sling")
        ):
            world = part.matrix_world.copy()
            part.parent = lift.parent
            part.matrix_world = world
    for line in lift.parent.children:
        if line.name.startswith("Hoist cable"):
            line.animation_data_clear()
            line.scale.z = 1
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(destination))


def build_controls(source: Path, destination: Path) -> None:
    """Save a frozen fleet, a missing mixer and matched one-, three- and six-person scenes.

    Args:
        source: Original task oracle. Its six author-named hierarchy roots identify
            the people for fixture construction. The production renderer does not read names.
        destination: Directory for independent reopened Blender control files.
    """
    sites = {
        "banksman signalling excavation": (-9.5, -13.8, 0.03),
        "groundworker with shovel": (-6.1, -10.2, 0.03),
        "engineer checking drawings": (-19.4, 7.1, 0.03),
        "steel lift signaller": (17.8, 10.4, 0.03),
        "carpenter moving timber": (-8.2, 15.2, 0.03),
        "plant operative": (18.5, -12.8, 0.06),
    }
    destination.mkdir(parents=True, exist_ok=True)
    for count in (6, 3, 1):
        bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
        for number, (trade, position) in enumerate(sites.items()):
            person = bpy.data.objects["06 • CREW / " + trade]
            person.location = position
            person.name = f"Scene group {number + 1}"
            for part in person.children_recursive:
                part.hide_render = number >= count
        bpy.context.scene.frame_set(1)
        bpy.ops.wm.save_as_mainfile(filepath=str(destination / f"crew-{count}.blend"))
    bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    bpy.context.scene.frame_set(1)
    for obj in bpy.context.scene.objects:
        if obj.animation_data:
            obj.animation_data_clear()
    bpy.ops.wm.save_as_mainfile(filepath=str(destination / "frozen.blend"))
    bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    bpy.data.collections["04 • MIXER / fresh concrete"].hide_render = True
    bpy.ops.wm.save_as_mainfile(filepath=str(destination / "missing-mixer.blend"))
    save_detached_load(source, destination / "detached-load.blend")


if __name__ == "__main__":
    original, directory = sys.argv[sys.argv.index("--") + 1 :]
    build_controls(Path(original), Path(directory))
