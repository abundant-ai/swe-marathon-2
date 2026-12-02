"""Run inside Blender to replay native pose and reversible-edit probes on saved artifacts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from render_scene import (
    editable_machines,
    ground_footprint,
    machine_depths,
    match_layer,
    pose_evidence,
    set_evidence_frame,
)


def inspect(source: Path, include_edits: bool = True) -> dict:
    """Reopen one .blend and verify that local edit probes restore evaluated geometry.

    Args:
        source: Offline candidate or independently constructed control.
        include_edits: Also perturb and restore rendered surfaces when true.
    Returns:
        Per-machine pose and editability observations at authored frames 1 and 81.
    Raises:
        AssertionError: A reversible edit changed any original frame-1 ray observation.
    """
    bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    scene = bpy.context.scene
    metres = (
        scene.unit_settings.scale_length if scene.unit_settings.system != "NONE" else 1
    )
    original = scene
    original_layer = bpy.context.view_layer
    scene = bpy.data.scenes.new("Native verification view")
    for collection in original.collection.children:
        scene.collection.children.link(collection)
    for obj in original.collection.objects:
        scene.collection.objects.link(obj)
    for collection in scene.view_layers[0].layer_collection.children:
        match_layer(
            original_layer.layer_collection.children[collection.name], collection
        )
    bpy.context.window.scene = scene
    bpy.context.window.view_layer = scene.view_layers[0]
    set_evidence_frame(original, scene, 1)
    grade = ground_footprint(scene, metres).get("grade") or 0.0
    first = machine_depths(scene, metres, grade)
    set_evidence_frame(original, scene, 81)
    second = machine_depths(scene, metres, grade)
    set_evidence_frame(original, scene, 1)
    result = {"poses": {k: pose_evidence(first[k], second[k]) for k in first}}
    if include_edits:
        result["editable"] = editable_machines(scene, metres, grade, first, second)
        restored = machine_depths(scene, metres, grade)
        assert first == restored, "edit probe left a frame-1 geometry change"
    return result


def make_cube(
    name: str, position: tuple[float, float, float], size: tuple[float, float, float]
) -> bpy.types.Object:
    """Create editable solid geometry in metres with applied scale."""
    bpy.ops.mesh.primitive_cube_add(size=1, location=position)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return obj


def keyed_location(
    obj: bpy.types.Object | bpy.types.PoseBone, dx: float, dz: float
) -> None:
    """Set two horizontal/vertical offsets on an object or pose bone at task frames."""
    obj.keyframe_insert(data_path="location", frame=1)
    obj.location.x += dx
    obj.location.z += dz
    obj.keyframe_insert(data_path="location", frame=81)


def build_control(path: Path, kind: str) -> None:
    """Build a parked chassis and independently adjustable upper controls or a damaged scene.

    Args:
        path: Destination for this native Blender control.
        kind: Representation (separate, shape_key, armature, procedural or swap), or
            negative case (frozen, single_box, speck, rigid, empty_support or flat_cards).
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add(size=48, location=(0, 0, -0.02))
    bpy.context.object.scale.y = 0.75
    base = make_cube("support", (-12, -7, 0.7), (3.4, 2.0, 1.4))
    work = make_cube("work end", (-12.8, -7, 1.85), (1.5, 1.7, 1.6))
    if kind in ("single_box", "speck"):
        bpy.data.objects.remove(work, do_unlink=True)
        if kind == "speck":
            pin = make_cube("moving speck", (-12, -7, 2.5), (0.09, 0.09, 0.09))
            keyed_location(pin, 1.0, 0)
    elif kind == "flat_cards":
        bpy.data.objects.remove(base, do_unlink=True)
        bpy.data.objects.remove(work, do_unlink=True)
        for i in range(2):
            bpy.ops.mesh.primitive_plane_add(size=2.5, location=(-12 + i, -7, 1.4))
            bpy.context.object.rotation_euler.x = 1.570796
    elif kind in ("shape_key", "armature"):
        # Keep the chassis and the adjustable working form in one mesh, with two
        # native deformation mechanisms instead of separately transformable objects.
        bpy.ops.object.select_all(action="DESELECT")
        base.select_set(True)
        work.select_set(True)
        bpy.context.view_layer.objects.active = base
        group = work.vertex_groups.new(name="control region")
        group.add(range(8), 1.0, "REPLACE")
        bpy.ops.object.join()
        group = base.vertex_groups["control region"]
        ids = [
            v.index
            for v in base.data.vertices
            if any(g.group == group.index for g in v.groups)
        ]
        if kind == "shape_key":
            base.shape_key_add(name="rest")
            pose = base.shape_key_add(name="second shape")
            for i in ids:
                pose.data[i].co.x -= 0.75
                pose.data[i].co.z += 0.4
            pose.value = 0
            pose.keyframe_insert(data_path="value", frame=1)
            pose.value = 1
            pose.keyframe_insert(data_path="value", frame=81)
        else:
            bpy.ops.object.armature_add(location=(-12, -7, 0.7))
            rig = bpy.context.object
            bone = rig.data.bones[0]
            bone.name = group.name
            modifier = base.modifiers.new("deformation", "ARMATURE")
            modifier.object = rig
            ctrl = rig.pose.bones[bone.name]
            keyed_location(ctrl, -0.75, 0.4)
    elif kind == "procedural":
        # One mesh object contains no source vertices: both solids are generated
        # and joined inside the modifier. Only the working solid changes.
        bpy.data.objects.remove(base, do_unlink=True)
        bpy.data.objects.remove(work, do_unlink=True)
        mesh = bpy.data.meshes.new("blank input")
        obj = bpy.data.objects.new("generated assembly", mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = (-12, -7, 0)
        tree = bpy.data.node_groups.new("generated solids", "GeometryNodeTree")
        tree.interface.new_socket(
            name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        output = tree.nodes.new("NodeGroupOutput")
        join = tree.nodes.new("GeometryNodeJoinGeometry")
        tree.links.new(join.outputs["Geometry"], output.inputs["Geometry"])
        for i, (size, pt) in enumerate(
            (((3.4, 2, 1.4), (0, 0, 0.7)), ((1.5, 1.7, 1.6), (-0.8, 0, 1.85)))
        ):
            box = tree.nodes.new("GeometryNodeMeshCube")
            box.inputs["Size"].default_value = size
            for axis in ("X", "Y", "Z"):
                box.inputs["Vertices " + axis].default_value = 4
            tr = tree.nodes.new("GeometryNodeTransform")
            pos = tr.inputs["Translation"]
            pos.default_value = pt
            tree.links.new(box.outputs["Mesh"], tr.inputs["Geometry"])
            tree.links.new(tr.outputs["Geometry"], join.inputs["Geometry"])
            if i:
                pos.keyframe_insert(data_path="default_value", frame=1)
                pos.default_value = (-1.55, 0, 2.25)
                pos.keyframe_insert(data_path="default_value", frame=81)
        mod = obj.modifiers.new("surface", "NODES")
        mod.node_group = tree
    elif kind == "swap":
        second = work.copy()
        bpy.context.scene.collection.objects.link(second)
        second.location.x -= 0.75
        second.location.z += 0.4
        for obj, hide_first in ((work, False), (second, True)):
            for frame, visible in ((1, not hide_first), (81, hide_first)):
                obj.hide_render = not visible
                obj.keyframe_insert(data_path="hide_render", frame=frame)
    elif kind == "detached":
        work.location.z += 4
        keyed_location(work, -0.75, 0.4)
    elif kind == "empty_support":
        bpy.data.objects.remove(base, do_unlink=True)
        work.location.z += 3
        keyed_location(work, -0.75, 0.4)
    elif kind == "rigid":
        keyed_location(base, 2, 0)
        keyed_location(work, 2, 0)
    elif kind == "separate":
        keyed_location(work, -0.75, 0.4)
    elif kind != "frozen":
        raise ValueError(kind)
    bpy.context.scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def check_controls(out: Path) -> None:
    """Require representation-neutral positives and calibrated deficient native controls."""
    positives = {"separate", "shape_key", "armature", "procedural", "swap"}
    cases = sorted(
        positives
        | {
            "frozen",
            "single_box",
            "speck",
            "rigid",
            "empty_support",
            "flat_cards",
            "detached",
        }
    )
    for kind in cases:
        path = out / (kind + ".blend")
        build_control(path, kind)
        result = inspect(path)
        (out / (kind + ".json")).write_text(json.dumps(result, indent=2))
        print(kind, result["poses"]["digger"], result["editable"]["digger"], flush=True)
    for kind in cases:
        data = json.loads((out / (kind + ".json")).read_text())
        # A detached moving slab over a parked chassis also has coherent physical
        # motion. The full verifier uses the visual assembly check to assess attachment.
        assert data["poses"]["digger"]["motion_supported"] == (
            kind in positives | {"detached"}
        ), kind
        if kind in positives | {"frozen"}:
            assert data["editable"]["digger"], kind
        if kind in {"flat_cards", "single_box", "speck", "empty_support"}:
            assert not data["editable"]["digger"], kind


if __name__ == "__main__":
    destination, *sources = sys.argv[sys.argv.index("--") + 1 :]
    output = Path(destination)
    output.mkdir(exist_ok=True, parents=True)
    if sources == ["--fixtures"]:
        check_controls(output)
        sources = []
    poses_only = "--poses" in sources
    for item in (i for i in sources if i != "--poses"):
        project = Path(item)
        tag = (
            project.parent.name
            if project.name == "construction-site.blend"
            else project.stem
        )
        result = inspect(project, include_edits=not poses_only)
        (output / (tag + ".json")).write_text(json.dumps(result, indent=2))
        print(tag, result, flush=True)
