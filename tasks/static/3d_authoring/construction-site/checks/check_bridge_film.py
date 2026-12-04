"""Save two incomplete crane films and check their native motion and rig after reopening.

Run as an author with Blender ``--python check_bridge_film.py -- <oracle.blend> <out>``.
Both controls use the actual source site, cameras, bridle terminals and width rig.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TypedDict

import bpy

BEATS = (101, 125, 149, 173, 197, 221, 241)


class FilmObservation(TypedDict):
    """Physical motion and surviving rig elements after a fresh open."""

    positions: dict[str, dict[str, tuple[float, ...]]]
    parts: dict[str, int]


def stepped_film() -> None:
    """Keep the load and rig's exact editorial poses and hold them between beats.

    The crane still slews smoothly. Its lift should no longer look attached to
    the load while it travels, although every named frame appears correct.
    """
    for role in ("Span Control", "Tackle"):
        action = bpy.data.objects[role].animation_data.action
        for curve in action.fcurves:
            if curve.data_path != "location":
                continue
            for i in reversed(range(len(curve.keyframe_points))):
                key = curve.keyframe_points[i]
                frame = round(key.co.x)
                if frame >= 101 and frame not in BEATS:
                    curve.keyframe_points.remove(key, fast=True)
                else:
                    key.interpolation = "CONSTANT"
            curve.update()


def missing_wires() -> None:
    """Remove the four actual wire legs while preserving the hook, shackles and pick eyes."""
    wires = [
        p
        for p in bpy.data.collections["Tackle"].all_objects
        if p.name.startswith("Four-leg wire bridle")
    ]
    assert len(wires) == 4
    for part in wires:
        bpy.data.objects.remove(part, do_unlink=True)


def read_film() -> FilmObservation:
    """Inspect the saved film on required and intermediate frames in the active scene.

    Returns:
        World-space load and tackle centres, plus counts of intact wire legs,
        surviving shackle ends and lifting eyes in the author's control.
    """
    scene = bpy.context.scene
    positions = {}
    for frame in sorted((*BEATS, 113, 137, 161, 185, 209)):
        scene.frame_set(frame)
        positions[str(frame)] = {
            name: tuple(
                round(v, 5) for v in bpy.data.objects[name].matrix_world.translation
            )
            for name in ("Span Control", "Tackle")
        }
    counts = {}
    for label, role, prefix in (
        ("wire_legs", "Tackle", "Four-leg wire bridle"),
        ("shackles", "Tackle", "Shackle bow"),
        ("pinned_eyes", "Span", "Captive lifting pin"),
    ):
        counts[label] = sum(
            part.name.startswith(prefix)
            for part in bpy.data.collections[role].all_objects
        )
    return FilmObservation(positions=positions, parts=counts)


def check(source: Path, out: Path) -> None:
    """Save each damaged copy and independently verify that its isolated defect took effect.

    Args:
        source: Read-only author reference with the complete animated site.
        out: Scratch directory for Blender files and a geometry/animation witness.
    """
    results = {}
    out.mkdir(parents=True, exist_ok=True)
    for name in ("oracle", "stepped-film", "unconnected-bridle"):
        bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
        if name == "stepped-film":
            stepped_film()
        elif name == "unconnected-bridle":
            missing_wires()
        if name != "oracle":
            saved = out / f"{name}.blend"
            bpy.context.scene.frame_set(1)
            bpy.context.preferences.filepaths.save_version = 0
            bpy.ops.wm.save_as_mainfile(filepath=str(saved), compress=True)
            bpy.ops.wm.open_mainfile(
                filepath=str(saved), use_scripts=False, load_ui=False
            )
        results[name] = read_film()
    source_positions = results["oracle"]["positions"]
    step_positions = results["stepped-film"]["positions"]
    for frame in BEATS:
        assert source_positions[str(frame)] == step_positions[str(frame)], frame
    for early, middle in ((101, 113), (125, 137), (149, 161), (173, 185), (197, 209)):
        assert step_positions[str(early)] == step_positions[str(middle)], middle
        assert source_positions[str(early)] != source_positions[str(middle)], middle
    assert results["unconnected-bridle"]["positions"] == source_positions
    assert [results[name]["parts"]["wire_legs"] for name in results] == [4, 4, 0]
    assert all(
        record["parts"]["shackles"] == record["parts"]["pinned_eyes"] == 4
        for record in results.values()
    )
    (out / "film-controls.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    check(Path(args[0]), Path(args[1]))
