"""Build and independently measure three saved oracle-derived bridge calibration controls.

Run inside the authoring Blender image with ``-- <oracle.blend> <output-directory>``.
Object names are selectors for modifying the author's reference. The submission verifier
must never depend on them. Reported extents come from reopened evaluated mesh vertices.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bmesh
import bpy

Object = bpy.types.Object
Bounds = tuple[float, float, float, float, float, float]
Samples = dict[str, dict[str, Bounds]]
FRAMES = (101, 125, 149, 173, 197, 221, 241)
WIDTHS = (1.60, 2.00, 1.60)
SEAT_PARTS = (
    "Cast end abutment",
    "Elastomer bearing",
    "Steel landing plate",
    "Anchor washer",
    "Exposed anchor nut",
)
DECK_PARTS = ("Walking grate • transverse blade", "Grate cross-tie")


def role_objects() -> dict[str, list[Object]]:
    """Identify the oracle mesh pieces whose physical bounds distinguish the controls.

    Returns:
        Walking surfaces, flanges, eyes, tackle, the two separate seats and
        their steel bearing surfaces. Role labels only exist in the author report.
    """
    bpy.context.scene.frame_set(197)
    span = bpy.data.collections["Span"].all_objects
    seats = [
        part
        for part in bpy.data.collections["Bearings"].all_objects
        if part.name.startswith(SEAT_PARTS)
    ]
    result = {
        "deck": [part for part in span if part.name.startswith(DECK_PARTS)],
        "trusses": [
            part for part in span if part.name.startswith("Continuous lower flange")
        ],
        "pins": [part for part in span if part.name.startswith("Captive lifting pin")],
        "tackle": [
            part
            for part in bpy.data.collections["Tackle"].all_objects
            if part.type == "MESH"
        ],
    }
    for side, label in ((-1, "west"), (1, "east")):
        parts = [
            part for part in seats if side * (part.matrix_world.translation.x - 7.3) > 1
        ]
        result[label] = parts
        result[f"{label}_plate"] = [
            part for part in parts if part.name.startswith("Steel landing plate")
        ]
    assert all(result.values()) and len(result["pins"]) == 4
    assert len(result["east_plate"]) == len(result["west_plate"]) == 1
    return result


def bounds(parts: list[Object], depsgraph: bpy.types.Depsgraph) -> Bounds:
    """Measure actual world-space extents of the evaluated meshes at the active frame.

    Args:
        parts: Saved mesh pieces from one author control role.
        depsgraph: Updated graph for the active scene, frame and width.
    Returns:
        Minimum and maximum X, then Y, then Z in scene metres.
    """
    low, high = [float("inf")] * 3, [float("-inf")] * 3
    for part in parts:
        obj = part.evaluated_get(depsgraph)
        for vertex in obj.data.vertices:
            pt = obj.matrix_world @ vertex.co
            for dim in range(3):
                low[dim] = min(low[dim], pt[dim])
                high[dim] = max(high[dim], pt[dim])
    return tuple(
        round(n, 5) for n in (low[0], high[0], low[1], high[1], low[2], high[2])
    )


def observe(role_names: dict[str, list[str]]) -> Samples:
    """Visit both widths, restore the starting width, and inspect all seven editorial beats.

    Args:
        role_names: Role to saved object names for the file just reopened.
    Returns:
        Evaluated extents by revision, frame and role. The baseline at each frame
        must come back exactly (at the report's five-decimal precision) on restoration.
    """
    roles = {
        key: [bpy.data.objects[name] for name in names]
        for key, names in role_names.items()
    }
    scene = bpy.context.scene
    control = bpy.data.objects["Span Control"]
    assert abs(control["clear_width_m"] - 1.6) < 1e-5 and scene.frame_current == 1
    samples = {}
    for revision, width in enumerate(WIDTHS):
        control["clear_width_m"] = width
        control.update_tag()
        for frame in FRAMES:
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            graph = bpy.context.evaluated_depsgraph_get()
            measured = {role: bounds(parts, graph) for role, parts in roles.items()}
            if revision == 2:
                assert measured == samples[f"0/{frame}"], (
                    f"geometry failed to restore at {frame}"
                )
            samples[f"{revision}/{frame}"] = measured
    return samples


def freeze_grate(parts: list[Object]) -> None:
    """Keep the walking floor narrow while the trusses, transverse bearers and control widen.

    Args:
        parts: Only the walkable grate blades and ties in the author's span.
    """
    lattice = bpy.data.objects["Grating and transverse bearers"]
    frame = bpy.data.objects.new("Fixed grate carrier", None)
    lattice.users_collection[0].objects.link(frame)
    frame.parent = lattice.parent
    for part in parts:
        assert part.parent == lattice
        part.parent = frame


def rearrange_span() -> None:
    """Reorganize and rename the actual span while preserving its geometry and width rig.

    Private part names change, mesh membership moves two collections deeper, each
    side truss gains an intermediate rigid parent and the flanges are triangulated.
    Public named collections, cameras and the width controller retain their names.
    """
    span = bpy.data.collections["Span"]
    assembly = bpy.data.collections.new("Fabrication shop")
    parts = bpy.data.collections.new("Workshop components")
    span.children.link(assembly)
    assembly.children.link(parts)
    meshes = sorted(
        (part for part in span.all_objects if part.type == "MESH"),
        key=lambda part: part.name,
    )
    for old_name in ("North truss", "South truss"):
        truss = bpy.data.objects[old_name]
        frame = bpy.data.objects.new("Assembly axes", None)
        parts.objects.link(frame)
        frame.parent, truss.parent = truss.parent, frame
    for index, part in enumerate(meshes):
        if part.name.startswith("Continuous lower flange"):
            mesh = part.data.copy()
            part.data = mesh
            edit = bmesh.new()
            edit.from_mesh(mesh)
            bmesh.ops.triangulate(edit, faces=list(edit.faces))
            edit.to_mesh(mesh)
            edit.free()
            mesh.update()
        original_collections = list(part.users_collection)
        parts.objects.link(part)
        for collection in original_collections:
            collection.objects.unlink(part)
        part.name = f"Fabricated piece {index:03d}"


def check_measurements(samples: dict[str, Samples]) -> dict[str, float]:
    """Compare positive and defective controls with nominal and widened oracle geometry.

    Args:
        samples: Independently reopened measurements for the oracle and three controls.
    Returns:
        Selected physical differences in metres for a human-readable release record.
    Raises:
        AssertionError: A control altered the wrong part, failed to change the
            intended mechanism, or failed to restore geometry at the initial width.
    """
    source = samples["oracle"]
    assert samples["reorganized-span"] == source, "valid hierarchy changed geometry"
    for key, expected in source.items():
        frame = key.split("/")[1]
        displaced = samples["dropped-east-seat"][key]
        frozen = samples["frozen-walking-grate"][key]
        for role, extent in expected.items():
            if role.startswith("east"):
                assert displaced[role][:4] == extent[:4]
                assert (
                    max(
                        abs(displaced[role][axis] - extent[axis] + 0.32)
                        for axis in (4, 5)
                    )
                    < 2e-5
                )
            else:
                assert displaced[role] == extent, (key, role)
            target = source[f"0/{frame}"]["deck"] if role == "deck" else extent
            assert frozen[role] == target, (key, role)
    narrow, wide = source["0/197"], source["1/197"]
    dropped = samples["dropped-east-seat"]["1/197"]
    assert 0.18 < narrow["trusses"][2] - wide["trusses"][2] < 0.22
    assert 0.18 < wide["trusses"][3] - narrow["trusses"][3] < 0.22
    assert (
        0.35
        < (wide["deck"][3] - wide["deck"][2]) - (narrow["deck"][3] - narrow["deck"][2])
        < 0.45
    )
    assert narrow["pins"] == wide["pins"]
    assert narrow["deck"][4] - source["0/149"]["deck"][4] < -1.2
    return {
        "oracle_walking_surface_narrow_m": narrow["deck"][3] - narrow["deck"][2],
        "oracle_walking_surface_wide_m": wide["deck"][3] - wide["deck"][2],
        "frozen_walking_surface_wide_m": samples["frozen-walking-grate"]["1/197"][
            "deck"
        ][3]
        - samples["frozen-walking-grate"]["1/197"]["deck"][2],
        "dropped_east_clearance_m": dropped["trusses"][4] - dropped["east_plate"][5],
        "unchanged_west_clearance_m": dropped["trusses"][4] - dropped["west_plate"][5],
    }


def run(source: Path, out: Path) -> None:
    """Create fresh control copies and compare both width settings after reopening.

    Args:
        source: Read-only author's full site with the later crossing.
        out: Scratch directory for .blend files and the independent measurement report.
    """
    out.mkdir(parents=True, exist_ok=True)
    samples = {}
    for name in (
        "oracle",
        "dropped-east-seat",
        "frozen-walking-grate",
        "reorganized-span",
    ):
        bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
        roles = role_objects()
        if name == "dropped-east-seat":
            for part in roles["east"]:
                assert part.parent and part.parent.name == "Bearings"
                part.location.z -= 0.32
        elif name == "frozen-walking-grate":
            freeze_grate(roles["deck"])
        elif name == "reorganized-span":
            rearrange_span()
        names = {
            label: [part.name for part in members] for label, members in roles.items()
        }
        path = source
        if name != "oracle":
            path = out / f"{name}.blend"
            bpy.context.scene.frame_set(1)
            bpy.context.preferences.filepaths.save_version = 0
            bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
        bpy.ops.wm.open_mainfile(filepath=str(path), use_scripts=False, load_ui=False)
        samples[name] = observe(names)
    (out / "independent-geometry.json").write_text(json.dumps(samples, indent=2) + "\n")
    result = check_measurements(samples)
    (out / "control-measurements.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1 :]
    run(Path(arguments[0]), Path(arguments[1]))
