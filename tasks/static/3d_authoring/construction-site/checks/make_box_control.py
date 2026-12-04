"""Build a coarse site mock-up for an independent, deliberately incomplete visual control."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy


def box(
    name: str,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    color: tuple[float, float, float],
) -> None:
    """Place one plain cuboid at its world-space center for a calibration fixture.

    Args:
        name: Human-readable Blender object label.
        center: X, Y, and Z position in metres.
        size: Full object width, depth, and height in metres.
        color: Diffuse RGB channels in linear scene space.
    """
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1.0)
    obj.data.materials.append(material)


def main(output: Path) -> None:
    """Write a valid self-contained .blend with correct bounds but placeholder machinery.

    Args:
        output: Destination used exclusively for the author-side negative control.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    box("Finite grade", (0, 0, -0.25), (48, 36, 0.5), (0.32, 0.23, 0.13))
    for name, x, y, color in (
        ("Digger", -12, -7, (0.9, 0.51, 0.06)),
        ("Tipper", 10, -8, (0.67, 0.22, 0.1)),
        ("Mixer", -13, 8, (0.7, 0.72, 0.67)),
        ("Crane", 12, 6, (0.75, 0.6, 0.08)),
    ):
        box(name, (x, y, 1.5), (6, 3, 3), color)
    box("Unfinished building", (0, 9, 3), (10, 7, 6), (0.5, 0.5, 0.5))
    bpy.ops.object.light_add(type="SUN", rotation=(0.52, -0.36, -0.3))
    bpy.context.object.data.energy = 3
    bpy.context.scene.world = bpy.data.worlds.new("Daylight")
    bpy.context.scene.world.color = (0.3, 0.3, 0.3)
    bpy.context.scene.render.engine = "CYCLES"
    bpy.ops.wm.save_as_mainfile(filepath=str(output))


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
