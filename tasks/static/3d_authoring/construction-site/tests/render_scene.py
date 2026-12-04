"""Open the submitted .blend and make trusted observations from the saved geometry.

Usage inside Blender: --python-exit-code 61 --python render_scene.py -- FILE DIR.
The root verifier runs this script with restricted privileges, a clean environment,
no auto-execution, no IP sockets, and a private scratch directory.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

import bpy
from mathutils import Vector
from PIL import Image

# Blender's --python starts in the isolated scratch directory, not beside this script.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_dependencies import detach_external_files


def scene_bounds(
    scene: bpy.types.Scene, metres: float
) -> tuple[list[float], list[float]] | None:
    """Measure visible evaluated geometry, including generated and instanced meshes.

    Args:
        scene: Active scene used to build the dependency graph.
        metres: Physical metres per Blender unit.
    Returns:
        World-space minimum and maximum in metres, or None for an empty scene.
    """
    graph = bpy.context.evaluated_depsgraph_get()
    minimum = [math.inf] * 3
    maximum = [-math.inf] * 3
    for instance in graph.object_instances:
        obj = instance.object
        if obj.hide_render or obj.type not in {
            "MESH",
            "CURVE",
            "SURFACE",
            "META",
            "FONT",
            "VOLUME",
            "POINTCLOUD",
            "CURVES",
        }:
            continue
        if obj.type == "MESH" and len(obj.data.polygons) == 0 and not obj.modifiers:
            continue
        if not instance.show_self or all(
            tuple(c) == (-1.0, -1.0, -1.0) for c in obj.bound_box
        ):
            continue
        for corner in obj.bound_box:
            point = instance.matrix_world @ Vector(corner)
            for axis in range(3):
                value = float(point[axis]) * metres
                minimum[axis] = min(minimum[axis], value)
                maximum[axis] = max(maximum[axis], value)
    if not all(math.isfinite(v) for v in minimum + maximum):
        return None
    return minimum, maximum


def ground_footprint(scene: bpy.types.Scene, metres: float) -> dict[str, object]:
    """Estimate the finite site footprint from near-grade upward-facing surfaces.

    Heights near the projected perimeter establish grade. A 1-metre sampling grid
    then measures row and column spans near grade. Medians reject isolated props
    and local holes. Distant plates large enough to be studio backdrops are ignored.
    This measurement depends on geometry and permits joined or instanced terrain.
    """
    graph = bpy.context.evaluated_depsgraph_get()
    down = Vector((0, 0, -1))

    def hit(x: float, y: float, top: float, bottom: float) -> float | None:
        """Return the first upward surface in the vertical segment, in metres."""
        for _ in range(6):
            if top <= bottom:
                return None
            success, point, normal, _, obj, transform = scene.ray_cast(
                graph,
                Vector((x, y, top)) / metres,
                down,
                distance=(top - bottom) / metres,
            )
            if not success:
                return None
            z = point.z * metres
            if normal.z > 0.15:
                world_corners = [transform @ Vector(c) for c in obj.bound_box]
                dx = (
                    max(v.x for v in world_corners) - min(v.x for v in world_corners)
                ) * metres
                dy = (
                    max(v.y for v in world_corners) - min(v.y for v in world_corners)
                ) * metres
                if dx < 85 or dy < 65:
                    return z
            top = z - 0.03
        return None

    heights = [
        z
        for x in range(-21, 22, 3)
        for y in range(-15, 16, 3)
        if (abs(x) >= 15 or abs(y) >= 12)
        and (z := hit(x + 0.23, y + 0.31, 80, -40)) is not None
    ]
    if not heights:
        return {"grade": None, "width": None, "depth": None, "center": None}
    grade = statistics.median(heights)
    rows: dict[int, list[float]] = {}
    cols: dict[int, list[float]] = {}
    for y in range(-29, 30):
        for x in range(-37, 38):
            if hit(x + 0.23, y + 0.31, grade + 1.25, grade - 1.25) is not None:
                rows.setdefault(y, []).append(x + 0.23)
                cols.setdefault(x, []).append(y + 0.31)
    # Central strips keep rounded or sloping site corners from fixing its dimensions.
    xspans = [
        (v[0] - 0.5, v[-1] + 0.5)
        for k, v in rows.items()
        if abs(k) <= 10 and len(v) >= 5
    ]
    yspans = [
        (v[0] - 0.5, v[-1] + 0.5)
        for k, v in cols.items()
        if abs(k) <= 14 and len(v) >= 5
    ]
    if not xspans or not yspans:
        return {"grade": grade, "width": None, "depth": None, "center": None}
    x0, x1 = [statistics.median(pair[i] for pair in xspans) for i in (0, 1)]
    y0, y1 = [statistics.median(pair[i] for pair in yspans) for i in (0, 1)]
    return {
        "grade": grade,
        "width": x1 - x0,
        "depth": y1 - y0,
        "center": [(x0 + x1) / 2, (y0 + y1) / 2],
    }


# Rays are tagged by physical projection and integer coordinates on a quarter-metre grid.
Ray = tuple[int, int, int]
Point = tuple[float, float, float]
# Depth, source object identity, hit position (metres), evaluated world-space normal.
Surface = tuple[float, str, Point, Point]
DepthMap = dict[Ray, Surface]
MachineDepths = tuple[DepthMap, DepthMap]
BAYS = {
    "digger": (-12, -7, 7, 9),
    "tipper": (10, -8, 7, 9),
    "mobile_crane": (12, 6, 10, 22),
    "mixer": (-13, 8, 7, 8),
}
RAY_DIRECTIONS = ((0, 1, 0), (1, 0, 0), (0, 0, -1))
GRID_METRES = 0.25


def machine_depths(
    scene: bpy.types.Scene, metres: float, grade: float
) -> dict[str, MachineDepths]:
    """Observe the first modeled surface from three directions in each machine bay.

    Args:
        scene: Isolated active scene evaluated at one of the requested poses.
        metres: Metres per Blender unit.
        grade: Measured elevation of the surrounding ground in metres.
    Returns:
        Upper and support depth maps per bay. Each hit retains its location, normal
        and source-object identity for in-memory editing. Object names are never
        matched to a convention and never contribute to the pose comparison.
    """
    graph = bpy.context.evaluated_depsgraph_get()
    results = {}
    for name, (x, y, radius, height) in BAYS.items():
        upper, base = {}, {}
        side = round(radius / GRID_METRES)
        for axis, orientation in enumerate(RAY_DIRECTIONS):
            direction = Vector(orientation)
            rows = (
                range(-side, side + 1)
                if axis == 2
                else range(1, round(height / GRID_METRES) + 1)
            )
            for u in range(-side, side + 1):
                across = u * GRID_METRES
                for v in rows:
                    elevation = v * GRID_METRES
                    if axis == 0:
                        origin = (x + across, y - radius, grade + elevation)
                    elif axis == 1:
                        origin = (x - radius, y + across, grade + elevation)
                    else:
                        origin = (x + across, y + elevation, grade + height + 2)
                    start = Vector(origin) / metres
                    length = height + 2 if axis == 2 else 2 * radius
                    ok, point, normal, _, obj, _ = scene.ray_cast(
                        graph, start, direction, distance=length / metres
                    )
                    if ok:
                        table = base if axis != 2 and elevation <= 1.0 else upper
                        table[axis, u, v] = (
                            (point - start).length * metres,
                            obj.original.name,
                            tuple(point * metres),
                            tuple(normal),
                        )
        results[name] = (upper, base)
    return results


def changed_rays(first: DepthMap, second: DepthMap) -> set[Ray]:
    """Return rays that gained, lost or displaced a visible surface by over 10 cm."""
    return {
        ray
        for ray in first.keys() | second.keys()
        if ray not in first
        or ray not in second
        or abs(first[ray][0] - second[ray][0]) > 0.10
    }


def pose_evidence(
    first: MachineDepths, second: MachineDepths
) -> dict[str, float | int | bool]:
    """Measure spatially contiguous changes above a parked, observed support.

    Args:
        first: Three physical projections of upper geometry and chassis at frame 1.
        second: The same projections at frame 81.
    Returns:
        Raw changed-ray counts/fractions, connected footprint spans, corroborating
        projection count and stationary base evidence. The semantic pose and its
        connections are judged separately from the programmatic movement witness.
    """
    upper, base = first
    next_upper, next_base = second
    changes = changed_rays(upper, next_upper)
    base_changes = changed_rays(base, next_base)
    stable = (base.keys() & next_base.keys()) - base_changes
    # A component is connected on this camera's physical grid. Isolated specks in
    # different positions cannot combine to look like one moving working part.
    pending = set(changes)
    spans = [0.0, 0.0, 0.0]
    while pending:
        start = pending.pop()
        axis, u, v = start
        seeds = [(u, v)]
        min_u = max_u = u
        min_v = max_v = v
        count = 0
        while seeds:
            u, v = seeds.pop()
            count += 1
            min_u = min(min_u, u)
            max_u = max(max_u, u)
            min_v = min(min_v, v)
            max_v = max(max_v, v)
            for du, dv in (
                (-1, -1),
                (-1, 0),
                (-1, 1),
                (0, -1),
                (0, 1),
                (1, -1),
                (1, 0),
                (1, 1),
            ):
                key = axis, u + du, v + dv
                if key in pending:
                    pending.remove(key)
                    seeds.append((key[1], key[2]))
        if count >= 4:
            spans[axis] = max(
                spans[axis], math.hypot(max_u - min_u, max_v - min_v) * GRID_METRES
            )
    directions = sum(span >= 0.5 for span in spans)
    base_fraction = len(base_changes) / max(1, len(base.keys() | next_base.keys()))
    base_directions = len({ray[0] for ray in stable})
    return {
        "upper_changed_rays": len(changes),
        "upper_changed_fraction": len(changes)
        / max(1, len(upper.keys() | next_upper.keys())),
        "base_changed_fraction": base_fraction,
        "stationary_base_rays": len(stable),
        "stationary_base_projections": base_directions,
        "supported_projections": directions,
        "largest_patch_span_metres": max(spans),
        "motion_supported": directions >= 2
        and max(spans) >= 0.75
        and len(stable) >= 8
        and base_directions == 2
        and base_fraction <= 0.20,
    }


def patch_has_form(samples: list[tuple[Ray, Surface]]) -> bool:
    """Require several separated hit locations and two nonparallel surface orientations."""
    if len(samples) < 3:
        return False
    origin = Vector(samples[0][1][2])
    normal = Vector(samples[0][1][3])
    return any((Vector(hit[2]) - origin).length >= 0.30 for _, hit in samples) and any(
        abs(normal.dot(Vector(hit[3]))) < 0.94 for _, hit in samples
    )


def resample_surface(
    scene: bpy.types.Scene, metres: float, ray: Ray, hit: Surface
) -> bool:
    """Return whether a short independent cast still meets the original surface within 3 cm."""
    direction = Vector(RAY_DIRECTIONS[ray[0]])
    start = (Vector(hit[2]) - 0.30 * direction) / metres
    ok, point, _, _, obj, _ = scene.ray_cast(
        bpy.context.evaluated_depsgraph_get(), start, direction, distance=0.62 / metres
    )
    return bool(
        ok
        and obj.original.name == hit[1]
        and (point * metres - Vector(hit[2])).length <= 0.03
    )


def localized_modifier(
    obj: bpy.types.Object, centre: Vector, metres: float
) -> tuple[bpy.types.Modifier, bpy.types.NodeTree]:
    """Apply a reversible downstream edit to points within 1.5 metres of an observed part.

    A Geometry Nodes Set Position works on existing mesh, rigged, keyed and generated
    surfaces in the already evaluated pose. The probe edits a visible region without
    requiring an author-chosen node, bone, hierarchy or topology. The caller removes
    the temporary modifier and node tree after measuring surface and support changes.
    """
    tree = bpy.data.node_groups.new(
        "Temporary local edit measurement", "GeometryNodeTree"
    )
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(
            name="Geometry", in_out=direction, socket_type="NodeSocketGeometry"
        )
    entry = tree.nodes.new("NodeGroupInput")
    output = tree.nodes.new("NodeGroupOutput")
    # Realize procedural instances in this temporary downstream modifier only.
    realize = tree.nodes.new("GeometryNodeRealizeInstances")
    shift = tree.nodes.new("GeometryNodeSetPosition")
    pos = tree.nodes.new("GeometryNodeInputPosition")
    relative = tree.nodes.new("ShaderNodeVectorMath")
    relative.operation = "SUBTRACT"
    relative.inputs[1].default_value = obj.matrix_world.inverted_safe() @ (
        centre / metres
    )
    scale = tree.nodes.new("ShaderNodeVectorMath")
    scale.operation = "MULTIPLY"
    scale.inputs[1].default_value = tuple(
        abs(s) * metres for s in obj.matrix_world.to_scale()
    )
    length = tree.nodes.new("ShaderNodeVectorMath")
    length.operation = "LENGTH"
    select = tree.nodes.new("ShaderNodeMath")
    select.operation = "LESS_THAN"
    select.inputs[1].default_value = 1.5
    shift.inputs["Offset"].default_value = obj.matrix_world.to_3x3().inverted_safe() @ (
        Vector((0.18, 0.14, 0.15)) / metres
    )
    for source, target in (
        (entry.outputs["Geometry"], realize.inputs["Geometry"]),
        (realize.outputs["Geometry"], shift.inputs["Geometry"]),
        (pos.outputs[0], relative.inputs[0]),
        (relative.outputs[0], scale.inputs[0]),
        (scale.outputs[0], length.inputs[0]),
        (length.outputs["Value"], select.inputs[0]),
        (select.outputs[0], shift.inputs["Selection"]),
        (shift.outputs["Geometry"], output.inputs["Geometry"]),
    ):
        tree.links.new(source, target)
    mod = obj.modifiers.new("Transient localized geometry edit", "NODES")
    mod.node_group = tree
    return mod, tree


def evaluated_points(obj: bpy.types.Object, metres: float) -> list[Point]:
    """Snapshot evaluated vertex positions in metres, after upstream rigs and modifiers."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        if mesh is None:
            return []
        matrix = evaluated.matrix_world
        return [tuple((matrix @ v.co) * metres) for v in mesh.vertices]
    finally:
        evaluated.to_mesh_clear()


def moved_patch(before: list[Point], after: list[Point]) -> bool:
    """Confirm that several separated, noncollinear vertices shared the requested offset."""
    if len(before) != len(after) or not before:
        return False
    offset = Vector((0.18, 0.14, 0.15))
    group = [
        Vector(a)
        for a, b in zip(before, after, strict=True)
        if (Vector(b) - Vector(a) - offset).length < 0.035
    ]
    if len(group) < 3:
        return False
    origin = group[0]
    axis = max((p - origin for p in group), key=lambda v: v.length_squared)
    return axis.length > 0.20 and any(
        (p - origin).cross(axis).length > 0.018 for p in group
    )


def edits_upper_only(
    scene: bpy.types.Scene,
    metres: float,
    patches: list[tuple[Ray, Surface]],
    anchors: list[tuple[Ray, Surface]],
) -> bool:
    """See whether a volumetric upper surface moved while the measured support stayed put."""
    altered = [
        sample for sample in patches if not resample_surface(scene, metres, *sample)
    ]
    if not patch_has_form(altered):
        return False
    stationary = sum(resample_surface(scene, metres, *sample) for sample in anchors)
    return stationary >= 0.85 * len(anchors)


def inside_bay(hit: Surface, x: float, y: float, radius: float) -> bool:
    """Identify observations near the published machine position by horizontal distance."""
    return math.hypot(hit[2][0] - x, hit[2][1] - y) <= radius


def editable_machines(
    scene: bpy.types.Scene,
    metres: float,
    grade: float,
    first: dict[str, MachineDepths],
    second: dict[str, MachineDepths],
) -> dict[str, bool]:
    """Perform local edits on the modeled working areas and verify their evaluated response.

    Args:
        scene: Active scene restored to frame 1 after both poses have been sampled.
        metres: Physical metres per Blender unit.
        grade: Height of the surrounding site in metres.
        first: Frame-1 upper and support surfaces in the four published work areas.
        second: Corresponding frame-81 samples used to prioritize visible working parts.
    Returns:
        One flag per machine. Several upper-surface observations must actually move
        during a reversible local edit while most independent chassis probes stay fixed.
        For separate native parts the first probe moves the part; joined/rigged/
        generated geometry can instead demonstrate a downstream local shape adjustment.
    """
    import collections

    outcomes = {}
    for name, (upper, base) in first.items():
        key = "crane" if name == "mobile_crane" else name
        outcomes[key] = False
        cx, cy, _, _ = BAYS[name]

        changed = changed_rays(upper, second[name][0])
        preferred = collections.Counter(
            hit[1]
            for ray, hit in upper.items()
            if ray in changed and inside_bay(hit, cx, cy, 8)
        )
        by_object = collections.defaultdict(list)
        for ray, hit in upper.items():
            if hit[2][2] >= grade + 1.05 and inside_bay(hit, cx, cy, 8):
                by_object[hit[1]].append((ray, hit))
        raw_anchors = [
            (ray, hit) for ray, hit in base.items() if inside_bay(hit, cx, cy, 5.5)
        ]
        if len(raw_anchors) < 8 or len({ray[0] for ray, _ in raw_anchors}) < 2:
            continue
        anchors = raw_anchors[:: max(1, len(raw_anchors) // 60)]
        ordered = sorted(
            by_object,
            key=lambda ident: (preferred[ident], len(by_object[ident])),
            reverse=True,
        )
        for ident in ordered[:32]:
            obj = bpy.data.objects.get(ident)
            if (
                not obj
                or (obj.library and not obj.override_library)
                or obj.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"}
            ):
                continue
            if not obj.data:
                continue
            samples = by_object[ident]
            candidate = [s for s in samples if s[0] in changed] or samples
            # Focus the camera witnesses on the work end. A median side hit can be
            # on the parked chassis even when the tagged ray also saw the moving arm.
            above = sorted(candidate, key=lambda sample: sample[1][2][2], reverse=True)
            highest = above[: max(3, len(above) // 4)]
            centre = sum(
                (Vector(hit[2]) for _, hit in highest), Vector((0, 0, 0))
            ) / len(highest)
            local = [s for s in samples if (Vector(s[1][2]) - centre).length <= 2.2]
            if not patch_has_form(local):
                continue
            local = local[:: max(1, len(local) // 90)]
            # Establish both baseline surfaces before interpreting any perturbation.
            local = [s for s in local if resample_surface(scene, metres, *s)]
            reference = [s for s in anchors if resample_surface(scene, metres, *s)]
            if not patch_has_form(local) or len(reference) < 8:
                continue
            previous = obj.delta_location.copy()
            try:
                obj.delta_location += Vector((0.18, 0.14, 0.15)) / metres
                bpy.context.view_layer.update()
                outcomes[key] = edits_upper_only(scene, metres, local, reference)
            finally:
                obj.delta_location = previous
                bpy.context.view_layer.update()
            if outcomes[key]:
                break
            # An isolated eight-corner primitive has no distinct modeled work end
            # to adjust on its own. Keep the whole-part probe available for such a
            # piece when it really is independent of a separately modeled chassis.
            if (
                obj.type == "MESH"
                and len(obj.data.vertices) == 8
                and len(
                    {
                        tuple(round(abs(x), 4) for x in face.normal)
                        for face in obj.data.polygons
                    }
                )
                <= 3
                and not obj.modifiers
                and not obj.data.shape_keys
            ):
                continue
            if obj.type not in {"MESH", "CURVE", "FONT"}:
                continue
            initial_points = evaluated_points(obj, metres)
            modifier, tree = localized_modifier(obj, centre, metres)
            try:
                bpy.context.view_layer.update()
                outcomes[key] = moved_patch(
                    initial_points, evaluated_points(obj, metres)
                ) and edits_upper_only(scene, metres, local, reference)
            finally:
                obj.modifiers.remove(modifier)
                bpy.data.node_groups.remove(tree)
                bpy.context.view_layer.update()
            if outcomes[key]:
                break
    return outcomes


def studio_geometry(scene: bpy.types.Scene, metres: float) -> None:
    """Switch the last view to neutral clay and studio lights to expose real forms.

    Args:
        scene: Isolated camera scene after all ordinary authored-light views.
        metres: Scene scale for the area and position of the studio key.
    """
    clay = bpy.data.materials.new("Verifier opaque matte")
    clay.diffuse_color = (0.6, 0.6, 0.6, 1)
    for layer in scene.view_layers:
        layer.material_override = clay
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
    world = bpy.data.worlds.new("Verifier skylight")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.35, 0.35, 0.35, 1)
    scene.world = world
    sun = bpy.data.lights.new("Verifier raking sun", "SUN")
    sun.energy = 4
    sun.angle = math.radians(12)
    lamp = bpy.data.objects.new("Verifier raking sun", sun)
    scene.collection.objects.link(lamp)
    lamp.location = Vector((-18, -22, 35)) / metres
    lamp.rotation_euler = (-lamp.location).to_track_quat("-Z", "Y").to_euler()


def copy_color_management(source: bpy.types.Scene, target: bpy.types.Scene) -> None:
    """Transfer Blender's display and scene-to-display transform to the fixed cameras.

    Args:
        source: Authored scene at the frame being captured, or the stock neutral scene.
        target: Isolated camera scene. Its render engine and output paths stay verifier-owned.
    """
    target.display_settings.display_device = source.display_settings.display_device
    original, settings = source.view_settings, target.view_settings
    settings.view_transform = original.view_transform
    settings.look = original.look
    settings.exposure = original.exposure
    settings.gamma = original.gamma
    settings.use_hdr_view = original.use_hdr_view
    settings.use_curve_mapping = original.use_curve_mapping
    if not original.use_curve_mapping:
        return
    source_curve, target_curve = original.curve_mapping, settings.curve_mapping
    target_curve.use_clip = False
    for axis in ("x", "y"):
        lower, upper = f"clip_min_{axis}", f"clip_max_{axis}"
        # Blender clamps either bound to the current opposite bound. First widen
        # the interval when the supplied bounds lie entirely to one side of it.
        setattr(
            target_curve,
            lower,
            min(getattr(target_curve, lower), getattr(source_curve, lower)),
        )
        setattr(target_curve, upper, getattr(source_curve, upper))
        setattr(target_curve, lower, getattr(source_curve, lower))
    for key in ("tone", "extend", "black_level", "white_level"):
        setattr(target_curve, key, getattr(source_curve, key))
    for authored, copied in zip(source_curve.curves, target_curve.curves, strict=True):
        # Blender keeps two endpoints. Recreate the intervening handles for each channel.
        while len(copied.points) > 2:
            copied.points.remove(copied.points[1])
        for i in (0, -1):
            copied.points[i].location = authored.points[i].location
            copied.points[i].handle_type = authored.points[i].handle_type
        for point in list(authored.points)[1:-1]:
            copied.points.new(*point.location).handle_type = point.handle_type
    target_curve.use_clip = source_curve.use_clip
    target_curve.update()


def set_evidence_frame(
    source: bpy.types.Scene, target: bpy.types.Scene, frame: int
) -> None:
    """Evaluate authored animation and give native spatial probes the render-visible geometry.

    Args:
        source: Original scene, including any animated scene-level exposure settings.
        target: Active verifier scene sharing the submitted objects and collections.
        frame: Requested pose. Render flags are read after evaluation, including when
            the stored opening frame differs from both requested poses.
    """
    # A viewport-only key can hide geometry that Cycles still renders. In this
    # disposable scene use the artist's render channel for both representations.
    visibility_actions = set()
    for action in bpy.data.actions:
        for curve in action.fcurves:
            if curve.data_path in ("hide_viewport", "hide_render"):
                visibility_actions.add(action)
            if curve.data_path == "hide_viewport":
                curve.mute = True
    refresh = []
    for owner in (*bpy.data.collections, *bpy.data.objects):
        animation = getattr(owner, "animation_data", None)
        if not animation:
            continue
        has_visibility = animation.action in visibility_actions or bool(
            animation.nla_tracks
        )
        for driver in animation.drivers:
            if driver.data_path in ("hide_viewport", "hide_render"):
                has_visibility = True
            if driver.data_path == "hide_viewport":
                driver.mute = True
        if has_visibility:
            refresh.append(owner)
    # Blender can skip animation on an object the previous probe disabled in
    # the viewport. Wake those objects before evaluating the next render pose.
    for collection in bpy.data.collections:
        if collection.hide_viewport:
            collection.hide_viewport = False
    for obj in bpy.data.objects:
        if obj.hide_viewport:
            obj.hide_viewport = False
    bpy.context.view_layer.update()
    source.frame_set(frame)
    target.frame_set(frame)
    for collection in bpy.data.collections:
        if collection.hide_viewport != collection.hide_render:
            collection.hide_viewport = collection.hide_render
    bpy.context.view_layer.update()
    for obj in bpy.data.objects:
        if obj.hide_viewport != obj.hide_render:
            obj.hide_viewport = obj.hide_render
    bpy.context.view_layer.update()
    if refresh:
        # Rebuild Blender's viewport ray-cast caches after an animated swap.
        for owner in refresh:
            if isinstance(owner, bpy.types.Object):
                owner.update_tag(refresh={"OBJECT", "DATA"})
                if owner.data:
                    owner.data.update_tag()
            else:
                owner.update_tag()
        bpy.context.view_layer.update()
        target.frame_set(frame)


def render_crew_sector(
    scene: bpy.types.Scene,
    camera: bpy.types.Object,
    metres: float,
    target: Vector,
    eyes: list[list[float]],
    field_width: float,
    pixels: tuple[int, int],
    destination: Path,
) -> None:
    """Photograph one quadrant from opposite sides and stack the two native frames.

    Args:
        scene: Evaluated artist-lighting scene with the frame's color settings.
        camera: Reusable orthographic verifier camera.
        metres: Metres per Blender unit.
        target: Sector centre in Blender world units.
        eyes: Eye positions in metres, ordered access side then rear side.
        field_width: Horizontal field in metres, including overlap with adjacent sectors.
        pixels: Pixel dimensions of each full-resolution panel.
        destination: JPEG shared by the blind and paired judge requests.
    """
    width, height = pixels
    with Image.new("RGB", (width, height * len(eyes))) as sheet:
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGB"
        scene.render.image_settings.color_depth = "8"
        scene.render.resolution_x, scene.render.resolution_y = width, height
        camera.data.ortho_scale = field_width / metres
        for row, eye in enumerate(eyes):
            camera.location = Vector(eye) / metres
            camera.rotation_euler = (
                (target - camera.location).to_track_quat("-Z", "Y").to_euler()
            )
            panel = destination.with_suffix(".png")
            scene.render.filepath = str(panel)
            bpy.ops.render.render(scene=scene.name, write_still=True)
            with Image.open(panel) as image:
                sheet.paste(image.convert("RGB"), (0, row * height))
            panel.unlink()
        # The PNGs already have the authored display transform; preserve those pixels.
        sheet.save(
            destination, quality=scene.render.image_settings.quality, subsampling=0
        )
    scene.render.image_settings.file_format = "JPEG"
    scene.render.resolution_x, scene.render.resolution_y = 704, 528


def match_layer(
    source: bpy.types.LayerCollection, target: bpy.types.LayerCollection
) -> None:
    """Reproduce saved render exclusions by collection path in a clean view layer."""
    target.exclude = source.exclude
    target.holdout = source.holdout
    target.indirect_only = source.indirect_only
    for branch in target.children:
        original = source.children.get(branch.name)
        if original:
            match_layer(original, branch)


def render(
    source: Path,
    output: Path,
    only_view: str | None = None,
    *,
    measure_only: bool = False,
) -> None:
    """Render one self-contained submission; distinguish unreadable files from grader errors.

    Args:
        source: Staged binary Blender project.
        output: Writable scratch directory for scene measurements and JPEGs.
        only_view: Authoring convenience to refresh one named camera without rewriting other evidence.
        measure_only: Reopen the file and recheck the physical evidence without photographing it.
    """
    output.mkdir(parents=True, exist_ok=True)
    try:
        bpy.ops.wm.open_mainfile(
            filepath=str(source.resolve()), use_scripts=False, load_ui=False
        )
    except RuntimeError as exc:
        (output / "scene.json").write_text(
            json.dumps(
                {
                    "invalid": "Blender could not open the submitted project",
                    "detail": str(exc)[:500],
                }
            )
        )
        return
    original = bpy.context.scene
    saved_frame = original.frame_current
    external = detach_external_files(original, bpy.context.view_layer)
    metres = (
        original.unit_settings.scale_length
        if original.unit_settings.system != "NONE"
        else 1.0
    )
    source_layer = bpy.context.view_layer
    scene = bpy.data.scenes.new("Fixed verifier cameras")
    scene.world = original.world
    for collection in original.collection.children:
        scene.collection.children.link(collection)
    for obj in original.collection.objects:
        scene.collection.objects.link(obj)
    target_layer = scene.view_layers[0]
    for child in target_layer.layer_collection.children:
        match_layer(source_layer.layer_collection.children[child.name], child)
    bpy.context.window.scene = scene
    bpy.context.window.view_layer = target_layer
    set_evidence_frame(original, scene, 1)
    if only_view is None:
        bounds = scene_bounds(scene, metres)
        ground = ground_footprint(scene, metres) if bounds else {}
        editable = {}
        movements = {}
        if bounds is not None:
            z0 = ground.get("grade") or 0.0
            before = machine_depths(scene, metres, z0)
            set_evidence_frame(original, scene, 81)
            after = machine_depths(scene, metres, z0)
            movements = {key: pose_evidence(before[key], after[key]) for key in before}
            set_evidence_frame(original, scene, 1)
            editable = editable_machines(scene, metres, z0, before, after)
        (output / "scene.json").write_text(
            json.dumps(
                {
                    "bounds_metres": bounds,
                    "external_files": external,
                    "ground": ground,
                    "saved_frame": saved_frame,
                    "editable_machines": editable,
                    "pose_geometry": movements,
                }
            )
        )
        if bounds is None or measure_only:
            return
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    # The packaged CPU Cycles build has no OpenImageDenoise. Adaptive sampling
    # spends the extra rays on glazing, shadow detail and thin rigging.
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.use_denoising = False
    for layer in scene.view_layers:
        if hasattr(layer.cycles, "use_denoising"):
            layer.cycles.use_denoising = False
    scene.cycles.max_bounces = 8
    scene.render.resolution_x, scene.render.resolution_y = 704, 528
    scene.render.resolution_percentage = 100
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.use_freestyle = False
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 88
    camera = bpy.data.cameras.new("Fixed verifier lens")
    camera.type = "ORTHO"
    camera.clip_start, camera.clip_end = 0.04 / metres, 500 / metres
    cam_obj = bpy.data.objects.new("Fixed verifier camera", camera)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    views = json.loads(Path(__file__).with_name("views.json").read_text())
    if only_view is not None:
        if only_view not in {view["id"] for view in views}:
            raise ValueError("unknown view")
        views = [view for view in views if view["id"] == only_view]
    neutral = bpy.data.scenes.new("Verifier neutral display")
    current_frame = None
    for view in views:
        is_sector = "eyes" in view
        scene.cycles.samples = 64 if is_sector else 192
        scene.cycles.adaptive_min_samples = 16 if is_sector else 24
        scene.cycles.adaptive_threshold = 0.045 if is_sector else 0.025
        frame = view.get("frame", 1)
        if frame != current_frame:
            set_evidence_frame(original, scene, frame)
            copy_color_management(original, scene)
            current_frame = frame
        if view["id"] == "geometry":
            copy_color_management(neutral, scene)
        if "eyes" in view:
            render_crew_sector(
                scene,
                cam_obj,
                metres,
                Vector(view["target"]) / metres,
                view["eyes"],
                view["width"],
                tuple(view["panel_pixels"]),
                output / (view["id"] + ".jpg"),
            )
            continue
        if view["id"] == "geometry":
            studio_geometry(scene, metres)
        eye, target = Vector(view["eye"]) / metres, Vector(view["target"]) / metres
        cam_obj.location = eye
        cam_obj.rotation_euler = (target - eye).to_track_quat("-Z", "Y").to_euler()
        camera.ortho_scale = view["width"] / metres
        scene.render.filepath = str(output.resolve() / (view["id"] + ".jpg"))
        bpy.ops.render.render(scene=scene.name, write_still=True)


if __name__ == "__main__":
    source_file, output_dir, *single = sys.argv[sys.argv.index("--") + 1 :]
    if len(single) > 1:
        raise ValueError("at most one view may be selected")
    if single == ["--measure-only"]:
        render(Path(source_file), Path(output_dir), measure_only=True)
    else:
        render(Path(source_file), Path(output_dir), single[0] if single else None)
