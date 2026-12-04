"""Identify file-backed inputs to the authored render while disconnecting external paths."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator

import bpy


def external_paths() -> dict[bpy.types.ID, str]:
    """Record external resource paths and redirect them before evaluating either pose.

    Returns:
        A datablock-to-path map. Generated, built-in and packed resources require no
        external file. An unused image is redirected just like a required texture.
    """
    paths = {}
    for group in (
        bpy.data.images,
        bpy.data.libraries,
        bpy.data.fonts,
        bpy.data.sounds,
        bpy.data.movieclips,
        bpy.data.cache_files,
        bpy.data.volumes,
    ):
        for block in group:
            path = block.filepath
            if (
                not path
                or path == "<builtin>"
                or getattr(block, "packed_file", None)
                or getattr(block, "packed_files", ())
            ):
                continue
            if isinstance(block, bpy.types.Image) and block.source in {
                "GENERATED",
                "VIEWER",
            }:
                continue
            paths[block] = os.path.normpath(
                bpy.path.abspath(path, library=block.library)
            )
    # Resolve paths while their owning libraries still have their original names.
    for block in paths:
        try:
            block.filepath = "/nonexistent/construction-site-dependency"
        except (AttributeError, RuntimeError):
            pass
    return paths


def contributes_geometry(obj: bpy.types.Object) -> bool:
    """Identify geometry, lights or instancers that can contribute directly to a render."""
    return not obj.hide_render and (
        obj.type
        in {
            "MESH",
            "CURVE",
            "SURFACE",
            "META",
            "FONT",
            "VOLUME",
            "POINTCLOUD",
            "CURVES",
            "LIGHT",
        }
        or obj.instance_type != "NONE"
    )


def render_roots(layer: bpy.types.LayerCollection) -> Iterator[bpy.types.Object]:
    """Yield objects connected through a render-enabled path of the saved view layer."""
    if layer.exclude or layer.collection.hide_render:
        return
    yield from (obj for obj in layer.collection.objects if contributes_geometry(obj))
    for branch in layer.children:
        yield from render_roots(branch)


def pointer_inputs(owner: bpy.types.bpy_struct) -> Iterator[bpy.types.ID]:
    """Read concrete datablock references from a node, modifier or particle settings."""
    for prop in owner.bl_rna.properties:
        if prop.type == "POINTER" and prop.identifier not in {"rna_type", "node_tree"}:
            value = getattr(owner, prop.identifier)
            if isinstance(value, bpy.types.ID):
                yield value


def node_dependencies(
    tree: bpy.types.NodeTree, modifier: bpy.types.Modifier | None = None
) -> Iterator[bpy.types.ID]:
    """Walk upstream from the active render outputs, including nested group interfaces.

    Args:
        tree: Surface, world, light or geometry node tree being rendered.
        modifier: Geometry Nodes modifier supplying per-object group input values.
    Yields:
        File-backed inputs and objects, materials or collections providing geometry.
        Disconnected nodes and unused group inputs do not contribute.
    """
    if isinstance(tree, bpy.types.ShaderNodeTree):
        output = tree.get_output_node("CYCLES")
    else:
        output = next(
            (n for n in tree.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output),
            None,
        )
    if output is None:
        return
    pending = [(socket, ()) for socket in output.inputs if socket.enabled]
    visited = set()
    while pending:
        socket, parents = pending.pop()
        signature = (socket, parents)
        if signature in visited:
            continue
        visited.add(signature)
        links = [link for link in socket.links if link.is_valid and not link.is_muted]
        if not links:
            value = getattr(socket, "default_value", None)
            if isinstance(value, bpy.types.ID):
                yield value
        for link in links:
            node, port = link.from_node, link.from_socket
            if node.mute:
                pending.extend(
                    (edge.from_socket, parents)
                    for edge in node.internal_links
                    if edge.to_socket == port
                )
            elif node.type == "GROUP" and node.node_tree:
                yield node.node_tree
                group_out = next(
                    (
                        n
                        for n in node.node_tree.nodes
                        if n.type == "GROUP_OUTPUT" and n.is_active_output
                    ),
                    None,
                )
                if group_out:
                    pending.extend(
                        (s, parents + (node,))
                        for s in group_out.inputs
                        if s.identifier == port.identifier
                    )
            elif node.type == "GROUP_INPUT":
                if parents:
                    group = parents[-1]
                    pending.extend(
                        (s, parents[:-1])
                        for s in group.inputs
                        if s.identifier == port.identifier
                    )
                elif modifier is not None:
                    value = modifier.get(port.identifier)
                    if isinstance(value, bpy.types.ID):
                        yield value
            elif (
                node.type == "MIX_SHADER"
                and not node.inputs[0].is_linked
                and node.inputs[0].default_value in (0.0, 1.0)
            ):
                # Cycles selects one closure when the unconnected mix factor is exactly an endpoint.
                selected = 2 if node.inputs[0].default_value == 1.0 else 1
                pending.append((node.inputs[selected], parents))
            elif (
                node.bl_idname == "GeometryNodeSwitch"
                and not node.inputs["Switch"].is_linked
            ):
                chosen = "True" if node.inputs["Switch"].default_value else "False"
                pending.append((node.inputs[chosen], parents))
            else:
                yield from pointer_inputs(node)
                pending.extend((s, parents) for s in node.inputs if s.enabled)


def material_slots(obj: bpy.types.Object) -> Iterator[bpy.types.Material]:
    """Yield materials assigned to faces or potentially used by render-time modifiers."""
    indices: Iterable[int] = range(len(obj.material_slots))
    if obj.type == "MESH" and not any(m.show_render for m in obj.modifiers):
        indices = {face.material_index for face in obj.data.polygons}
    for index in indices:
        if index < len(obj.material_slots) and (
            mat := obj.material_slots[index].material
        ):
            yield mat


def reachable_resources(
    scene: bpy.types.Scene, layer: bpy.types.ViewLayer
) -> set[bpy.types.ID]:
    """Collect datablocks feeding the current frame's Cycles geometry and lighting.

    Args:
        scene: Authored scene at the requested frame.
        layer: Saved active view layer. Multiple paths to the same object are allowed.
    Returns:
        Reachable resource identities including owning linked libraries. Viewport
        backgrounds, image empties, compositor, sequencer and unused datablocks
        do not contribute to the verifier cameras.
    """
    pending = [scene.world, *render_roots(layer.layer_collection)]
    seen = set()
    while pending:
        block = pending.pop()
        if block is None or block in seen:
            continue
        seen.add(block)
        pending.append(block.library)
        if isinstance(block, bpy.types.Object):
            if block.instance_type == "COLLECTION":
                pending.append(block.instance_collection)
            # An image empty supplies no Cycles geometry, even when used as a transform.
            if block.type in {"EMPTY", "CAMERA", "SPEAKER", "LIGHT_PROBE"}:
                continue
            pending.append(block.data)
            pending.extend(material_slots(block))
            for mod in block.modifiers:
                if mod.show_render:
                    pending.extend(pointer_inputs(mod))
                    if mod.type == "NODES" and mod.node_group:
                        pending.append(mod.node_group)
                        pending.extend(node_dependencies(mod.node_group, mod))
            for psys in block.particle_systems:
                pending.append(psys.settings)
        elif isinstance(block, bpy.types.Collection):
            if not block.hide_render:
                pending.extend(
                    obj for obj in block.objects if contributes_geometry(obj)
                )
                pending.extend(block.children)
        elif isinstance(block, (bpy.types.Material, bpy.types.World, bpy.types.Light)):
            if block.use_nodes and block.node_tree:
                pending.extend(node_dependencies(block.node_tree))
        elif isinstance(block, bpy.types.TextCurve):
            fonts = {
                (False, False): block.font,
                (True, False): block.font_bold,
                (False, True): block.font_italic,
                (True, True): block.font_bold_italic,
            }
            for bold, italic in {(v.use_bold, v.use_italic) for v in block.body_format}:
                pending.append(fonts[(bold, italic)])
        elif isinstance(block, bpy.types.Texture):
            pending.append(getattr(block, "image", None))
        elif isinstance(block, bpy.types.ParticleSettings):
            pending.extend(pointer_inputs(block))
    return seen


def detach_external_files(scene: bpy.types.Scene, layer: bpy.types.ViewLayer) -> int:
    """Disconnect external files and count those used in the stills, film and wider order.

    Args:
        scene: Reopened candidate scene, before the temporary verifier scene is created.
        layer: The view layer used for the illustrations and film.
    Returns:
        Count on the observed render paths. Both width revisions contribute.
        The saved property, opening frame and subframe are restored before return.
    """
    paths = external_paths()
    if not paths:
        return 0
    frame, subframe = scene.frame_current, scene.frame_subframe
    control = scene.objects.get("Span Control")
    width = control.get("clear_width_m") if control else None
    used = set()
    try:
        for pose in (1, 81, *range(101, 222, 6), 231, 241):
            scene.frame_set(pose)
            used.update(reachable_resources(scene, layer))
        if type(width) in (int, float):
            control["clear_width_m"] = 2.0
            control.update_tag()
            for pose in (149, 221):
                scene.frame_set(pose)
                used.update(reachable_resources(scene, layer))
    finally:
        if type(width) in (int, float):
            control["clear_width_m"] = width
            control.update_tag()
        scene.frame_set(frame, subframe=subframe)
    return len({paths[block] for block in used if block in paths})
