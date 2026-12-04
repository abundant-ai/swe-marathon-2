"""Editable metre-scale modeling primitives used to build the reference diorama."""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import cache

import bmesh
import bpy
from mathutils import Vector

Point = tuple[float, float, float]
Profile = Sequence[tuple[float, float]]
Object = bpy.types.Object
Mesh = bpy.types.Mesh
Material = bpy.types.Material
MATERIALS: dict[str, Material] = {}


def srgb(hex_color: str) -> tuple[float, float, float, float]:
    """Decode a six-digit display color to Blender's linear RGBA space."""
    values = [int(hex_color[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(
        (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) for v in values
    ) + (1.0,)


def paint(
    name: str,
    color: str,
    roughness: float = 0.5,
    metal: float = 0,
    accent: str = "",
    grain: float = 6.0,
    relief: float = 0.02,
) -> Material:
    """Create a self-contained Principled surface, with optional object-space mineral grain.

    Args:
        name: Public material name in the delivered file.
        color: Base pigment as sRGB hexadecimal digits.
        roughness: Surface roughness from zero to one.
        metal: Surface metallic fraction.
        accent: Second pigment for subtly variegated materials.
        grain: Noise frequency in local coordinates.
        relief: Apparent surface relief in metres.
    """
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = srgb(color)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bs = nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = srgb(color)
    bs.inputs["Roughness"].default_value = roughness
    bs.inputs["Metallic"].default_value = metal
    if accent:
        coord = nodes.new("ShaderNodeTexCoord")
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = grain
        noise.inputs["Detail"].default_value = 3.0
        noise.inputs["Roughness"].default_value = 0.7
        links.new(coord.outputs["Object"], noise.inputs["Vector"])
        ramp = nodes.new("ShaderNodeValToRGB")
        for stop, value, rgb in zip(
            ramp.color_ramp.elements, (0.20, 0.80), (color, accent)
        ):
            stop.position = value
            stop.color = srgb(rgb)
        links.new(noise.outputs["Fac"], ramp.inputs[0])
        links.new(ramp.outputs[0], bs.inputs["Base Color"])
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.27
        bump.inputs["Distance"].default_value = relief
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bs.inputs["Normal"])
    MATERIALS[name] = mat
    return mat


def palette() -> None:
    """Install the site and vehicle finishes referenced by the construction assemblies."""
    for row in [
        ("Gunmetal", "33444c", 0.37, 0.58),
        ("Steel", "94a7ac", 0.31, 0.77),
        ("Chrome", "c7d6db", 0.19, 0.87),
        ("Rubber", "242a2c", 0.82, 0),
        ("Tread", "394044", 0.79, 0.09),
        ("Dark", "202e33", 0.54, 0.2),
        ("Glass", "467a88", 0.16, 0.47),
        ("Glass deep", "284a57", 0.18, 0.49),
        ("Ivory", "ece7d7", 0.43, 0.15),
        ("Yellow", "efab24", 0.34, 0.23),
        ("Gold", "e5b943", 0.36, 0.28),
        ("Orange", "e56a24", 0.43, 0.20),
        ("Teal", "217e88", 0.34, 0.26),
        ("Red", "ac402f", 0.41, 0.24),
        ("Signal", "f38039", 0.53, 0.06),
        ("Lime", "d1db61", 0.61, 0),
        ("Light", "fff0c4", 0.27, 0.16),
        ("Tail", "c63931", 0.27, 0.20),
        ("Amber", "ffab26", 0.31, 0.17),
        ("Navy", "304858", 0.74, 0),
        ("Denim", "506575", 0.8, 0),
        ("Skin", "a96d53", 0.64, 0),
        ("Skin light", "d5a181", 0.66, 0),
        ("Skin dark", "815542", 0.68, 0),
        ("Cream", "e5d9b7", 0.64, 0.05),
        ("Earth", "7b543c", 0.95, 0, "9d7351", 2.3, 0.11),
        ("Subsoil", "ae7650", 0.98, 0, "85583d", 4.4, 0.10),
        ("Cut clay", "a77a59", 0.90, 0, "725445", 2.8, 0.055),
        ("Soil base", "835a41", 0.96, 0, "a07851", 3.3, 0.085),
        ("Gravel", "81837b", 0.93, 0, "a3a198", 11, 0.07),
        ("Shoulder gravel", "6e614f", 0.94, 0, "ad9579", 8, 0.058),
        ("Compacted gravel", "776d5c", 0.92, 0, "969082", 15, 0.036),
        ("Concrete", "9b9c93", 0.88, 0, "bcbcb0", 4.5, 0.04),
        ("Pale concrete", "b5b3a5", 0.85, 0, "c9c6b7", 4, 0.035),
        ("Steel blue", "486675", 0.51, 0.44),
        ("Rust", "8b523b", 0.78, 0.30, "a36243", 8, 0.025),
        ("Wood", "ad865b", 0.87, 0, "c49c6b", 4.3, 0.035),
        ("Timber dark", "87694b", 0.85, 0, "a6825a", 4, 0.028),
        ("Dust", "b59870", 0.95, 0, "a78b66", 4.0, 0.05),
        ("Grass", "757c54", 0.92, 0, "89885e", 5, 0.04),
    ]:
        paint(*row)
    for name, dark, light, frequency in (
        ("Soil base", "815e42", "cbb895", 0.37),
        ("Earth", "8a6148", "d0ae8b", 0.88),
        ("Gravel", "8e877b", "ccc6b6", 0.70),
    ):
        # Moisture and aggregate vary over metres; the finer height texture
        # already in these materials still catches the low-angle light.
        tree = MATERIALS[name].node_tree
        field = tree.nodes.new("ShaderNodeTexNoise")
        field.inputs["Scale"].default_value = frequency
        field.inputs["Detail"].default_value = 3
        tree.links.new(
            tree.nodes["Texture Coordinate"].outputs["Object"], field.inputs["Vector"]
        )
        tones = tree.nodes.new("ShaderNodeValToRGB")
        tones.color_ramp.elements[0].color = srgb(dark)
        tones.color_ramp.elements[1].color = srgb(light)
        tree.links.new(field.outputs["Fac"], tones.inputs[0])
        tint = tree.nodes.new("ShaderNodeMixRGB")
        tint.blend_type = "MULTIPLY"
        tint.inputs[0].default_value = 0.63
        tree.links.new(tree.nodes["Color Ramp"].outputs[0], tint.inputs[1])
        tree.links.new(tones.outputs[0], tint.inputs[2])
        tree.links.new(
            tint.outputs[0], tree.nodes["Principled BSDF"].inputs["Base Color"]
        )
    # A thin laminated pane transmits the cabin behind it and catches more sky
    # near its edges. The open cabs are visible through the panes at either pose.
    glazing = paint("Cab safety glass", "8abec9", 0.13, 0.36)
    tree = glazing.node_tree
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = (0.70, 0.87, 0.90, 1)
    fresnel = tree.nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = 1.5
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(fresnel.outputs[0], mix.inputs[0])
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(tree.nodes["Principled BSDF"].outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])


def group(name: str, origin: Point = (0, 0, 0), yaw: float = 0) -> Object:
    """Create an editable assembly at a world origin and yaw angle in degrees."""
    coll = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(coll)
    obj = bpy.data.objects.new(name, None)
    coll.objects.link(obj)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = 0.18
    obj.location = origin
    obj.rotation_euler.z = math.radians(yaw)
    return obj


def mesh(
    name: str, verts: Sequence[Point], faces: Sequence[Sequence[int]], mat: str
) -> Mesh:
    """Build mesh data from local vertices and outward-wound face index lists."""
    data = bpy.data.meshes.new(name)
    data.from_pydata(verts, [], faces)
    data.materials.append(MATERIALS[mat])
    data.update()
    return data


def place(parent: Object, name: str, data: Mesh, xyz: Point = (0, 0, 0)) -> Object:
    """Link mesh data into the named assembly and apply its local position in metres."""
    obj = bpy.data.objects.new(name, data)
    parent.users_collection[0].objects.link(obj)
    obj.parent = parent
    obj.location = xyz
    return obj


@cache
def box_mesh(size: Point, mat: str, bevel: float) -> Mesh:
    """Return reusable centred box geometry whose edge radius is measured in metres."""
    x, y, z = (n / 2 for n in size)
    pts = [
        (-x, -y, -z),
        (x, -y, -z),
        (x, y, -z),
        (-x, y, -z),
        (-x, -y, z),
        (x, -y, z),
        (x, y, z),
        (-x, y, z),
    ]
    data = mesh(
        "Form • " + mat,
        pts,
        [
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ],
        mat,
    )
    if bevel:
        bm = bmesh.new()
        bm.from_mesh(data)
        bmesh.ops.bevel(
            bm,
            geom=list(bm.edges),
            offset=min(bevel, min(size) * 0.25),
            segments=2,
            affect="EDGES",
            profile=0.5,
        )
        bm.to_mesh(data)
        bm.free()
    return data


def box(
    parent: Object, label: str, p: Point, size: Point, mat: str, bevel: float = 0.015
) -> Object:
    """Place a bevelled solid with local centre p and full XYZ dimensions size."""
    return place(
        parent, label, box_mesh(tuple(round(n, 5) for n in size), mat, bevel), p
    )


def rod(
    parent: Object,
    label: str,
    start: Point,
    end: Point,
    radius: float,
    mat: str,
    sides: int = 16,
    end_radius: float | None = None,
) -> Object:
    """Connect endpoints with a solid cylinder or taper, returning its editable object."""
    a, b = Vector(start), Vector(end)
    delta = b - a
    end_radius = radius if end_radius is None else end_radius
    data = revolved(((0.0, radius), (round(delta.length, 5), end_radius)), mat, sides)
    obj = place(parent, label, data, a)
    obj.rotation_euler = delta.to_track_quat("Z", "Y").to_euler()
    return obj


@cache
def revolved(profile: tuple[tuple[float, float], ...], mat: str, segments: int) -> Mesh:
    """Lathe an axial sequence of (distance, radius) stations around +Z, with closed ends."""
    verts = [
        (
            r * math.cos(j * 2 * math.pi / segments),
            r * math.sin(j * 2 * math.pi / segments),
            z,
        )
        for z, r in profile
        for j in range(segments)
    ]
    faces = [tuple(reversed(range(segments)))]
    for i in range(len(profile) - 1):
        for j in range(segments):
            k = (j + 1) % segments
            faces.append(
                (
                    i * segments + j,
                    i * segments + k,
                    (i + 1) * segments + k,
                    (i + 1) * segments + j,
                )
            )
    faces.append(tuple((len(profile) - 1) * segments + j for j in range(segments)))
    data = mesh("Turned • " + mat, verts, faces, mat)
    for polygon in list(data.polygons)[1:-1]:
        polygon.use_smooth = True
    return data


def lathe(
    parent: Object,
    label: str,
    start: Point,
    axis: Point,
    profile: Profile,
    mat: str,
    segments: int = 40,
) -> Object:
    """Orient a closed lathed profile along axis, with station zero at start."""
    obj = place(parent, label, revolved(tuple(profile), mat, segments), start)
    obj.rotation_euler = Vector(axis).to_track_quat("Z", "Y").to_euler()
    return obj


def beam(
    parent: Object,
    label: str,
    a: Point,
    b: Point,
    width: float,
    depth: float,
    mat: str,
    bevel: float = 0.012,
) -> Object:
    """Join local endpoints with a rectangular member; width and depth are its cross-section."""
    va, vb = Vector(a), Vector(b)
    delta = vb - va
    obj = box(parent, label, (va + vb) * 0.5, (width, depth, delta.length), mat, bevel)
    obj.rotation_euler = delta.to_track_quat("Z", "Y").to_euler()
    return obj


def solid(
    parent: Object,
    label: str,
    verts: Sequence[Point],
    faces: Sequence[Sequence[int]],
    mat: str,
) -> Object:
    """Place unique, editable geometry supplied in the assembly's coordinates."""
    return place(parent, label, mesh(label, verts, faces, mat))


def prism(
    parent: Object, label: str, polygon: Profile, y: float, width: float, mat: str
) -> Object:
    """Extrude a counter-clockwise X/Z silhouette across Y about its centre y."""
    n = len(polygon)
    pts = [(x, yy, z) for yy in (y - width / 2, y + width / 2) for x, z in polygon]
    faces = [tuple(range(n)), tuple(reversed(range(n, 2 * n)))]
    faces.extend(((j + 1) % n, j, n + j, n + (j + 1) % n) for j in range(n))
    return solid(parent, label, pts, faces, mat)


def cable(
    parent: Object, label: str, points: Sequence[Point], radius: float, mat: str
) -> None:
    """Lay an editable polyline hose, cable or rail along the given local points."""
    curve = bpy.data.curves.new(label, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = radius
    curve.bevel_resolution = 2
    spline = curve.splines.new("POLY")
    spline.points.add(len(points) - 1)
    for element, pnt in zip(spline.points, points):
        element.co = (*pnt, 1.0)
    curve.materials.append(MATERIALS[mat])
    obj = bpy.data.objects.new(label, curve)
    parent.users_collection[0].objects.link(obj)
    obj.parent = parent


def rounded(parent: Object, label: str, point: Point, radii: Point, mat: str) -> Object:
    """Place a rounded cap, fabric mass or helmet as an ellipsoid with XYZ half-extents."""
    stations = tuple(
        (
            math.sin(-math.pi / 2 + math.pi * i / 12),
            max(0.0001, math.cos(-math.pi / 2 + math.pi * i / 12)),
        )
        for i in range(13)
    )
    obj = place(parent, label, revolved(stations, mat, 24), point)
    obj.scale = radii
    return obj


def midpoint(a: Point, b: Point, fraction: float) -> Point:
    """Interpolate between two assembly coordinates for cylinder extension and rigging."""
    return tuple(Vector(a).lerp(Vector(b), fraction))


def pose_control(
    parent: Object,
    label: str,
    members: set[Object],
    pivot: Point,
    turn: Point = (0, 0, 0),
    lift: float = 0.0,
) -> Object:
    """Attach components to an editable hinge or hoist and key its two working poses.

    Args:
        parent: Local metre-based equipment coordinate system.
        label: Control name visible in the Blender outliner.
        members: Existing direct children to move with the control.
        pivot: Hinge or hoist origin in the parent's coordinates.
        turn: Frame-81 Euler angles in degrees around the hinge's own axes.
        lift: Frame-81 vertical translation in metres.

    Returns:
        The keyed control, left at its frame-one transform for further assembly.
    """
    control = bpy.data.objects.new(label, None)
    parent.users_collection[0].objects.link(control)
    control.parent = parent
    control.location = pivot
    control.empty_display_type = "ARROWS"
    control.empty_display_size = 0.32
    for obj in members:
        obj.parent = control
        obj.location -= Vector(pivot)
    channel = "location" if lift else "rotation_euler"
    control.keyframe_insert(channel, frame=1)
    if lift:
        control.location.z += lift
    else:
        control.rotation_euler = [math.radians(a) for a in turn]
    control.keyframe_insert(channel, frame=81)
    control.location = pivot
    control.rotation_euler = (0, 0, 0)
    return control
