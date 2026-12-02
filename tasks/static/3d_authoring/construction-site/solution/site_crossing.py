"""Fabricate an adjustable pedestrian span and animate its installation on the same crane."""

from __future__ import annotations

import math
from itertools import pairwise

import bpy
from mathutils import Vector
from site_geometry import Object, Point, beam, box, group, prism, rod

PIVOT = (-0.8, 0.0, 1.9)
PICK_X, PICK_Y, PIN_Z = 1.85, 0.58, 0.45
BEATS = (
    (101, 9, 0.78, 0),
    (125, 9, 2.58, 0),
    (149, 31, 2.72, 0),
    (173, 52, 2.58, 0),
    (197, 52, 0.60, 0),
    (221, 52, 0.60, 2.2),
    (241, 52, 0.60, 2.2),
)


def empty(parent: Object, name: str, point: Point) -> Object:
    """Make a local coordinate frame in the parent's editable assembly.

    Args:
        parent: Assembly that owns and moves the new frame.
        name: Label exposed in the Outliner.
        point: Origin in the assembly's metres.
    Returns:
        Linked empty with the supplied local origin.
    """
    obj = bpy.data.objects.new(name, None)
    parent.users_collection[0].objects.link(obj)
    obj.parent, obj.location = parent, point
    obj.empty_display_size = 0.16
    return obj


def size_driver(obj: Object, channel: str, control: Object, expression: str) -> None:
    """Bind a lateral transform to the published clear width with a safe Blender expression.

    Args:
        obj: Member or reference frame to adjust.
        channel: Location or scale on the local Y axis.
        control: Owner of the artist-facing metre input.
        expression: Arithmetic in the single variable w; no Python callback is saved.
    """
    driver = obj.driver_add(channel, 1).driver
    var = driver.variables.new()
    var.name, var.type = "w", "SINGLE_PROP"
    var.targets[0].id, var.targets[0].data_path = control, '["clear_width_m"]'
    driver.expression = expression


def visibility(obj: Object, late: bool) -> None:
    """Switch a physical prop at the editorial cut in both render and viewport.

    Args:
        obj: Renderable component.
        late: True for the footbridge sequence, false for the completed steel lift.
    """
    for frame, hidden in ((1, late), (100, late), (101, not late)):
        for channel in ("hide_render", "hide_viewport"):
            setattr(obj, channel, hidden)
            obj.keyframe_insert(channel, frame=frame)


def make_span() -> Object:
    """Fabricate the moving steelwork, walking grate and fixed lifting stations.

    Returns:
        Metre-based root for the hoisted load and both revisions of its clear width.
    """
    span = group("Span")
    span.name = "Span Control"
    span["clear_width_m"] = 1.6
    span.id_properties_ui("clear_width_m").update(
        min=1.60, max=2.00, description="Clear walking width in metres"
    )
    lattice = empty(span, "Grating and transverse bearers", (0, 0, 0))
    size_driver(lattice, "scale", span, "w / 1.6")
    for x in (-2.8, -1.85, -0.93, 0, 0.93, 1.85, 2.8):
        box(
            lattice,
            "Transverse deck bearer",
            (x, 0, 0.111),
            (0.085, 1.66, 0.115),
            "Steel blue",
            0.012,
        )
    for i in range(99):
        x = -2.94 + 0.06 * i
        box(
            lattice,
            "Walking grate • transverse blade",
            (x, 0, 0.191),
            (0.020, 1.63, 0.058),
            "Steel",
            0.003,
        )
    for i in range(9):
        y = (i - 4) * 0.178
        box(
            lattice,
            "Grate cross-tie",
            (0, y, 0.208),
            (5.93, 0.013, 0.016),
            "Chrome",
            0.002,
        )
    stations = (-2.96, -1.48, 0.0, 1.48, 2.96)
    heights = (0.69, 1.38, 1.38, 1.38, 0.69)
    for side in (-1, 1):
        frame = empty(
            span, "North truss" if side == 1 else "South truss", (0, side * 0.845, 0)
        )
        size_driver(frame, "location", span, f"{side} * (w / 2 + 0.045)")
        box(
            frame,
            "Continuous lower flange",
            (0, 0, 0.074),
            (6.0, 0.105, 0.148),
            "Steel blue",
            0.012,
        )
        box(
            frame,
            "Galvanized toe board",
            (0, side * 0.004, 0.31),
            (5.92, 0.032, 0.17),
            "Gold",
            0.009,
        )
        for i, (x, top) in enumerate(zip(stations, heights)):
            box(
                frame,
                "End or panel post",
                (x, 0, (top + 0.14) / 2),
                (0.083, 0.09, top - 0.14),
                "Steel blue",
                0.01,
            )
            for z in (0.15, top - 0.04):
                plate_x = x - (0.074 if i == 4 else -0.074 if i == 0 else 0)
                prism(
                    frame,
                    "Chamfered node gusset",
                    [
                        (plate_x - 0.115, z - 0.09),
                        (plate_x + 0.115, z - 0.09),
                        (plate_x + 0.09, z + 0.095),
                        (plate_x - 0.05, z + 0.13),
                        (plate_x - 0.115, z + 0.06),
                    ],
                    side * 0.053,
                    0.019,
                    "Steel",
                )
                for dx, dz in ((-0.065, -0.038), (0.055, -0.038), (0.01, 0.064)):
                    rod(
                        frame,
                        "Hexagon gusset bolt",
                        (plate_x + dx, side * 0.057, z + dz),
                        (plate_x + dx, side * 0.083, z + dz),
                        0.025,
                        "Gunmetal",
                        6,
                    )
            if i == 4:
                continue
            nx, ntop = stations[i + 1], heights[i + 1]
            beam(
                frame,
                "Raked or level handrail",
                (x, 0, top),
                (nx, 0, ntop),
                0.09,
                0.09,
                "Gold",
            )
            za, zb = (0.17, ntop - 0.07) if i % 2 == 0 else (top - 0.07, 0.17)
            beam(
                frame,
                "Diagonal brace",
                (x, 0, za),
                (nx, 0, zb),
                0.075,
                0.067,
                "Steel blue",
            )
    for x in (-PICK_X, PICK_X):
        for y in (-PICK_Y, PICK_Y):
            box(
                span,
                "Welded eye foot",
                (x, y, 0.242),
                (0.32, 0.19, 0.042),
                "Steel blue",
                0.009,
            )
            # Two cheeks support the common pin at a fixed inboard pickup station.
            for dy in (-0.059, 0.059):
                prism(
                    span,
                    "Pick eye cheek",
                    [
                        (x - 0.11, 0.26),
                        (x + 0.11, 0.26),
                        (x + 0.071, 0.46),
                        (x, 0.50),
                        (x - 0.071, 0.46),
                    ],
                    y + dy,
                    0.027,
                    "Red",
                )
            rod(
                span,
                "Captive lifting pin",
                (x, y - 0.096, PIN_Z),
                (x, y + 0.096, PIN_Z),
                0.038,
                "Chrome",
                20,
            )
    return span


def hook_and_bridle() -> Object:
    """Build one lifting assembly with four terminals coincident with the inboard pins.

    Returns:
        Tackle root keyed independently of the span after both bearings take its weight.
    """
    tackle = group("Tackle")
    box(tackle, "Striped pulley block", (0, 0, 2.54), (0.42, 0.33, 0.47), "Gold", 0.045)
    for x in (-0.13, 0, 0.13):
        box(
            tackle,
            "Block face stripe",
            (x, -0.171, 2.55),
            (0.048, 0.014, 0.34),
            "Gunmetal",
            0.003,
        )
    for sy in (-1, 1):
        rod(
            tackle,
            "Block sheave cover",
            (0, sy * 0.14, 2.54),
            (0, sy * 0.19, 2.54),
            0.12,
            "Steel",
            24,
        )
    for a, b in zip(
        ((0, 0, 2.32), (0, 0, 2.12), (0.11, 0, 2.01), (0.20, 0, 2.08)),
        ((0, 0, 2.12), (0.11, 0, 2.01), (0.20, 0, 2.08), (0.16, 0, 2.16)),
    ):
        rod(tackle, "Forged hook throat", a, b, 0.047, "Gunmetal")
    for x in (-PICK_X, PICK_X):
        for y in (-PICK_Y, PICK_Y):
            rod(
                tackle,
                "Four-leg wire bridle",
                (0.09, 0, 2.06),
                (x, y, 0.53),
                0.031,
                "Steel",
                14,
            )
            rod(tackle, "Shackle bow", (x, y, 0.53), (x, y, PIN_Z), 0.054, "Gold", 18)
    return tackle


def head_position(angle: float) -> tuple[float, float]:
    """Return the plan location directly beneath the existing crane head.

    Args:
        angle: Turret slew in degrees relative to the frame-one crane.
    Returns:
        Site X and Y in metres, including the truck's 11-degree parked orientation.
    """
    yaw, turn = math.radians(11), math.radians(11 + angle)
    px, py = 12 - 0.8 * math.cos(yaw), 6 - 0.8 * math.sin(yaw)
    return (
        px - 8.13 * math.cos(turn) - 0.27 * math.sin(turn),
        py - 8.13 * math.sin(turn) + 0.27 * math.cos(turn),
    )


def seats_and_cut() -> Object:
    """Build the trestles, bearing abutments and late-day trench in the site's existing terrain.

    Returns:
        Assembly with both permanent and temporary supports. The cast pads carry
        the lower truss chords across their full adjustment range.
    """
    seats = group("Bearings")
    px, py = head_position(9)
    fx, fy = head_position(52)
    for sign in (-1, 1):
        x = px + sign * 2.8
        box(seats, "Timber trestle cap", (x, py, 0.70), (0.32, 2.34, 0.16), "Wood")
        for dy in (-0.91, 0.91):
            beam(
                seats,
                "Trestle splayed leg",
                (x - 0.21, py + dy * 1.10, 0.05),
                (x, py + dy, 0.66),
                0.16,
                0.14,
                "Timber dark",
            )
            beam(
                seats,
                "Trestle splayed leg",
                (x + 0.21, py + dy * 1.10, 0.05),
                (x, py + dy, 0.66),
                0.16,
                0.14,
                "Wood",
            )
        x = fx + sign * 2.8
        box(
            seats,
            "Cast end abutment",
            (x, fy, 0.192),
            (0.78, 2.81, 0.424),
            "Pale concrete",
            0.037,
        )
        box(
            seats,
            "Elastomer bearing",
            (x, fy, 0.451),
            (0.48, 2.44, 0.094),
            "Rubber",
            0.012,
        )
        box(
            seats,
            "Steel landing plate",
            (x, fy, 0.549),
            (0.53, 2.54, 0.102),
            "Steel",
            0.014,
        )
        for dx in (-0.18, 0.18):
            for dy in (-1.18, 1.18):
                rod(
                    seats,
                    "Anchor washer",
                    (x + dx, fy + dy, 0.60),
                    (x + dx, fy + dy, 0.611),
                    0.065,
                    "Steel",
                    18,
                )
                rod(
                    seats,
                    "Exposed anchor nut",
                    (x + dx, fy + dy, 0.611),
                    (x + dx, fy + dy, 0.654),
                    0.043,
                    "Gunmetal",
                    6,
                )
    earth = bpy.data.objects["Excavated formation | trench, spoil and compacted grade"]
    earth.shape_key_add(name="Before service cut")
    cut = earth.shape_key_add(name="Service cut for bridge")
    for pt in cut.data:
        x, y, z = pt.co
        slope_x = min(1, max(0, (2.48 - abs(x - fx)) / 0.53))
        slope_y = min(1, max(0, (3.05 - abs(y - fy)) / 0.50))
        pt.co.z = z - 1.36 * min(slope_x, slope_y)
    for f, value in ((1, 0), (100, 0), (101, 1)):
        cut.value = value
        cut.keyframe_insert("value", frame=f)
    # The old haul shoulder extended across the new cut. Set the loose edge
    # back onto the east bank and take its pebbles with it after the time cut.
    road = bpy.data.objects["Compacted haul road and loose shoulders"]
    road.shape_key_add(name="Original haul shoulder")
    verge = road.shape_key_add(name="Haul shoulder beside the service cut")
    for pt in verge.data:
        factor = min(1.0, max(0.0, 3.95 - abs(pt.co.y - fy)))
        pt.co.x += factor * max(0.0, (fx + 2.65 - pt.co.x) * 0.99)
    for f, value in ((1, 0), (100, 0), (101, 1)):
        verge.value = value
        verge.keyframe_insert("value", frame=f)
    for stone in road.parent.children:
        if stone.name.startswith("Loose aggregate shoulder"):
            delta = min(1.0, max(0.0, 3.95 - abs(stone.location.y - fy))) * max(
                0, fx + 2.63 - stone.location.x
            )
            if delta > 0:
                stone.keyframe_insert("location", frame=100)
                stone.location.x += delta
                stone.keyframe_insert("location", frame=101)
    box(
        seats,
        "Pale concrete blinding in trench",
        (fx, fy, -1.275),
        (3.87, 4.48, 0.15),
        "Pale concrete",
        0.03,
    )
    for side in (-1, 1):
        for j in range(9):
            y = fy - 2.13 + j * 0.53
            box(
                seats,
                "Excavation edge sheeting",
                (fx + side * 2.18, y, -0.42),
                (0.1, 0.5, 1.54),
                "Timber dark",
            )
        for z in (-0.71, -0.07):
            box(
                seats,
                "Waler beside excavation",
                (fx + side * 2.09, fy, z),
                (0.15, 4.66, 0.13),
                "Wood",
            )
    return seats


def film_camera(name: str, eye: Point, target: Point, width: float) -> None:
    """Place a reusable orthographic camera composed for one commissioned shot.

    Args:
        name: Camera object name in the illustrator's brief.
        eye: Camera position in site metres.
        target: Point at the centre of the shot.
        width: Film width in metres for landscape output.
    """
    lens = bpy.data.cameras.new(name)
    lens.type, lens.ortho_scale = "ORTHO", width
    obj = bpy.data.objects.new(name, lens)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = eye
    obj.rotation_euler = (
        (Vector(target) - Vector(eye)).to_track_quat("-Z", "Y").to_euler()
    )


def install_crossing(
    truck: Object, upper: set[Object], old_tackle: set[Object]
) -> None:
    """Animate the same crane, retiring the steel lift before the footbridge sequence.

    Args:
        truck: Parked native chassis. Its position stays fixed throughout the build.
        upper: Old upperworks to reparent at their real slew axis.
        old_tackle: Parts that leave after the editorial time cut.
    """
    span, tackle, seats = make_span(), hook_and_bridle(), seats_and_cut()
    turn = empty(truck, "Working slew axis", PIVOT)
    for obj in upper:
        obj.parent = turn
        obj.location -= Vector(PIVOT)
    turn.rotation_euler.z = 0
    for f in (1, 100):
        turn.keyframe_insert("rotation_euler", index=2, frame=f)
    runs = []
    for local_y in (0.10, 0.44):
        line = rod(
            turn,
            "Working hoist fall",
            (-8.13, local_y, 9.50),
            (-8.13, local_y, 8.50),
            0.031,
            "Gunmetal",
        )
        runs.append(line)
    # Key every frame on the slew arc. The load does not cut the chord below the
    # hook between the editorial beats; both follow the actual boom head.
    for (f0, a0, h0, r0), (f1, a1, h1, r1) in pairwise(BEATS):
        for f in range(f0, f1 + 1):
            t = (f - f0) / (f1 - f0)
            t = t * t * (3 - 2 * t)
            angle, h, release = (
                a0 + (a1 - a0) * t,
                h0 + (h1 - h0) * t,
                r0 + (r1 - r0) * t,
            )
            turn.rotation_euler.z = math.radians(angle)
            turn.keyframe_insert("rotation_euler", index=2, frame=f)
            x, y = head_position(angle)
            span.location = (x, y, h)
            tackle.location = (x, y, h + release)
            for obj in (span, tackle):
                obj.keyframe_insert("location", frame=f)
            for line in runs:
                line.scale.z = 11.435 - (h + release + 2.76)
                line.keyframe_insert("scale", index=2, frame=f)
    for obj in old_tackle:
        visibility(obj, False)
    for obj in [
        *span.children_recursive,
        *tackle.children_recursive,
        *seats.children_recursive,
        *runs,
    ]:
        if obj.type != "EMPTY":
            visibility(obj, True)
    film_camera("Lift overview", (13, -23, 17), (7.5, 2.0, 5.1), 22.5)
    fx, fy = head_position(52)
    film_camera("Seat detail", (fx + 4.8, fy - 5.2, 4.4), (fx + 1.2, fy, 0.26), 5.6)
    for f, label in (
        (101, "Take the weight"),
        (125, "Clear of trestles"),
        (149, "Slew"),
        (173, "Over the seats"),
        (197, "Land"),
        (221, "Tackle clear"),
        (241, "Handover"),
    ):
        bpy.context.scene.timeline_markers.new(label, frame=f)
