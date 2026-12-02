"""Run in Blender with --python-exit-code 1 --python checks/check_dependencies.py -- OUTPUT."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from render_dependencies import detach_external_files


def make_material(obj: bpy.types.Object) -> bpy.types.Material:
    """Assign a new node material to the mesh and retain its active Cycles surface."""
    material = bpy.data.materials.new("surface")
    material.use_nodes = True
    obj.data.materials.append(material)
    return material


def image_node(tree: bpy.types.NodeTree, image: bpy.types.Image) -> bpy.types.Node:
    """Place an image texture in a shader graph without connecting its color yet."""
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    return node


def attach_texture(
    mat: bpy.types.Material,
    image: bpy.types.Image,
    nested: bool,
    internal: bool = False,
) -> None:
    """Connect an image to the active shader, optionally through a reusable group.

    Args:
        mat: A material using the factory Principled node graph.
        image: Resource which must be counted if the material is rendered.
        nested: Route through a group with an extra unused input and extra unused output.
        internal: Put the contributing image node inside the group.
    """
    tree = mat.node_tree
    source = image_node(tree, image).outputs["Color"]
    if nested:
        group = bpy.data.node_groups.new("nested color", "ShaderNodeTree")
        for name in ("selected", "unused"):
            group.interface.new_socket(
                name=name, in_out="INPUT", socket_type="NodeSocketColor"
            )
            group.interface.new_socket(
                name=name, in_out="OUTPUT", socket_type="NodeSocketColor"
            )
        g_in = group.nodes.new("NodeGroupInput")
        g_out = group.nodes.new("NodeGroupOutput")
        active = (
            image_node(group, image).outputs["Color"]
            if internal
            else g_in.outputs["selected"]
        )
        group.links.new(active, g_out.inputs["selected"])
        extra = bpy.data.images["local drafting image"]
        group.links.new(
            image_node(group, extra).outputs["Color"], g_out.inputs["unused"]
        )
        instance = tree.nodes.new("ShaderNodeGroup")
        instance.node_tree = group
        tree.links.new(source, instance.inputs["selected"])
        tree.links.new(
            image_node(tree, extra).outputs["Color"], instance.inputs["unused"]
        )
        source = instance.outputs["selected"]
    tree.links.new(source, tree.nodes.get("Principled BSDF").inputs["Base Color"])


def geometry_material(obj: bpy.types.Object, mat: bpy.types.Material) -> None:
    """Apply a material solely through the connected output of a Geometry Nodes modifier."""
    tree = bpy.data.node_groups.new("geometry surface", "GeometryNodeTree")
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(
            name="Geometry", in_out=direction, socket_type="NodeSocketGeometry"
        )
    entry = tree.nodes.new("NodeGroupInput")
    result = tree.nodes.new("NodeGroupOutput")
    material = tree.nodes.new("GeometryNodeSetMaterial")
    material.inputs["Material"].default_value = mat
    tree.links.new(entry.outputs["Geometry"], material.inputs["Geometry"])
    tree.links.new(material.outputs["Geometry"], result.inputs["Geometry"])
    mod = obj.modifiers.new("surface", "NODES")
    mod.node_group = tree


def save_fixture(out: Path, case: str) -> Path:
    """Author and save a small real Blender file for a dependency case.

    Args:
        out: Private directory containing two independent external images.
        case: Select viewport, disconnected, shader, nested, geometry, world, pose or packed use.
    Returns:
        A complete Blender file ready for independent offline reopening.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    bpy.ops.mesh.primitive_cube_add(size=1, location=(3, 0, -2))
    image = bpy.data.images.load(str(out / "shared.png"))
    image.name = "shared image"
    draft = bpy.data.images.load(str(out / "draft.png"))
    draft.name = "local drafting image"
    draft.use_fake_user = True
    empty = bpy.data.objects.new("viewport reference", None)
    empty.empty_display_type = "IMAGE"
    empty.data = image
    empty.hide_render = case == "hidden_empty"
    scene.collection.objects.link(empty)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "IMAGE_EDITOR":
                area.spaces.active.image = draft
    mat = make_material(cube)
    image_node(mat.node_tree, draft)
    if case in (
        "visible",
        "packed",
        "shared",
        "nested",
        "nested_internal",
        "hidden",
        "excluded",
        "frame81",
        "film149",
        "wide_film",
        "unused_slot",
        "geometry_nodes",
        "two_files",
        "duplicate_path",
        "inactive_mix",
    ):
        attach_texture(
            mat, image, case in {"nested", "nested_internal"}, case == "nested_internal"
        )
        if case == "inactive_mix":
            tree = mat.node_tree
            mix = tree.nodes.new("ShaderNodeMixShader")
            mix.inputs[0].default_value = 0
            plain = tree.nodes.new("ShaderNodeBsdfDiffuse")
            tree.links.new(plain.outputs[0], mix.inputs[1])
            tree.links.new(tree.nodes.get("Principled BSDF").outputs[0], mix.inputs[2])
            tree.links.new(
                mix.outputs[0], tree.nodes.get("Material Output").inputs["Surface"]
            )
        if case == "packed":
            image.pack()
        if case == "hidden":
            cube.hide_render = True
        if case == "excluded":
            group = bpy.data.collections.new("work in progress")
            scene.collection.children.link(group)
            for col in list(cube.users_collection):
                col.objects.unlink(cube)
            group.objects.link(cube)
            bpy.context.view_layer.layer_collection.children[group.name].exclude = True
        if case == "frame81":
            for frame, hidden in ((1, True), (81, False)):
                cube.hide_render = hidden
                cube.keyframe_insert(data_path="hide_render", frame=frame)
        if case == "film149":
            for frame, hidden in ((1, True), (148, True), (149, False), (150, True)):
                cube.hide_render = hidden
                cube.keyframe_insert(data_path="hide_render", frame=frame)
        if case == "wide_film":
            control = bpy.data.objects.new("Span Control", None)
            scene.collection.objects.link(control)
            control["clear_width_m"] = 1.6
            driver = cube.driver_add("hide_render").driver
            width = driver.variables.new()
            width.name, width.type = "w", "SINGLE_PROP"
            width.targets[0].id = control
            width.targets[0].data_path = '["clear_width_m"]'
            driver.expression = "w < 1.9 or frame < 149"
        if case == "unused_slot":
            procedural = make_material(cube)
            assert procedural == cube.material_slots[1].material
            for face in cube.data.polygons:
                face.material_index = 1
        if case == "geometry_nodes":
            cube.data.materials.clear()
            geometry_material(cube, mat)
    if case in ("linked_material", "unused_linked_material"):
        with bpy.data.libraries.load(
            str(out / "material-library.blend"), link=True
        ) as (_, linked):
            linked.materials = ["external library surface"]
        external_mat = linked.materials[0]
        if case == "linked_material":
            cube.data.materials.clear()
        cube.data.materials.append(external_mat)
    if case in ("world", "shared", "two_files", "duplicate_path"):
        scene.world = bpy.data.worlds.new("daylight")
        scene.world.use_nodes = True
        tree = scene.world.node_tree
        env = tree.nodes.new("ShaderNodeTexEnvironment")
        env.image = (
            draft
            if case == "two_files"
            else bpy.data.images.load(str(out / "shared.png"), check_existing=False)
            if case == "duplicate_path"
            else image
        )
        tree.links.new(env.outputs["Color"], tree.nodes["Background"].inputs["Color"])
    scene.frame_set(12, subframe=0.25)
    project = out / (case + ".blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    return project


def run(out: Path) -> None:
    """Reopen, detach and audit each fixture using the real production Blender traversal.

    Each case has an unused externally backed fake-user image, a disconnected texture
    node and an image empty. The shared image is needed only on selected render paths.
    The assertions also check external paths are disconnected in the zero-credit cases.
    """
    out.mkdir(parents=True, exist_ok=True)
    for name, color in (("shared", (220, 40, 85)), ("draft", (10, 180, 50))):
        Image.new("RGB", (8, 8), color).save(out / (name + ".png"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    external_mat = bpy.data.materials.new("external library surface")
    bpy.data.libraries.write(str(out / "material-library.blend"), {external_mat})
    expected = {
        "viewport": 0,
        "hidden_empty": 0,
        "visible": 1,
        "shared": 1,
        "nested": 1,
        "nested_internal": 1,
        "world": 1,
        "hidden": 0,
        "excluded": 0,
        "frame81": 1,
        "film149": 1,
        "wide_film": 1,
        "packed": 0,
        "unused_slot": 0,
        "geometry_nodes": 1,
        "linked_material": 1,
        "unused_linked_material": 0,
        "two_files": 2,
        "duplicate_path": 1,
        "inactive_mix": 0,
    }
    actual = {}
    for name, required in expected.items():
        project = save_fixture(out, name)
        bpy.ops.wm.open_mainfile(
            filepath=str(project), load_ui=False, use_scripts=False
        )
        scene = bpy.context.scene
        frame = scene.frame_current
        subframe = scene.frame_subframe
        actual[name] = detach_external_files(scene, bpy.context.view_layer)
        assert actual[name] == required, (name, actual[name], required)
        assert (scene.frame_current, scene.frame_subframe) == (frame, subframe)
        if name == "wide_film":
            assert abs(scene.objects["Span Control"]["clear_width_m"] - 1.6) < 1e-5
        assert bpy.data.images["local drafting image"].filepath.startswith(
            "/nonexistent/"
        )
        if name != "packed":
            assert bpy.data.images["shared image"].filepath.startswith("/nonexistent/")
        else:
            assert bpy.data.images["shared image"].packed_file
    (out / "results.json").write_text(json.dumps(actual, indent=2))
    print("Packing controls passed", json.dumps(actual))


if __name__ == "__main__":
    run(Path(sys.argv[sys.argv.index("--") + 1]).resolve())
