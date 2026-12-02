"""Measure the delivered bridge from evaluated, render-visible surfaces in Blender metres."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Any

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from render_scene import set_evidence_frame

ROLES = ("Span", "Bearings", "Tackle")
PICKUP, LAND = (3.5, 3.3), (7.3, -1.3)
FRAMES = tuple(range(101, 197, 6)) + tuple(range(197, 242))
AXIS = Vector((0, 0, 1))


@dataclass
class Surface:
    """World-metre surface of a handoff collection after modifiers and instancing."""

    tree: BVHTree
    points: list[Vector]
    low: Vector
    high: Vector
    vertical_gap: float


def surfaces(scene: bpy.types.Scene, metres: float) -> dict[str, Surface]:
    """Collect evaluated polygons for each requested public handoff collection.

    Args:
        scene: Active rendered site at the requested frame and revision.
        metres: Physical length of a Blender unit.
    Returns:
        Nonempty geometry by role. Nested collections, curve bevels, modifiers and
        object instances all contribute actual faces. An empty/marker contributes none.
    """
    graph = bpy.context.evaluated_depsgraph_get()
    memberships = {
        role: set(c.all_objects) if (c := bpy.data.collections.get(role)) else set()
        for role in ROLES
    }
    vertices: dict[str, list[Vector]] = {r: [] for r in ROLES}
    polygons: dict[str, list[tuple[int, ...]]] = {r: [] for r in ROLES}
    for item in graph.object_instances:
        obj = item.object
        if obj.hide_render or obj.type not in {
            "MESH",
            "CURVE",
            "FONT",
            "SURFACE",
            "META",
        }:
            continue
        owner = (
            item.parent.original if item.is_instance and item.parent else obj.original
        )
        roles = [
            r
            for r in ROLES
            if owner in memberships[r] or obj.original in memberships[r]
        ]
        if not roles:
            continue
        mesh = obj.to_mesh()
        if mesh is None:
            continue
        try:
            pts = [(item.matrix_world @ v.co) * metres for v in mesh.vertices]
            for role in roles:
                offset = len(vertices[role])
                vertices[role].extend(pts)
                polygons[role].extend(
                    tuple(i + offset for i in p.vertices) for p in mesh.polygons
                )
        finally:
            obj.to_mesh_clear()
    result = {}
    for role, pts in vertices.items():
        if polygons[role]:
            largest_gap = 0.0
            if role == "Tackle":
                # A long thin wire spans every intervening height even when it
                # has only two rings of vertices. Disconnected terminals do not.
                bands = sorted(
                    (min(pts[i].z for i in face), max(pts[i].z for i in face))
                    for face in polygons[role]
                )
                top = bands[0][1]
                for bottom, upper in bands[1:]:
                    largest_gap = max(largest_gap, bottom - top)
                    top = max(top, upper)
            result[role] = Surface(
                BVHTree.FromPolygons(pts, polygons[role]),
                pts,
                Vector(tuple(min(p[i] for p in pts) for i in range(3))),
                Vector(tuple(max(p[i] for p in pts) for i in range(3))),
                largest_gap,
            )
    return result


def walking_surface(
    span: Surface, x: float, y: float, z: float, offset: float
) -> list[float]:
    """Measure real tread on both sides at five stations across the walkable deck.

    Args:
        span: Native span surface, including grating and steelwork.
        x: Longitudinal centre, in metres.
        y: Lateral centre, in metres.
        z: Observed top of the walking surface near its centre.
        offset: Absolute distance out from the centreline.
    Returns:
        Fraction of the five longitudinal patches with plate or repeated grating
        at walking height on each side. Isolated rails and bearer flanges do not qualify.
    """
    levels = []
    for sign in (-1, 1):
        supported = 0
        for station in (-2.1, -1.02, 0, 1.02, 2.1):
            hits = 0
            for i in range(11):
                for dy in (-0.012, 0.013):
                    p = span.tree.ray_cast(
                        Vector(
                            (
                                x + station + (i - 5) * 0.027,
                                y + sign * (offset + dy),
                                z + 0.030,
                            )
                        ),
                        -AXIS,
                        0.061,
                    )[0]
                    hits += p is not None
            supported += hits >= 3
        levels.append(supported / 5)
    return levels


def contacts(span: Surface, seats: Surface | None, cx: float, cy: float) -> list[bool]:
    """Find actual bearing patches beneath both side girders at each end.

    Args:
        span: Evaluated bridge at this frame and width.
        seats: Trestles and permanent seats, if supplied.
        cx: Span centre along X.
        cy: Span centre along Y.
    Returns:
        Four contact flags, west/south, west/north, east/south and east/north.
        The opposed surface hits must align in plan and in height.
    """
    result = []
    half = (span.high.y - span.low.y) / 2
    for end in (-1, 1):
        for side in (-1, 1):
            aligned = 0
            for dx in (-0.12, -0.06, 0, 0.06, 0.12):
                for inset in (0.024, 0.052, 0.081, 0.103):
                    origin = Vector(
                        (
                            cx + end * 2.8 + dx,
                            cy + side * (half - inset),
                            span.low.z - 0.15,
                        )
                    )
                    lower = span.tree.ray_cast(origin, AXIS, 0.45)[0]
                    if lower is not None and seats:
                        upper = seats.tree.ray_cast(lower + AXIS * 0.095, -AXIS, 0.20)[
                            0
                        ]
                        if upper is not None and abs(lower.z - upper.z) <= 0.075:
                            aligned += 1
            result.append(aligned >= 2)
    return result


def terminal_distances(
    span: Surface, tackle: Surface | None, cx: float, cy: float
) -> tuple[list[float | None], list[list[float]]]:
    """Locate the four lowest bridle ends and measure their distance to visible span material.

    Args:
        span: Fabricated span with inboard lifting fittings.
        tackle: Hoist block and bridle, omitting the long running rope.
        cx: Span centre X.
        cy: Span centre Y.
    Returns:
        Nearest material gaps for four separate inboard quadrants, plus terminal
        centres in span coordinates. Widely displaced tackle has missing terminals.
    """
    gaps, pins = [], []
    for sx in (-1, 1):
        for sy in (-1, 1):
            pts = (
                [
                    p
                    for p in tackle.points
                    if p.z <= tackle.low.z + 0.12
                    and 0.12 < (p.x - cx) * sx < 2.98
                    and 0.05 < (p.y - cy) * sy < 0.81
                ]
                if tackle
                else []
            )
            d = [
                hit[3] for p in pts if (hit := span.tree.find_nearest(p))[0] is not None
            ]
            gaps.append(round(min(d), 4) if d else None)
            if pts:
                pins.append(
                    [
                        round(statistics.median(p[i] for p in pts) - v, 3)
                        for i, v in enumerate((cx, cy, span.low.z))
                    ]
                )
    return gaps, pins


def observe(
    scene: bpy.types.Scene,
    metres: float,
    frame: int,
    *,
    fabrication: bool = False,
    pick_sites: list[list[float]] | None = None,
) -> dict[str, Any]:
    """Scrub the saved animation and measure the geometry currently carrying the load.

    Args:
        scene: Artist's active scene, reopened in the isolated renderer.
        metres: Physical scale of one world unit.
        frame: Point in the published installation timeline.
        fabrication: Also measure actual deck reach, truss widths and open depth.
        pick_sites: Positions of the four bridle terminals relative to the span
            in nominal flight, used to examine the actual steel below those points.
    Returns:
        Compact raw measurements. An absent span has no position or usable contacts.
    """
    set_evidence_frame(scene, scene, frame)
    groups = surfaces(scene, metres)
    span = groups.get("Span")
    if not span:
        return {}
    c = (span.high + span.low) * 0.5
    tackle = groups.get("Tackle")
    gaps, pins = terminal_distances(span, tackle, c.x, c.y)
    obs = {
        "center": [round(c.x, 4), round(c.y, 4), round(span.low.z, 4)],
        "extent": [round(n, 4) for n in span.high - span.low],
        "contacts": contacts(span, groups.get("Bearings"), c.x, c.y),
        "gaps": gaps,
        "pins": pins,
        "tackle_low": round(tackle.low.z, 4) if tackle else None,
        "tackle_gap": round(tackle.vertical_gap, 4) if tackle else None,
    }
    if fabrication:
        samples = []
        for i in range(35):
            p = span.tree.ray_cast(
                Vector((c.x + (i - 17) * 0.087, c.y + 0.09, span.low.z + 0.48)),
                -AXIS,
                0.55,
            )[0]
            if p is not None:
                samples.append(p.z)
        if samples:
            z = statistics.median(samples)
            obs["tread"] = {
                str(d): walking_surface(span, c.x, c.y, z, d)
                for d in (0.72, 0.89, 0.94)
            }
        # Determine clear width from the inside faces at several X stations and
        # a range of heights in the side trusses; the outer bounds include bolts.
        inside = []
        for sign in (-1, 1):
            distances = []
            for x in (-2.35, -1.05, 0, 1.05, 2.35):
                for h in (0.06, 0.08, 0.31, 0.35, 0.58, 0.86, 1.06, 1.28):
                    p = span.tree.ray_cast(
                        Vector((c.x + x, c.y, span.low.z + h)),
                        Vector((0, sign, 0)),
                        1.35,
                    )[0]
                    if p is not None and 0.65 < abs(p.y - c.y) < 1.2:
                        distances.append(abs(p.y - c.y))
            inside.append(round(statistics.median(distances), 4) if distances else None)
        obs["inside"] = inside
        # Compare the artist's own bay stations and the actual pick-eye steel
        # before/after the edit. The sample points travel with the span.
        profile = []
        for sign in (-1, 1):
            mask = []
            for h in (0.48, 0.68, 0.88, 1.10):
                for i in range(75):
                    start = Vector(
                        (
                            c.x - 2.96 + 0.08 * i,
                            c.y + sign * (span.high.y - span.low.y) * 0.5 + sign * 0.14,
                            span.low.z + h,
                        )
                    )
                    mask.append(
                        "1"
                        if span.tree.ray_cast(start, Vector((0, -sign, 0)), 0.37)[0]
                        is not None
                        else "0"
                    )
            profile.append("".join(mask))
        obs["bay_section"] = profile
        eyes = []
        for px, py, pz in pick_sites if pick_sites is not None else pins:
            heights = []
            for ix in (-2, -1, 0, 1, 2):
                for iy in (-2, -1, 0, 1, 2):
                    start = Vector(
                        (
                            c.x + px + ix * 0.055,
                            c.y + py + iy * 0.055,
                            span.low.z + pz + 0.24,
                        )
                    )
                    pt = span.tree.ray_cast(start, -AXIS, 0.68)[0]
                    heights.append(
                        round(pt.z - span.low.z, 3) if pt is not None else None
                    )
            eyes.append(heights)
        obs["eye_sections"] = eyes
        if frame >= 197:
            depths = []
            graph = bpy.context.evaluated_depsgraph_get()
            for dx in (-1.2, -0.5, 0, 0.5, 1.2):
                hit, p, *_ = scene.ray_cast(
                    graph,
                    Vector((c.x + dx, c.y, span.low.z - 0.07)) / metres,
                    -AXIS,
                    distance=8 / metres,
                )
                if hit:
                    depths.append(span.low.z - p.z * metres)
            obs["open_depth"] = (
                round(statistics.median(depths), 3) if len(depths) >= 3 else None
            )
    return obs


def measure(scene: bpy.types.Scene) -> dict[str, Any]:
    """Observe nominal, widened and restored geometry at installation and handover.

    Args:
        scene: Reopened artist scene, with dependency paths already isolated.
    Returns:
        Nominal timeline, both width edits, artist cameras and entered property value.
        The user's saved width and frame are restored before any subsequent photographs.
    """
    control = scene.objects.get("Span Control")
    value = control.get("clear_width_m") if control else None
    valid = type(value) in (float, int) and math.isfinite(value)
    metres = (
        scene.unit_settings.scale_length
        if scene.unit_settings.system != "NONE"
        else 1.0
    )
    original_frame = scene.frame_current
    cameras = {
        n: bool((o := scene.objects.get(n)) and o.type == "CAMERA")
        for n in ("Lift overview", "Seat detail")
    }
    result = {
        "measurement_version": 2,
        "saved_width": value if valid else None,
        "cameras": cameras,
        "timeline": {},
        "wide": {},
        "restored": {},
    }
    has_span = bpy.data.collections.get("Span") is not None
    if not has_span:
        return result
    try:
        result["timeline"] = {
            str(f): observe(scene, metres, f, fabrication=f in (149, 197, 221))
            for f in FRAMES
        }
        sites = result["timeline"]["149"].get("pins", [])
        result["timeline"]["221"] = observe(
            scene, metres, 221, fabrication=True, pick_sites=sites
        )
        if valid:
            for w, key in ((2.0, "wide"), (value, "restored")):
                control["clear_width_m"] = w
                control.update_tag()
                bpy.context.view_layer.update()
                result[key] = {
                    str(f): observe(
                        scene, metres, f, fabrication=True, pick_sites=sites
                    )
                    for f in (149, 221)
                }
    finally:
        if valid:
            control["clear_width_m"] = value
            control.update_tag()
        set_evidence_frame(scene, scene, original_frame)
    return result
