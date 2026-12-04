"""Reopen the artist reference and measure the bucket ram on its two physical pins."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def axle(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    """Read a modeled cylinder's two end centres in evaluated world coordinates.

    Args:
        obj: A cylinder modeled along local Z, after the requested frame is evaluated.
    Returns:
        Its start and end positions in scene metres.
    """
    heights = [v.co.z for v in obj.data.vertices]
    return tuple(
        obj.matrix_world @ Vector((0, 0, h)) for h in (min(heights), max(heights))
    )


def pin_error(point: Vector, pin: tuple[Vector, Vector]) -> float:
    """Measure the distance in metres from a rod end to its finite cross-pin axis."""
    a, b = pin
    t = min(1.0, max(0.0, (point - a).dot(b - a) / (b - a).length_squared))
    return (point - a.lerp(b, t)).length


def inspect_linkage(source: Path, report: Path) -> None:
    """Check both pinned ends and the barrel-to-ram joint on both illustrated frames.

    Args:
        source: Independently saved oracle project in metric units.
        report: Destination for per-frame maximum separation in metres.
    Raises:
        AssertionError: A connection is separated by more than two millimetres.
    """
    bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    observations = {}
    for frame in (1, 81):
        bpy.context.scene.frame_set(frame)
        barrel = axle(bpy.data.objects["Bucket curl Hydraulic barrel"])
        ram = axle(bpy.data.objects["Bucket curl Hydraulic ram"])
        observations[frame] = {
            "barrel_to_stick_m": pin_error(
                barrel[0], axle(bpy.data.objects["Bucket barrel trunnion"])
            ),
            "ram_to_bucket_m": pin_error(
                ram[1], axle(bpy.data.objects["Bucket ram cross pin"])
            ),
            "ram_to_barrel_m": (barrel[1] - ram[0]).length,
        }
    report.write_text(json.dumps(observations, indent=2))
    assert all(max(gaps.values()) < 0.002 for gaps in observations.values()), (
        observations
    )


if __name__ == "__main__":
    blend, output = sys.argv[sys.argv.index("--") + 1 :]
    inspect_linkage(Path(blend), Path(output))
