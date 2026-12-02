"""Run with Blender in background mode to compare the four markers with the imported FBXs."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import bpy
import numpy as np


def front_rim(asset: Path) -> tuple[float, float, float]:
    """Measure the front face of one prop in the game's aligned carry frame.

    Args:
        asset: The FBX imported by the oracle's Unreal cook.

    Returns:
        Frontmost X and the centre of the front rim in local centimetres.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(asset))
    points = [
        (obj.matrix_world @ vertex.co) * 100
        for obj in bpy.context.scene.objects
        if obj.type == "MESH"
        for vertex in obj.data.vertices
    ]
    bounds = [(min(values), max(values)) for values in zip(*points)]
    axis = max((0, 1), key=lambda i: bounds[i][1] - bounds[i][0])
    sign = math.copysign(1.0, sum(bounds[axis]))
    if asset.stem == "LootRPG":
        sign *= -1
    sideways = sign if axis == 1 else -sign
    aligned = [(p[axis] * sign, p[1 - axis] * sideways, p.z) for p in points]
    # The rifles have a bevel. Use the last millimetre of the mesh to recover its rim.
    tip = max(p[0] for p in aligned)
    rim = [p for p in aligned if p[0] >= tip - 0.1]
    _, y, z = zip(*rim)
    return tip, (min(y) + max(y)) * 0.5, (min(z) + max(z)) * 0.5


def check_fitted_rims(project: Path) -> dict[str, float]:
    """Compare each runtime carry fit against its source mesh.

    Args:
        project: The editable reference game's project directory.

    Returns:
        Distances between the runtime markers and the measured rim centres in centimetres.

    Raises:
        ValueError: A mesh has no corresponding carry fit or its marker is off the rim.
    """
    header = (project / "Source/BattleRoyale/Private/BRCarryPose.h").read_text()
    fits = re.findall(
        r"\{ // (Loot\w+)\n.*?\n\s+FVector\(([^()]+)\)\s*\n\s*\}", header, re.DOTALL
    )
    errors = {}
    for name, coordinates in fits:
        authored = [float(value) for value in coordinates.split(",")]
        measured = front_rim(project / "Art" / f"{name}.fbx")
        errors[name] = math.dist(measured, authored)
    if (
        set(errors) != {"LootAK", "LootM16", "LootSCAR", "LootRPG"}
        or max(errors.values()) > 0.005
    ):
        raise ValueError(f"Barrel marker and source mesh disagree (cm): {errors}")
    return errors


def flash_core_uv(texture: Path) -> tuple[float, float]:
    """Measure where the visible core lands on the camera-facing flash plane.

    Args:
        texture: RGBA source image used by the cooked shot material.

    Returns:
        Normalized U and V at the centre of the brightest opaque part of the flash.

    Raises:
        ValueError: No visible core exists, or it is more than one texel off the
            plane origin in either direction.
    """
    image = bpy.data.images.load(str(texture))
    try:
        width, height = image.size
        rgba = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(rgba)
        rgba = rgba.reshape(height, width, 4)
        visible = (rgba[:, :, :3] @ np.array([0.2126, 0.7152, 0.0722])) * rgba[:, :, 3]
        if visible.max() <= 0.0:
            raise ValueError("The shot flash is transparent or black.")
        y, x = np.nonzero(visible >= visible.max() * 0.94)
        u, v = float((x.mean() + 0.5) / width), float((y.mean() + 0.5) / height)
        if abs(u - 0.5) * width > 1.0 or abs(v - 0.5) * height > 1.0:
            raise ValueError(
                f"The flash core is displaced from its plane origin: {(u, v)}"
            )
        return u, v
    finally:
        bpy.data.images.remove(image)


if __name__ == "__main__":
    source = Path(__file__).resolve().parents[1] / "solution/project"
    print(
        json.dumps(
            {
                "rim_error_cm": check_fitted_rims(source),
                "flash_core_uv": flash_core_uv(source / "Art/ShotPulse.png"),
            },
            sort_keys=True,
        )
    )
