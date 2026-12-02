"""Build the editable game materials and small original sound cues in Unreal Editor."""

from __future__ import annotations

import math
import random
import struct
import sys
import tempfile
import wave
from pathlib import Path

import unreal


def sound(path: Path, cue: int) -> None:
    """Render one original game-action sound to a temporary mono PCM file.

    Args:
        path: Destination WAVE file for import through Unreal's asset tools.
        cue: One of four weapon effects, a slot change, or a reload.
    """
    rate = 32000
    dur = (0.32, 0.21, 0.25, 0.88, 0.16, 0.85)[cue]
    rng = random.Random(810 + cue)
    low = 0.0
    samples = bytearray()
    for i in range(int(rate * dur)):
        t = i / rate
        noise = rng.uniform(-1.0, 1.0)
        low += (0.09 + cue * 0.017) * (noise - low)
        if cue < 4:
            attack = math.exp(-t * (31, 49, 40, 8)[cue])
            pitch = (86, 152, 112, 60)[cue]
            body = math.sin(2 * math.pi * pitch * t + 3 * (1 - math.exp(-t * 60)))
            amplitude = attack * (0.34 * body + 1.15 * low) + 0.3 * noise * math.exp(
                -150 * t
            )
        else:
            offsets = (0.012, 0.061) if cue == 4 else (0.01, 0.23, 0.52, 0.7)
            amplitude = sum(
                0.58 * noise * math.exp(-(t - x) * 80) for x in offsets if t >= x
            )
        samples.extend(struct.pack("<h", round(max(-1.0, min(1.0, amplitude)) * 28000)))
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(samples)


def create_zone_material() -> None:
    """Save a two-sided translucent world material for the outdoor blue wall."""
    name = "/Game/BRMaterials/M_BlueEdge"
    if unreal.EditorAssetLibrary.does_asset_exist(name):
        return
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        "M_BlueEdge", "/Game/BRMaterials", unreal.Material, unreal.MaterialFactoryNew()
    )
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property("two_sided", True)
    material.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    tools = unreal.MaterialEditingLibrary
    tint = tools.create_material_expression(
        material, unreal.MaterialExpressionConstant3Vector, -300, 0
    )
    tint.set_editor_property("constant", unreal.LinearColor(0.035, 0.40, 1.8, 1.0))
    opacity = tools.create_material_expression(
        material, unreal.MaterialExpressionVertexColor, -300, 150
    )
    tools.connect_material_property(tint, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    tools.connect_material_property(opacity, "A", unreal.MaterialProperty.MP_OPACITY)
    tools.recompile_material(material)
    unreal.EditorAssetLibrary.save_asset(name, False)


def import_cues() -> None:
    """Import six generated effects through the editor so the cooked game can play them."""
    with tempfile.TemporaryDirectory() as directory:
        tasks = []
        for cue in range(6):
            if unreal.EditorAssetLibrary.does_asset_exist(f"/Game/Audio/Cue{cue}"):
                continue
            path = Path(directory) / f"Cue{cue}.wav"
            sound(path, cue)
            task = unreal.AssetImportTask()
            task.set_editor_property("filename", str(path))
            task.set_editor_property("destination_path", "/Game/Audio")
            task.set_editor_property("automated", True)
            task.set_editor_property("save", True)
            tasks.append(task)
        if tasks:
            unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)
        if any(
            not unreal.EditorAssetLibrary.does_asset_exist(f"/Game/Audio/Cue{i}")
            for i in range(6)
        ):
            raise RuntimeError("Some sound cues failed to import")


sys.path.insert(0, str(Path(__file__).resolve().parent))
from ridge_art import create_ridge_art

create_zone_material()
import_cues()
create_ridge_art()
