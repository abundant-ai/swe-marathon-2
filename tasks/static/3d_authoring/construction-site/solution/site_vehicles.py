"""Four distinct, editable heavy-equipment assemblies for the construction scene."""

from __future__ import annotations

import math
from itertools import pairwise

from mathutils import Matrix, Vector
from site_geometry import (
    Object,
    Point,
    beam,
    box,
    cable,
    group,
    lathe,
    midpoint,
    pose_control,
    prism,
    rod,
    solid,
)


def rubber_wheel(
    p: Object, x: float, y: float, z: float, radius: float, rim: str = "Steel"
) -> None:
    """Build a truck wheel aligned with the Y axle, including tread, hub and wheel nuts."""
    sign = 1 if y > 0 else -1
    w = 0.54
    prof = (
        (-w / 2, radius * 0.78),
        (-w * 0.43, radius * 0.95),
        (-w * 0.28, radius),
        (w * 0.28, radius),
        (w * 0.43, radius * 0.95),
        (w / 2, radius * 0.78),
    )
    lathe(p, "Pneumatic | sidewall", (x, y, z), (0, 1, 0), prof, "Rubber")
    for j in range(26):
        t = 2 * math.pi * j / 26
        o = box(
            p,
            "Raised tread block",
            (x + math.sin(t) * radius, y, z + math.cos(t) * radius),
            (0.12, w * 0.69, 0.038),
            "Tread",
            0.008,
        )
        o.rotation_euler.y = t
    face = y + sign * (w / 2 + 0.012)
    rod(
        p,
        "Dished steel rim",
        (x, face, z),
        (x, face + sign * 0.035, z),
        radius * 0.61,
        rim,
        36,
    )
    rod(
        p,
        "Axle hub",
        (x, face, z),
        (x, face + sign * 0.13, z),
        radius * 0.30,
        "Gunmetal",
        28,
    )
    for j in range(8):
        t = 2 * math.pi * j / 8
        xx, zz = x + math.sin(t) * radius * 0.40, z + math.cos(t) * radius * 0.40
        rod(
            p,
            "Lug nut",
            (xx, face + sign * 0.026, zz),
            (xx, face + sign * 0.069, zz),
            0.04,
            "Chrome",
            6,
        )


def driving_seat(p: Object, center: Point, steering: bool) -> None:
    """Fit an upholstered seat and the controls visible through the cab glazing.

    Args:
        p: Vehicle assembly, whose forward axis is local +X.
        center: Centre of the seat cushion in metres.
        steering: Fit a steering wheel for road vehicles or twin sticks for the digger.
    """
    x, y, z = center
    box(p, "Seat suspension", (x, y, z - 0.19), (0.44, 0.42, 0.34), "Gunmetal", 0.055)
    box(p, "Upholstered cushion", center, (0.52, 0.53, 0.16), "Navy", 0.07)
    back = box(
        p, "Seat back", (x - 0.22, y, z + 0.28), (0.15, 0.50, 0.59), "Navy", 0.07
    )
    back.rotation_euler.y = -0.13
    box(p, "Head restraint", (x - 0.27, y, z + 0.66), (0.14, 0.32, 0.18), "Dark", 0.05)
    if steering:
        hub = (x + 0.42, y, z + 0.31)
        rod(p, "Steering column", (x + 0.65, y, z + 0.12), hub, 0.042, "Dark")
        rim = [
            (
                hub[0] - 0.10 * math.cos(a),
                y + 0.195 * math.sin(a),
                hub[2] + 0.166 * math.cos(a),
            )
            for a in (i * math.tau / 24 for i in range(25))
        ]
        cable(p, "Steering wheel rim", rim, 0.024, "Dark")
        for i in (0, 8, 16):
            rod(p, "Wheel spoke", hub, rim[i], 0.018, "Gunmetal")
    else:
        for side in (-1, 1):
            at = (x + 0.14, y + side * 0.32, z + 0.26)
            rod(p, "Pilot control", (x + 0.08, at[1], z - 0.03), at, 0.032, "Dark")
            box(p, "Joystick grip", at, (0.07, 0.07, 0.13), "Gunmetal", 0.025)


def truck_base(
    p: Object,
    axles: tuple[float, ...],
    radius: float,
    length: float,
    cab_x: float,
    color: str,
) -> None:
    """Assemble the truck chassis, fixed front cab, engine grille and independent road wheels.

    The nose points toward local +X. Axles are X positions in metres; cab_x is the
    centre of its footprint. The tail platform remains free for the task equipment.
    """
    for x in axles:
        rod(
            p,
            "Axle and differential",
            (x, -1.18, radius),
            (x, 1.18, radius),
            0.14,
            "Gunmetal",
        )
        for y in (-1.13, 1.13):
            rubber_wheel(p, x, y, radius, radius)
    for y in (-0.65, 0.65):
        box(p, "Ladder-frame rail", (0, y, 1.07), (length, 0.18, 0.35), "Gunmetal")
    for x in (-length * 0.39, 0, length * 0.32):
        box(p, "Frame crossmember", (x, 0, 1.07), (0.22, 1.6, 0.22), "Dark")
    box(
        p,
        "Hydraulic reservoir",
        (cab_x - 2.02, -0.82, 1.02),
        (0.84, 0.62, 0.69),
        "Steel",
        0.10,
    )
    for x in (cab_x - 2.24, cab_x - 1.78):
        box(p, "Reservoir strap", (x, -1.145, 1.02), (0.08, 0.04, 0.60), "Dark")
    x = cab_x
    cabshape = [
        (x - 1.08, 1.42),
        (x + 1.17, 1.42),
        (x + 1.16, 2.32),
        (x - 1.08, 2.32),
    ]
    prism(p, "Pressed front cab", cabshape, 0, 2.32, color)
    box(p, "Cab roof", (x - 0.10, 0, 3.46), (1.94, 2.42, 0.13), color, 0.065)
    box(p, "Cab rear bulkhead", (x - 1.00, 0, 2.86), (0.13, 2.24, 1.11), color, 0.045)
    box(
        p,
        "Instrument binnacle",
        (x + 0.68, -0.42, 2.42),
        (0.40, 0.79, 0.22),
        "Gunmetal",
        0.07,
    )
    driving_seat(p, (x - 0.26, -0.47, 2.43), True)
    box(
        p,
        "Passenger seat back",
        (x - 0.47, 0.55, 2.72),
        (0.17, 0.55, 0.71),
        "Navy",
        0.07,
    )
    solid(
        p,
        "Front windscreen",
        [
            (x + 1.155, -1.014, 2.44),
            (x + 1.155, 1.014, 2.44),
            (x + 0.873, 1.014, 3.29),
            (x + 0.873, -1.014, 3.29),
        ],
        [(0, 1, 2, 3)],
        "Cab safety glass",
    )
    for sy in (-1, 1):
        yy = sy * 1.164
        beam(
            p,
            "Windscreen pillar",
            (x + 1.16, yy, 2.32),
            (x + 0.80, yy, 3.45),
            0.105,
            0.11,
            color,
        )
        prism(
            p,
            "Door glass",
            [(x - 1.00, 2.32), (x + 1.15, 2.32), (x + 0.80, 3.40), (x - 1.00, 3.40)],
            yy,
            0.024,
            "Cab safety glass",
        )
        beam(
            p,
            "Window divider",
            (x + 0.12, yy + sy * 0.015, 2.34),
            (x + 0.01, yy + sy * 0.015, 3.29),
            0.046,
            0.045,
            color,
        )
        box(p, "Door grip", (x - 0.71, sy * 1.19, 2.14), (0.25, 0.06, 0.065), "Dark")
        box(p, "Cab sill", (x - 0.09, sy * 1.16, 1.54), (1.70, 0.11, 0.095), "Gunmetal")
        cable(
            p,
            "Mirror arm",
            [
                (x + 0.75, sy * 1.15, 3.12),
                (x + 0.86, sy * 1.47, 3.16),
                (x + 0.93, sy * 1.49, 2.91),
            ],
            0.035,
            "Gunmetal",
        )
        box(
            p,
            "Side mirror",
            (x + 0.91, sy * 1.49, 2.78),
            (0.13, 0.15, 0.38),
            "Dark",
            0.045,
        )
        for xx in (x - 0.60, x - 0.34):
            box(p, "Door tread", (xx, sy * 1.14, 1.31), (0.19, 0.42, 0.10), "Steel")
    for yy in (-0.58, 0.58):
        cable(
            p,
            "Windscreen wiper",
            [
                (x + 1.15, yy - 0.20, 2.44),
                (x + 1.067, yy + 0.16, 2.64),
                (x + 1.041, yy + 0.39, 2.69),
            ],
            0.022,
            "Dark",
        )
    box(p, "Radiator opening", (x + 1.166, 0, 1.93), (0.07, 1.16, 0.58), "Dark")
    for z in (1.72, 1.85, 1.98, 2.11):
        box(p, "Grille louvre", (x + 1.212, 0, z), (0.036, 1.13, 0.035), "Steel")
    box(p, "Front bumper", (x + 1.18, 0, 1.40), (0.29, 2.51, 0.24), "Gunmetal", 0.08)
    for yy in (-0.89, 0.89):
        box(
            p, "Headlight bezel", (x + 1.18, yy, 1.91), (0.11, 0.43, 0.22), "Dark", 0.04
        )
        box(p, "Headlamp lens", (x + 1.248, yy, 1.94), (0.035, 0.35, 0.105), "Light")
        box(p, "Signal lens", (x + 1.25, yy, 1.81), (0.03, 0.30, 0.06), "Amber")
    for yy in (-0.72, 0.72):
        rod(
            p,
            "Roof marker",
            (x - 0.82, yy, 3.52),
            (x - 0.82, yy, 3.62),
            0.07,
            "Amber",
            16,
        )
    # Separate, shallow guards preserve the tyre silhouettes.
    for xx in axles:
        for yy in (-1.15, 1.15):
            box(
                p,
                "Wheel arch top",
                (xx, yy, 2 * radius + 0.06),
                (radius * 1.52, 0.65, 0.10),
                "Gunmetal",
                0.045,
            )


def swing(point: Point, pivot: Point, degrees: float) -> Point:
    """Move a mounting pin in local coordinates about a lateral Y-axis hinge."""
    return tuple(
        Vector(pivot)
        + Matrix.Rotation(math.radians(degrees), 3, "Y")
        @ (Vector(point) - Vector(pivot))
    )


def piston(
    p: Object,
    a: Point,
    b: Point,
    radius: float,
    future_end: Point | None = None,
    name: str = "",
) -> None:
    """Make a hydraulic actuator; optionally animate its ram between two actual pivot locations.

    Args:
        p: Equipment coordinate system to receive the assembly.
        a: Fixed barrel mounting point.
        b: Rod mounting point in frame one's pose.
        radius: Barrel radius in metres.
        future_end: Rod mounting point after the mechanism moves to frame 81.
        name: Optional assembly name to distinguish its serviceable parts in the outliner.
    """
    points = [
        (a, midpoint(a, b, 0.57), radius, "Gunmetal", "Hydraulic barrel"),
        (midpoint(a, b, 0.57), b, radius * 0.53, "Chrome", "Hydraulic ram"),
        (
            midpoint(a, b, 0.52),
            midpoint(a, b, 0.61),
            radius * 1.13,
            "Steel",
            "Ram gland",
        ),
    ]
    for start, end, r, material, label in points:
        part = rod(p, f"{name} {label}" if name else label, start, end, r, material, 24)
        if future_end is None:
            continue
        old_delta = Vector(end) - Vector(start)
        new_dir = (Vector(future_end) - Vector(a)).normalized()
        start2 = Vector(a) + new_dir * (Vector(start) - Vector(a)).length
        end2 = (
            Vector(future_end)
            if label == "Hydraulic ram"
            else Vector(a) + new_dir * (Vector(end) - Vector(a)).length
        )
        for prop in ("location", "rotation_euler", "scale"):
            part.keyframe_insert(prop, frame=1)
        part.location = start2
        part.rotation_euler = (end2 - start2).to_track_quat("Z", "Y").to_euler()
        part.scale.z = (end2 - start2).length / old_delta.length
        for prop in ("location", "rotation_euler", "scale"):
            part.keyframe_insert(prop, frame=81)
        part.location = start
        part.rotation_euler = old_delta.to_track_quat("Z", "Y").to_euler()
        part.scale.z = 1


def tilt_bed(p: Object) -> None:
    """Model a flared, open dump body, its ribbing, hinge and underbody lifting cylinder."""
    stationary = set(p.children)
    # Body length descends towards the rear hinge (-X).
    profile = [
        (-3.70, 1.63),
        (-3.28, 1.39),
        (1.82, 2.11),
        (2.04, 2.49),
        (1.97, 3.61),
        (-3.80, 2.88),
    ]
    for side in (-1, 1):
        yy = side * 1.24
        prism(p, "Ribbed steel tipper side", profile, yy, 0.13, "Orange")
        beam(
            p,
            "Top rolled rail",
            (-3.80, yy, 2.88),
            (1.97, yy, 3.61),
            0.13,
            0.15,
            "Gold",
        )
        beam(
            p,
            "Bed bottom rail",
            (-3.30, yy, 1.57),
            (1.88, yy, 2.23),
            0.15,
            0.16,
            "Gunmetal",
        )
        for xx in (-3.28, -2.33, -1.32, -0.30, 0.70, 1.58):
            h = (xx + 3.3) * 0.126
            beam(
                p,
                "Pressed side rib",
                (xx, yy + side * 0.085, 1.72 + h),
                (xx - 0.23, yy + side * 0.085, 2.79 + h),
                0.12,
                0.10,
                "Orange",
            )
    for x0, x1, z0, z1, mat in [
        (-3.53, 1.85, 1.56, 2.23, "Steel"),
        (-3.72, -3.80, 1.67, 2.88, "Orange"),
        (1.82, 1.97, 2.13, 3.61, "Orange"),
    ]:
        solid(
            p,
            "Tipper inner lining",
            [(x0, -1.24, z0), (x0, 1.24, z0), (x1, 1.24, z1), (x1, -1.24, z1)],
            [(0, 1, 2, 3)],
            mat,
        )
    for yy in (-1.29, 1.29):
        rod(
            p,
            "Tailgate pivot",
            (-3.61, yy - 0.09, 2.70),
            (-3.61, yy + 0.09, 2.70),
            0.12,
            "Steel",
        )
    for zz in (1.97, 2.22, 2.48):
        box(
            p,
            "Tailgate stiffener",
            (-3.79, 0, zz),
            (0.105, 2.34, 0.08),
            "Orange",
            0.018,
        )
    for sy in (-1, 1):
        beam(
            p,
            "Rear gate latch arm",
            (-3.67, sy * 1.32, 1.70),
            (-3.39, sy * 1.32, 2.03),
            0.075,
            0.075,
            "Gunmetal",
        )
    bed_pivot = (-3.52, 0, 1.51)
    pose_control(
        p, "Tipper • body hinge", set(p.children) - stationary, bed_pivot, (0, -26, 0)
    )
    rod(
        p,
        "Fixed bed pivot pin",
        (-3.52, -1.30, 1.51),
        (-3.52, 1.30, 1.51),
        0.10,
        "Steel",
    )
    end = (0.96, 0, 2.11)
    piston(p, (-0.08, 0, 1.18), end, 0.16, swing(end, bed_pivot, -26))
    for yy in (-0.94, 0.94):
        box(p, "Rear lights", (-3.91, yy, 1.26), (0.09, 0.31, 0.13), "Tail")


def dump_truck() -> None:
    """Place the partially raised teal-and-orange road tipper on the southern haul road."""
    p = group("02 • DUMPER / outbound haul", (10, -8, 0.035), -16)
    truck_base(p, (-2.81, -1.31, 2.63), 0.65, 7.66, 2.77, "Teal")
    tilt_bed(p)
    # The haul road is clear for the lifting shot later that day.
    for f, parked in (
        (1, (10, -8, 0.035)),
        (100, (10, -8, 0.035)),
        (101, (17.3, 12.7, 0.035)),
    ):
        p.location = parked
        p.keyframe_insert("location", frame=f)
    for obj in p.children_recursive:
        animation = obj.animation_data
        if animation and animation.action:
            for curve in animation.action.fcurves:
                if curve.data_path in ("rotation_euler", "location", "scale"):
                    curve.keyframe_points.insert(101, curve.evaluate(1))


def excavator() -> None:
    """Construct the excavator tracks, glazed house, tapered boom, dipper and toothed bucket."""
    p = group("01 • DIGGER / trench operation", (-12, -7, 0.035), 9)
    for sy in (-1, 1):
        y = sy * 1.03
        prism(
            p,
            "Track chain frame",
            [
                (-2.29, 0.37),
                (-1.91, 0.11),
                (1.95, 0.11),
                (2.28, 0.42),
                (2.27, 0.82),
                (1.91, 1.05),
                (-1.95, 1.05),
                (-2.29, 0.79),
            ],
            y,
            0.65,
            "Gunmetal",
        )
        for xx in (-1.8, -1.20, -0.59, 0.02, 0.63, 1.23, 1.84):
            yy = y + sy * 0.30
            rod(
                p,
                "Track roller",
                (xx, yy, 0.56),
                (xx, yy + sy * 0.09, 0.56),
                0.41 if abs(xx) > 1.7 else 0.29,
                "Tread",
                24,
            )
            rod(
                p,
                "Wheel boss",
                (xx, yy, 0.56),
                (xx, yy + sy * 0.13, 0.56),
                0.15,
                "Steel",
                20,
            )
        for xx in [i * 0.27 for i in range(-7, 8)]:
            for zz in (0.10, 1.06):
                box(p, "Track shoe", (xx, y, zz), (0.22, 0.79, 0.105), "Tread", 0.016)
        for side in (-1, 1):
            for i in range(-4, 5):
                t = i * math.pi / 8
                xx = side * (1.88 + 0.41 * math.cos(t))
                zz = 0.58 + 0.47 * math.sin(t)
                sh = box(
                    p, "Turning track shoe", (xx, y, zz), (0.22, 0.78, 0.095), "Tread"
                )
                sh.rotation_euler.y = side * (math.pi / 2 - t)
    rod(p, "Slew bearing", (0, 0, 1.02), (0, 0, 1.34), 0.99, "Gunmetal", 36)
    prism(
        p,
        "House and balanced engine",
        [
            (-2.19, 1.28),
            (1.58, 1.28),
            (1.66, 1.52),
            (1.31, 2.04),
            (-1.94, 2.09),
            (-2.23, 1.87),
        ],
        0,
        2.34,
        "Yellow",
    )
    box(p, "Counterweight", (-1.69, 0.07, 1.97), (0.91, 2.14, 0.66), "Yellow", 0.19)
    box(
        p,
        "Counterweight rub strip",
        (-2.14, 0.03, 1.71),
        (0.095, 1.96, 0.18),
        "Gunmetal",
        0.045,
    )
    for i in range(7):
        y = -0.77 + i * 0.245
        solid(
            p,
            "Rear counterweight chevron",
            [
                (-2.149, y - 0.07, 1.88),
                (-2.149, y + 0.037, 1.88),
                (-2.149, y + 0.16, 2.05),
                (-2.149, y + 0.055, 2.05),
            ],
            [(0, 1, 2, 3)],
            "Dark",
        )
    box(
        p,
        "Engine access cover",
        (-1.62, 0.08, 2.316),
        (0.73, 1.62, 0.064),
        "Gold",
        0.027,
    )
    for yy in (-0.47, -0.32, -0.17, -0.02, 0.13, 0.28, 0.43):
        box(
            p,
            "Vent in engine access cover",
            (-1.66, yy, 2.355),
            (0.44, 0.049, 0.023),
            "Gunmetal",
            0.01,
        )
    cable(
        p,
        "Engine exhaust",
        [
            (-1.30, 0.79, 2.18),
            (-1.30, 0.79, 2.61),
            (-1.37, 0.79, 2.70),
            (-1.52, 0.79, 2.70),
        ],
        0.054,
        "Gunmetal",
    )
    for x in (-1.96, -1.80, -1.64, -1.48, -1.32):
        box(p, "Counterweight vents", (x, -1.08, 2.01), (0.071, 0.04, 0.36), "Gunmetal")
    for yy in (0.47, 0.65, 0.83):
        box(p, "Engine grille", (-1.12, yy, 2.15), (0.6, 0.09, 0.05), "Dark")
    prism(
        p,
        "Operator footwell",
        [(-0.94, 1.99), (1.04, 1.99), (0.98, 2.33), (-0.94, 2.33)],
        -0.66,
        1.06,
        "Gunmetal",
    )
    driving_seat(p, (-0.19, -0.66, 2.47), False)
    for yy in (-1.19, -0.13):
        beam(
            p,
            "Front rollover pillar",
            (0.96, yy, 2.31),
            (0.55, yy, 3.56),
            0.083,
            0.083,
            "Gunmetal",
        )
        beam(
            p,
            "Rear rollover pillar",
            (-0.94, yy, 2.31),
            (-0.76, yy, 3.57),
            0.085,
            0.085,
            "Gunmetal",
        )
    solid(
        p,
        "Rear cab glazing",
        [
            (-0.93, -1.18, 2.32),
            (-0.93, -0.14, 2.32),
            (-0.76, -0.14, 3.53),
            (-0.76, -1.18, 3.53),
        ],
        [(0, 1, 2, 3)],
        "Cab safety glass",
    )
    for yy in (-1.204, -0.116):
        prism(
            p,
            "Cab side glass",
            [(-0.92, 2.32), (0.94, 2.32), (0.55, 3.53), (-0.75, 3.53)],
            yy,
            0.018,
            "Cab safety glass",
        )
        beam(
            p,
            "Cab door pillar",
            (-0.19, yy, 2.30),
            (-0.21, yy, 3.43),
            0.068,
            0.05,
            "Gunmetal",
        )
        box(p, "Operator door grip", (-0.55, yy, 2.35), (0.22, 0.045, 0.06), "Ivory")
    solid(
        p,
        "Excavator windscreen",
        [
            (0.92, -1.12, 2.51),
            (0.92, -0.19, 2.51),
            (0.54, -0.19, 3.42),
            (0.54, -1.12, 3.42),
        ],
        [(0, 1, 2, 3)],
        "Cab safety glass",
    )
    box(p, "FOPS roof", (-0.12, -0.67, 3.57), (1.58, 1.20, 0.14), "Yellow", 0.06)
    cable(
        p,
        "Access rail",
        [(-1.36, -1.19, 1.82), (-1.36, -1.19, 2.51), (-0.96, -1.19, 2.51)],
        0.041,
        "Steel",
    )
    y = 0.41
    stationary = set(p.children)
    pivot = (1.0, y, 1.91)
    tooth_pivot = (6.36, y, 1.53)
    prism(
        p,
        "Fabricated boom",
        [
            (0.62, 1.78),
            (1.15, 1.65),
            (3.31, 4.79),
            (5.19, 4.65),
            (5.32, 4.99),
            (3.40, 5.54),
            (3.00, 5.27),
        ],
        y,
        0.54,
        "Yellow",
    )
    prism(
        p,
        "Crowd dipper",
        [
            (4.83, 5.03),
            (5.45, 5.12),
            (6.58, 1.67),
            (6.40, 1.33),
            (6.12, 1.47),
            (5.13, 4.32),
        ],
        y,
        0.43,
        "Yellow",
    )
    for xx, zz, rr in [
        (1.00, 1.91, 0.23),
        (3.26, 4.97, 0.16),
        (5.16, 4.84, 0.19),
        (6.36, 1.53, 0.18),
    ]:
        rod(p, "Boom hinge", (xx, y - 0.36, zz), (xx, y + 0.36, zz), rr, "Gunmetal", 28)
        for sign in (-1, 1):
            ss = y + sign * 0.37
            rod(
                p,
                "Hinge cap",
                (xx, ss, zz),
                (xx, ss + sign * 0.035, zz),
                rr * 0.67,
                "Steel",
                24,
            )
    piston(p, (3.33, 0.41, 5.46), (5.44, 0.41, 5.15), 0.13)
    rod(
        p,
        "Bucket barrel trunnion",
        (5.44, 0.52, 4.41),
        (5.44, 0.83, 4.41),
        0.085,
        "Steel",
        20,
    )
    for yy in (0.04, 0.76):
        cable(
            p,
            "Boom hydraulic hose",
            [
                (0.68, yy, 2.11),
                (2.96, yy, 5.03),
                (3.27, yy, 5.32),
                (4.94, yy, 4.97),
                (5.23, yy, 5.09),
                (5.43, yy, 4.70),
            ],
            0.028,
            "Dark",
        )
    dipper = set(p.children)
    for yy in (0.10, 0.72):
        beam(
            p,
            "Bucket linkage cheek",
            (6.34, yy, 1.48),
            (6.62, yy, 1.81),
            0.10,
            0.082,
            "Yellow",
        )
    rod(
        p,
        "Bucket ram cross pin",
        (6.62, 0.03, 1.81),
        (6.62, 0.83, 1.81),
        0.075,
        "Steel",
        20,
    )
    bucket = [
        (6.10, 1.60),
        (6.47, 1.76),
        (6.85, 1.32),
        (6.87, 0.88),
        (6.55, 0.61),
        (5.74, 0.38),
        (5.57, 0.47),
        (6.19, 1.03),
    ]
    for yy in (y - 0.54, y + 0.54):
        prism(p, "Bucket cheek", bucket, yy, 0.10, "Gunmetal")
    strip = [(6.47, 1.72), (6.81, 1.32), (6.82, 0.91), (6.52, 0.66), (5.72, 0.42)]
    for (x1, z1), (x2, z2) in pairwise(strip):
        solid(
            p,
            "Bucket curved back",
            [
                (x1, y - 0.56, z1),
                (x1, y + 0.56, z1),
                (x2, y + 0.56, z2),
                (x2, y - 0.56, z2),
            ],
            [(0, 1, 2, 3)],
            "Gunmetal",
        )
    for yy in (-0.46, -0.23, 0, 0.23, 0.46):
        prism(
            p,
            "Replaceable tooth",
            [(5.85, 0.53), (5.77, 0.36), (5.33, 0.34)],
            y + yy,
            0.12,
            "Steel",
        )

    pose_control(
        p, "Excavator • bucket pin", set(p.children) - dipper, tooth_pivot, (0, 36, 0)
    )
    boom_control = pose_control(
        p, "Excavator • main boom pin", set(p.children) - stationary, pivot, (0, -26, 0)
    )
    # Lower the tooth tips into the cut at rest and keep both cylinder pins
    # aligned with the boom when it lifts and the bucket curls.
    boom_control.rotation_euler.y = math.radians(17)
    boom_control.keyframe_insert("rotation_euler", frame=1)
    # Both ends now live under the main boom. Key the cylinder in that
    # coordinate system so reparenting cannot offset its animated positions.
    push_pin = (6.62, 0.74, 1.81)
    hinge = Vector(pivot)
    piston(
        boom_control,
        tuple(Vector((5.44, 0.74, 4.41)) - hinge),
        tuple(Vector(push_pin) - hinge),
        0.10,
        tuple(Vector(swing(push_pin, tooth_pivot, 36)) - hinge),
        name="Bucket curl",
    )
    for yy in (0.00, 0.82):
        end = (3.12, yy, 4.83)
        piston(p, (1.13, yy, 1.63), swing(end, pivot, 17), 0.12, swing(end, pivot, -26))


def mixer() -> None:
    """Build the red-cab mixer, inclined compound drum, spiral livery, hopper and open chute."""
    p = group("04 • MIXER / fresh concrete", (-13, 8, 0.035), -132)
    truck_base(p, (-2.65, -1.23, 2.59), 0.66, 7.75, 2.73, "Red")
    for yy in (-0.76, 0.76):
        beam(
            p,
            "Drum roller cradle",
            (-3.13, yy, 1.27),
            (-2.93, yy, 2.46),
            0.23,
            0.24,
            "Gunmetal",
        )
        beam(
            p,
            "Drum roller cradle",
            (-2.27, yy, 1.31),
            (-2.93, yy, 2.46),
            0.22,
            0.24,
            "Gunmetal",
        )
        beam(
            p,
            "Drum front bearing",
            (1.54, yy, 1.33),
            (1.02, 0, 2.23),
            0.21,
            0.21,
            "Gunmetal",
        )
    start = Vector((1.47, 0, 2.19))
    axis = Vector((-0.963, 0, 0.269)).normalized()
    side = Vector((0, 1, 0))
    up = Vector((axis.z, 0, -axis.x))
    stations = [
        (0, 0.41),
        (0.25, 0.77),
        (0.69, 1.01),
        (1.63, 1.18),
        (2.31, 1.20),
        (3.15, 1.11),
        (3.68, 0.91),
        (4.27, 0.50),
        (4.53, 0.44),
    ]
    lathe(p, "Welded mixer drum", start, axis, stations, "Ivory", 64)
    for s, r in ((0.65, 1.01), (2.35, 1.205), (3.26, 1.083)):
        lathe(
            p,
            "Circumferential wear band",
            start,
            axis,
            [(s - 0.045, r), (s + 0.045, r)],
            "Steel",
            48,
        )
    for offset in (0, math.pi):
        pts = []
        faces = []
        for i in range(61):
            s = 0.26 + 4.02 * i / 60
            (lo, r0), (hi, r1) = next(
                (a, b) for a, b in pairwise(stations) if a[0] <= s <= b[0]
            )
            radius = r0 + (r1 - r0) * (s - lo) / (hi - lo) + 0.011
            angle = offset + s * 1.3
            for n in range(7):
                t = angle + n * 0.115
                pts.append(
                    tuple(
                        start
                        + axis * s
                        + radius * (side * math.cos(t) + up * math.sin(t))
                    )
                )
            if i:
                j = 7 * i
                for n in range(6):
                    faces.append((j - 7 + n, j + n, j + n + 1, j - 6 + n))
        solid(p, "Spiral drum flash", pts, faces, "Red")
    end = start + axis * 4.535
    lathe(p, "Drum opening", end, axis, [(0, 0.46), (0.04, 0.45)], "Gunmetal", 48)
    # Open four-sided funnel at the high end of the drum.
    rim = [
        (-3.77, -0.80, 3.95),
        (-2.82, -0.80, 3.95),
        (-2.82, 0.80, 3.95),
        (-3.77, 0.80, 3.95),
    ]
    mouth = [
        (-3.45, -0.22, 3.16),
        (-3.11, -0.22, 3.16),
        (-3.11, 0.22, 3.16),
        (-3.45, 0.22, 3.16),
    ]
    for i in range(4):
        j = (i + 1) % 4
        solid(
            p,
            "Feed hopper",
            [rim[i], rim[j], mouth[j], mouth[i]],
            [(0, 1, 2, 3)],
            "Gold",
        )
        beam(p, "Hopper reinforced lip", rim[i], rim[j], 0.07, 0.08, "Yellow")
    rod(
        p, "Chute swivel pedestal", (-3.31, 0, 2.59), (-3.31, 0, 2.81), 0.30, "Gunmetal"
    )
    fixed_hopper = set(p.children)
    for yy in (-0.24, 0.24):
        solid(
            p,
            "Discharge chute flange",
            [
                (-3.31, yy, 2.79),
                (-5.37, yy + 0.39, 1.34),
                (-5.37, yy + 0.39, 1.53),
                (-3.31, yy, 3.0),
            ],
            [(0, 1, 2, 3)],
            "Steel",
        )
    solid(
        p,
        "Discharge trough",
        [
            (-3.31, -0.24, 2.79),
            (-3.31, 0.24, 2.79),
            (-5.37, 0.63, 1.34),
            (-5.37, 0.15, 1.34),
        ],
        [(0, 1, 2, 3)],
        "Steel",
    )
    pose_control(
        p,
        "Mixer • chute swivel",
        set(p.children) - fixed_hopper,
        (-3.31, 0, 2.79),
        (0, 0, 68),
    )
    for yy in (0.90, 1.32):
        beam(
            p,
            "Hopper ladder rail",
            (-3.88, yy, 0.5),
            (-3.24, yy, 3.57),
            0.062,
            0.06,
            "Steel",
        )
    for i in range(9):
        t = (i + 1) / 10
        x = -3.88 + t * 0.64
        z = 0.5 + t * 3.07
        rod(p, "Ladder rung", (x, 0.89, z), (x, 1.33, z), 0.03, "Steel", 12)
    for yy in (0.84, 1.39):
        cable(
            p,
            "Guard rail beside hopper",
            [
                (-3.72, yy, 2.98),
                (-3.72, yy, 3.95),
                (-3.59, yy, 4.05),
                (-2.92, yy, 4.05),
                (-2.88, yy, 3.05),
            ],
            0.036,
            "Yellow",
        )
    for i in range(7):
        box(
            p,
            "Hopper inspection grating",
            (-3.68 + 0.12 * i, 1.12, 3.02),
            (0.065, 0.62, 0.065),
            "Steel",
            0.009,
        )


def crane() -> tuple[Object, set[Object], set[Object]]:
    """Build the parked crane and identify its reusable upperworks.

    Returns:
        Truck, direct slewing parts and the first steel lift's tackle to stow
        before the later bridge installation. Outriggers stay with the truck.
    """
    p = group("03 • CRANE TRUCK / steel lift", (12, 6, 0.035), 11)
    truck_base(p, (-3.25, -1.90, 0.95, 2.63), 0.65, 8.84, 3.17, "Gold")
    box(p, "Crane deck", (-0.81, 0, 1.51), (6.26, 2.56, 0.32), "Gunmetal", 0.07)
    for x in (-3.33, 1.23):
        for sy in (-1, 1):
            for yy in (1.72, 2.50):
                box(
                    p,
                    "Outrigger telescope",
                    (x, sy * yy, 1.36),
                    (0.34, 1.25, 0.30),
                    "Gold",
                )
            rod(
                p,
                "Stabilizer jack",
                (x, sy * 3.0, 0.17),
                (x, sy * 3.0, 1.60),
                0.17,
                "Gunmetal",
                20,
            )
            rod(
                p,
                "Cylinder rod",
                (x, sy * 3.0, 0.2),
                (x, sy * 3.0, 0.62),
                0.12,
                "Chrome",
                20,
            )
            box(
                p,
                "Spreader mat",
                (x, sy * 3, 0.095),
                (0.95, 0.83, 0.16),
                "Timber dark",
                0.04,
            )
            rod(
                p,
                "Stabilizer shoe",
                (x, sy * 3, 0.15),
                (x, sy * 3, 0.22),
                0.31,
                "Steel",
                20,
            )
            for delta in (-0.31, 0, 0.31):
                box(
                    p,
                    "Outrigger hazard paint",
                    (x + 0.176, sy * 2.48 + delta, 1.36),
                    (0.028, 0.13, 0.27),
                    "Dark",
                )
    rod(p, "Slewing ring", (-0.8, 0, 1.65), (-0.8, 0, 1.96), 1.06, "Gunmetal", 44)
    chassis = set(p.children)
    box(p, "Turret platform", (-0.85, 0, 2.06), (3.18, 2.43, 0.34), "Gold", 0.09)
    box(p, "Cast counterweight", (0.29, 0, 2.57), (1.43, 2.47, 0.78), "Yellow", 0.17)
    for yy in (-0.78, -0.44, -0.1, 0.24, 0.58, 0.92):
        box(
            p,
            "Counterweight stripes",
            (1.025, yy, 2.59),
            (0.035, 0.16, 0.57),
            "Gunmetal",
        )
    prism(
        p,
        "Crane operator cabin",
        [(-2.28, 2.11), (-0.85, 2.11), (-0.76, 3.28), (-1.22, 3.71), (-2.10, 3.60)],
        -0.82,
        0.91,
        "Gold",
    )
    for yy in (-1.285, -0.357):
        prism(
            p,
            "Turret glazing",
            [(-2.12, 2.62), (-0.94, 2.62), (-0.92, 3.23), (-1.28, 3.56), (-2.02, 3.45)],
            yy,
            0.018,
            "Glass",
        )
    a = Vector((0.04, 0.28, 2.72))
    tip = Vector((-8.91, 0.28, 11.51))
    d = (tip - a).normalized()
    for t0, t1, w, h, mat in [
        (0, 0.47, 0.73, 0.74, "Gold"),
        (0.435, 0.74, 0.60, 0.66, "Yellow"),
        (0.72, 0.91, 0.47, 0.53, "Gunmetal"),
        (0.895, 1, 0.36, 0.42, "Steel"),
    ]:
        b0 = a.lerp(tip, t0)
        b1 = a.lerp(tip, t1)
        beam(p, "Telescoping boom section", b0, b1, w, h, mat, 0.026)
        beam(
            p,
            "Boom wear collar",
            b1 - d * 0.14,
            b1 + d * 0.025,
            w + 0.085,
            h + 0.07,
            "Gunmetal",
        )
    for yy in (-0.15, 0.70):
        piston(p, (-1.54, yy, 2.18), (-3.32, yy, 6.12), 0.13)
    # Follow the live hoist line from a flanged drum on the turret across the
    # top of the telescopic sections to the head sheave.
    for yy in (0.14, 0.78):
        prism(
            p,
            "Winch bearing cheek",
            [(0.64, 2.81), (1.55, 2.81), (1.39, 3.54), (0.86, 3.54)],
            yy,
            0.095,
            "Gold",
        )
        rod(
            p,
            "Winch drum flange",
            (1.11, yy - 0.05, 3.35),
            (1.11, yy + 0.05, 3.35),
            0.31,
            "Gunmetal",
            36,
        )
    rod(
        p,
        "Wire rope on winch",
        (1.11, 0.18, 3.35),
        (1.11, 0.74, 3.35),
        0.245,
        "Steel",
        40,
    )
    for i in range(10):
        yy = 0.19 + i * 0.054
        rod(
            p,
            "Coil of wire rope",
            (1.11, yy, 3.35),
            (1.11, yy + 0.029, 3.35),
            0.258,
            "Gunmetal",
            36,
        )
    cable(
        p,
        "Boom head lead line",
        [
            (1.11, 0.43, 3.60),
            (-0.08, 0.43, 3.24),
            (-4.10, 0.43, 7.28),
            (-8.85, 0.43, 11.70),
        ],
        0.031,
        "Steel",
    )
    original_tackle = set()
    for yy in (0.10, 0.44):
        rod(
            p,
            "Tip sheave",
            (-8.91, yy - 0.08, 11.48),
            (-8.91, yy + 0.08, 11.48),
            0.23,
            "Gunmetal",
            24,
        )
        line = rod(
            p,
            "Hoist cable",
            (-8.93, yy, 11.40),
            (-8.93, yy, 6.92),
            0.027,
            "Gunmetal",
            12,
        )
        line.keyframe_insert("scale", frame=1)
        line.scale.z = (11.40 - 6.92 - 1.85) / (11.40 - 6.92)
        line.keyframe_insert("scale", frame=81)
        line.scale.z = 1
        original_tackle.add(line)
    standing = set(p.children)
    block = (-8.93, 0.27, 6.76)
    box(p, "Hook block", block, (0.44, 0.34, 0.52), "Gold", 0.07)
    cable(
        p,
        "Forged lifting hook",
        [
            (-8.93, 0.27, 6.51),
            (-8.93, 0.27, 6.28),
            (-8.79, 0.27, 6.21),
            (-8.66, 0.27, 6.34),
        ],
        0.052,
        "Gunmetal",
    )
    for xx in (-10.65, -7.06):
        for yy in (0.17, 0.35):
            prism(
                p,
                "Lifting lug",
                [
                    (xx - 0.14, 5.29),
                    (xx + 0.14, 5.29),
                    (xx + 0.08, 5.48),
                    (xx - 0.08, 5.48),
                ],
                yy,
                0.05,
                "Red",
            )
        rod(
            p,
            "Sling shackle pin",
            (xx, 0.09, 5.42),
            (xx, 0.43, 5.42),
            0.055,
            "Steel",
            16,
        )
        rod(
            p,
            "Two-leg lifting sling",
            (-8.83, 0.27, 6.29),
            (xx, 0.26, 5.42),
            0.037,
            "Gunmetal",
            12,
        )
    for zz in (4.96, 5.27):
        box(
            p,
            "Suspended beam flange",
            (-8.87, 0.26, zz),
            (5.16, 0.34, 0.056),
            "Red",
            0.01,
        )
    box(p, "Suspended beam web", (-8.87, 0.26, 5.115), (5.16, 0.068, 0.3), "Red")
    cargo = pose_control(
        p, "Crane • suspended load", set(p.children) - standing, block, lift=1.85
    )
    original_tackle.update(cargo.children_recursive)
    return p, set(p.children) - chassis - original_tackle - {cargo}, original_tackle
