"""Civil works, terrain, construction stock and posed people for the reference file."""

from __future__ import annotations

import math
import random
from itertools import pairwise

from mathutils import Vector
from site_geometry import (
    MATERIALS,
    Object,
    Point,
    beam,
    box,
    cable,
    group,
    midpoint,
    rod,
    rounded,
    solid,
)


def ground_z(x: float, y: float) -> float:
    """Return cut-and-fill surface elevation in site metres at a world coordinate."""
    theta = math.atan2((y + 6.4) / 3.15, (x + 5.7) / 3.55)
    dist = math.sqrt(((x + 5.7) / 3.55) ** 2 + ((y + 6.4) / 3.15) ** 2)
    dist += 0.048 * math.sin(5 * theta) + 0.04 * math.cos(3 * theta)
    # Two cut faces and a narrow working bench expose the soil horizons.
    # The bottom is broad enough for the bucket to enter from the west lip.
    upper_cut = max(0, min(1, (1.06 - dist) / 0.19))
    lower_cut = max(0, min(1, (0.79 - dist) / 0.20))
    floor = -0.84 * upper_cut - 0.96 * lower_cut
    spoil = 0.0
    for cx, cy, rx, ry, height in [
        (-7.8, -1.83, 2.75, 1.35, 1.22),
        (-5.8, -1.37, 1.91, 1.43, 0.96),
        (-3.1, -2.14, 1.34, 0.92, 0.52),
        (-18.5, -10.5, 2.75, 1.82, 1.65),
        (-20.2, -9.7, 1.90, 1.11, 0.88),
    ]:
        rr = math.sqrt(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2)
        spoil += height * max(0, 1 - rr) ** 0.78
    disturbance = (
        0.033
        * (math.sin(x * 1.69 + y * 0.82) + math.sin(y * 1.63 - x * 0.66))
        * (upper_cut + spoil)
    )
    return floor + spoil + disturbance


def terrain() -> None:
    """Build a solid earth section with excavated elevations, striped soil layers and a gravel haul route."""
    p = group("00 • EARTHWORKS / existing grade")
    # Heightfield is continuous across the trench rim and spoil heaps.
    nx, ny = 145, 109
    verts = []
    faces = []
    mats = []
    for j in range(ny):
        for i in range(nx):
            x = -24 + 48 * i / (nx - 1)
            y = -18 + 36 * j / (ny - 1)
            verts.append((x, y, ground_z(x, y)))
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            faces.append((a, a + 1, a + 1 + nx, a + nx))
            h = sum(verts[k][2] for k in faces[-1]) / 4
            mats.append(3 if h < -1.18 else 1 if h < -0.42 else 2 if h > 0.15 else 0)
    base = solid(
        p,
        "Excavated formation | trench, spoil and compacted grade",
        verts,
        faces,
        "Soil base",
    )
    base.data.materials.append(MATERIALS["Subsoil"])
    base.data.materials.append(MATERIALS["Earth"])
    base.data.materials.append(MATERIALS["Cut clay"])
    for face, idx in zip(base.data.polygons, mats):
        face.material_index = idx
        face.use_smooth = True
    for za, zb, mat in [
        (-1.93, -1.32, "Earth"),
        (-1.32, -0.97, "Subsoil"),
        (-0.97, -0.80, "Earth"),
        (-0.80, -0.005, "Soil base"),
    ]:
        for sy in (-1, 1):
            box(
                p,
                "Exposed soil horizon",
                (0, sy * 17.94, (za + zb) / 2),
                (48, 0.12, zb - za),
                mat,
                0.025,
            )
        for sx in (-1, 1):
            box(
                p,
                "Side soil horizon",
                (sx * 23.94, 0, (za + zb) / 2),
                (0.12, 35.78, zb - za),
                mat,
                0.025,
            )
    box(p, "Soil block underside", (0, 0, -1.94), (47.97, 35.97, 0.08), "Earth", 0.02)
    sections = [
        (-18, 3.0, 9.0),
        (-15, 4.2, 10),
        (-12, 6.0, 10.6),
        (-8, 9.0, 10.6),
        (-4, 11.8, 9.5),
        (-0.8, 14.4, 8.8),
        (3, 16.1, 8.2),
        (9, 17.0, 7.4),
        (18, 16.4, 7.0),
    ]
    rng = random.Random(31287)
    # Build a coarse shoulder and two compacted wheel paths into one continuous
    # surface. Unequal widths and broken edges preserve the loose gravel margins.
    road_points, road_faces, surface_ids = [], [], []
    for row in range(73):
        y = -18 + row * 0.5
        (ya, xa, wa), (yb, xb, wb) = next(
            (a, b) for a, b in pairwise(sections) if a[0] <= y <= b[0]
        )
        t = (y - ya) / (yb - ya)
        center, width = xa + t * (xb - xa), wa + t * (wb - wa)
        left = center - width / 2 + rng.uniform(-0.26, 0.26)
        right = center + width / 2 + rng.uniform(-0.26, 0.26)
        line = center + 0.38 * math.sin(0.36 * y)
        tread = rng.uniform(0.19, 0.32)
        stations = [
            left - rng.uniform(0.2, 0.65),
            left,
            line - 1.1 - tread,
            line - 1.1 + tread,
            line + 1.1 - tread,
            line + 1.1 + tread,
            right,
            right + rng.uniform(0.2, 0.65),
        ]
        for i, x in enumerate(stations):
            road_points.append(
                (x, y, (0.013, 0.031, 0.049, 0.050, 0.050, 0.049, 0.031, 0.013)[i])
            )
            if row and i:
                n = row * 8 + i
                road_faces.append((n - 9, n - 8, n, n - 1))
                surface_ids.append((1, 0, 2, 0, 2, 0, 1)[i - 1])
        for edge in (left, right):
            for _ in range(3):
                x = edge + rng.uniform(-0.75, 0.75)
                stone = rng.uniform(0.034, 0.097)
                rock = rounded(
                    p,
                    "Loose aggregate shoulder",
                    (
                        x,
                        y + rng.uniform(-0.17, 0.17) if 0 < row < 72 else y * 0.993,
                        0.038,
                    ),
                    (stone, stone * 0.65, stone * 0.37),
                    "Shoulder gravel",
                )
                rock.rotation_euler.z = rng.random() * math.pi
    road = solid(
        p, "Compacted haul road and loose shoulders", road_points, road_faces, "Gravel"
    )
    for material in ("Shoulder gravel", "Compacted gravel"):
        road.data.materials.append(MATERIALS[material])
    for face, index in zip(road.data.polygons, surface_ids):
        face.material_index = index
    for i in range(184):
        # Uneven clusters on spoil, trench lips and the edge of the aggregate.
        a = rng.random() * 2 * math.pi
        r = rng.uniform(0.58, 1.25)
        if i % 3:
            x = -5.7 + 3.6 * r * math.cos(a)
            y = -6.4 + 3.16 * r * math.sin(a)
        else:
            x = rng.uniform(-20.9, -15.8)
            y = rng.uniform(-12.0, -9.0)
        size = rng.uniform(0.045, 0.17)
        rock = rounded(
            p,
            "Excavated stone",
            (x, y, ground_z(x, y) + size * 0.25),
            (size * 1.35, size * 0.76, size * 0.56),
            "Earth" if i % 3 else "Subsoil",
        )
        rock.rotation_euler.z = a
    for i in range(2):
        yy = -13.9 + i * 1.88
        for j in range(19):
            o = box(
                p,
                "Pressed crawler track",
                (-17 + 0.31 * j, yy, 0.012),
                (0.14, 0.61, 0.02),
                "Earth",
                0.007,
            )
            o.rotation_euler.z = 0.13
    for x, y, w, d in [(-13, 8, 10.8, 6.4), (12, 6, 10.3, 8.45)]:
        pad = box(
            p,
            "Compacted equipment hardstand",
            (x, y, 0.025),
            (w, d, 0.08),
            "Gravel",
            0.10,
        )
        pad.rotation_euler.z = math.radians(-4 if x < 0 else 11)


def i_beam(
    p: Object, a: Point, b: Point, width: float, depth: float, mat: str = "Steel blue"
) -> None:
    """Construct a horizontal or sloped steel I-section between endpoints, with real flanges."""
    for sign in (-1, 1):
        aa = tuple(Vector(a) + Vector((0, 0, sign * depth / 2)))
        bb = tuple(Vector(b) + Vector((0, 0, sign * depth / 2)))
        v = Vector(bb) - Vector(aa)
        o = box(
            p,
            "Rolled beam flange",
            (Vector(aa) + Vector(bb)) * 0.5,
            (v.length, width, 0.052),
            mat,
            0.009,
        )
        o.rotation_euler.y = -math.atan2(v.z, math.hypot(v.x, v.y))
        o.rotation_euler.z = math.atan2(v.y, v.x)
    v = Vector(b) - Vector(a)
    o = box(
        p,
        "Rolled beam web",
        (Vector(a) + Vector(b)) * 0.5,
        (v.length, 0.059, depth),
        mat,
        0.009,
    )
    o.rotation_euler.y = -math.atan2(v.z, math.hypot(v.x, v.y))
    o.rotation_euler.z = math.atan2(v.y, v.x)


def foundation() -> None:
    """Build the partially erected service building, with concrete bases and open formwork."""
    p = group("05 • BUILDING / frame & temporary works", (0, 10, 0.03))
    box(p, "Ground slab", (0, 0, 0.14), (11.5, 7.8, 0.28), "Concrete", 0.045)
    for x in (-5, -0.1, 4.8):
        for y in (-3, 3.1):
            box(p, "Column kicker", (x, y, 0.39), (0.90, 0.90, 0.25), "Pale concrete")
            box(
                p,
                "Cast concrete column",
                (x, y, 2.08),
                (0.52, 0.52, 3.56),
                "Pale concrete",
                0.05,
            )
            box(p, "Bearing plate", (x, y, 3.92), (0.67, 0.65, 0.09), "Gunmetal")
            for dx in (-0.165, 0.165):
                for dy in (-0.165, 0.165):
                    rod(
                        p,
                        "Exposed starter bar",
                        (x + dx, y + dy, 3.91),
                        (x + dx, y + dy, 4.73 + (x == -0.1) * 0.33),
                        0.025,
                        "Rust",
                        10,
                    )
            for z in (4.13, 4.4):
                cable(
                    p,
                    "Rebar tie",
                    [
                        (x - 0.19, y - 0.19, z),
                        (x - 0.19, y + 0.19, z),
                        (x + 0.19, y + 0.19, z),
                        (x + 0.19, y - 0.19, z),
                        (x - 0.19, y - 0.19, z),
                    ],
                    0.012,
                    "Gunmetal",
                )
    for y in (-3, 3.1):
        i_beam(p, (-5.27, y, 3.70), (5.08, y, 3.70), 0.31, 0.36)
    for x in (-5, -2.52, -0.10, 2.33, 4.80):
        i_beam(p, (x, -3.27, 3.71), (x, 3.37, 3.71), 0.27, 0.31)
    # The finished portion stops at mid-span so the framing remains visible.
    box(
        p,
        "Partial upper concrete deck",
        (-2.54, 0.08, 3.96),
        (5.48, 6.61, 0.23),
        "Concrete",
        0.035,
    )
    # One bay shows the next pour in section: timber joists support the
    # shutters, and the tying mat extends past the live edge of the pour.
    for y in (-2.87, -1.55, -0.23, 1.09, 2.41):
        box(p, "Deck shutter joist", (1.00, y, 3.82), (2.20, 0.10, 0.16), "Timber dark")
    for i in range(6):
        box(
            p,
            "Deck shutter board",
            (0.32 + i * 0.30, -0.10, 3.93),
            (0.285, 5.90, 0.065),
            "Wood",
            0.008,
        )
    for i in range(16):
        y = -2.77 + 0.36 * i
        rod(
            p,
            "Slab reinforcement projecting from pour",
            (0.10, y, 4.06),
            (2.07 + (i % 3) * 0.055, y, 4.06),
            0.023,
            "Rust",
            10,
        )
    for x in (0.43, 0.84, 1.25, 1.66, 1.95):
        rod(
            p,
            "Cross bar of exposed mat",
            (x, -2.88, 4.10),
            (x, 2.78, 4.10),
            0.021,
            "Rust",
            10,
        )
    for x in (0.48, 1.59):
        for y in (-2.52, -0.18, 2.30):
            box(
                p, "Shoring sole plate", (x, y, 0.33), (0.43, 0.36, 0.08), "Timber dark"
            )
            rod(
                p,
                "Adjustable shoring prop",
                (x, y, 0.37),
                (x, y, 2.68),
                0.069,
                "Red",
                16,
            )
            rod(p, "Shoring extension", (x, y, 2.58), (x, y, 3.65), 0.046, "Steel", 16)
            rod(p, "Screw collar", (x, y, 2.56), (x, y, 2.77), 0.089, "Gunmetal", 16)
            box(p, "Fork head bearing", (x, y, 3.68), (0.20, 0.24, 0.12), "Gunmetal")
        box(
            p,
            "Shoring bearer under joists",
            (x, -0.08, 3.74),
            (0.16, 5.70, 0.12),
            "Wood",
        )
    for x in (-4.99, -2.52, -0.12):
        for y in (-3.13, 3.16):
            rod(p, "Temporary edge post", (x, y, 4.07), (x, y, 5.17), 0.042, "Gold", 12)
    for y in (-3.13, 3.16):
        for z in (4.56, 5.12):
            rod(p, "Deck edge rail", (-5.08, y, z), (-0.10, y, z), 0.035, "Gold", 12)
    # Timber form for new wall, with visible panels, battens and diagonal shoring.
    for j in range(7):
        x = -2.91 + j * 0.88
        box(p, "Wall form plywood", (x, 2.38, 1.52), (0.86, 0.13, 2.43), "Wood", 0.011)
        for edge in (-0.39, 0.39):
            box(
                p,
                "Form panel stud",
                (x + edge, 2.28, 1.49),
                (0.08, 0.10, 2.40),
                "Timber dark",
            )
    for z in (0.76, 1.54, 2.28):
        box(
            p,
            "Continuous form waler",
            (-0.27, 2.20, z),
            (6.28, 0.12, 0.11),
            "Timber dark",
        )
    for x in (-2.8, -0.35, 2.05):
        beam(p, "Raking brace", (x, 0.69, 0.38), (x, 2.17, 2.20), 0.13, 0.13, "Wood")
        box(p, "Brace foot", (x, 0.70, 0.32), (0.39, 0.53, 0.09), "Timber dark")
    for y in (-2.8, -0.4, 2.2):
        for x in (-6.36, -5.5):
            rod(p, "Scaffold standard", (x, y, 0.14), (x, y, 4.79), 0.044, "Steel", 12)
            box(p, "Scaffold foot", (x, y, 0.11), (0.31, 0.28, 0.11), "Timber dark")
        for z in (1.34, 2.70, 4.12):
            rod(p, "Scaffold transom", (-6.36, y, z), (-5.50, y, z), 0.038, "Steel", 12)
    for x in (-6.36, -5.50):
        for z in (1.34, 2.70, 3.66, 4.60):
            rod(p, "Scaffold ledger", (x, -2.87, z), (x, 2.30, z), 0.039, "Steel", 12)
        for ya, yb in ((-2.8, -0.4), (-0.4, 2.2)):
            rod(
                p,
                "Scaffold crossbrace",
                (x, ya, 1.34),
                (x, yb, 3.66),
                0.028,
                "Steel",
                10,
            )
    for x in (-6.22, -5.93, -5.64):
        for z in (1.39, 2.76):
            box(p, "Scaffold plank", (x, -0.27, z), (0.27, 5.25, 0.08), "Wood")
    for x in (3.35, 3.81):
        beam(
            p,
            "Access ladder rail",
            (x, -3.96, 0.31),
            (x, -3.16, 4.31),
            0.075,
            0.07,
            "Steel",
        )
    for j in range(12):
        f = (j + 1) / 13
        rod(
            p,
            "Access ladder rung",
            (3.33, -3.96 + 0.8 * f, 0.31 + 4 * f),
            (3.83, -3.96 + 0.8 * f, 0.31 + 4 * f),
            0.028,
            "Steel",
            12,
        )


def jersey(p: Object, x: float, y: float) -> None:
    """Place one cast Jersey barrier, complete with chamfered shoulders and lifting slots."""
    # Define the transverse silhouette, then extrude it along X.
    section = [
        (-0.37, 0.08),
        (0.37, 0.08),
        (0.37, 0.26),
        (0.18, 0.51),
        (0.14, 0.92),
        (-0.14, 0.92),
        (-0.18, 0.51),
        (-0.37, 0.26),
    ]
    n = len(section)
    pts = [(x + offset, y + yy, z) for offset in (-1.49, 1.49) for yy, z in section]
    faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    faces.extend((i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n))
    solid(p, "Precast barrier", pts, faces, "Pale concrete")
    for xx in (-1.23, 1.23):
        box(
            p, "Reflector plate", (x + xx, y - 0.153, 0.79), (0.31, 0.026, 0.16), "Gold"
        )
    for xx in (-0.83, 0.83):
        rod(
            p,
            "Lifting insert",
            (x + xx, y, 0.918),
            (x + xx, y, 0.928),
            0.067,
            "Dark",
            16,
        )


def supplies() -> None:
    """Place fence runs, stored fabricated components, timber bundles, trench protection and site tools."""
    p = group("07 • LOGISTICS / stored materials and protection")
    for x in (-19.8, -16.65, -13.50, 12.6, 15.75, 18.9):
        jersey(p, x, -15.45)
    for xx in (-3.75, -1.55, 0.65):
        for zz in (0.38, 1.03):
            box(
                p,
                "Barrier running board",
                (xx, -10.35, zz),
                (2.24, 0.10, 0.15),
                "Orange",
            )
            for j in range(4):
                o = box(
                    p,
                    "Reflective chevron",
                    (xx - 0.83 + j * 0.49, -10.41, zz),
                    (0.21, 0.016, 0.16),
                    "Ivory",
                    0.002,
                )
                o.rotation_euler.y = 0.31
        for x in (xx - 1.03, xx + 1.03):
            box(p, "Barricade foot", (x, -10.35, 0.065), (0.33, 0.61, 0.12), "Rubber")
            box(p, "Barricade upright", (x, -10.35, 0.63), (0.082, 0.08, 1.14), "Steel")
    # Timber stacks sit on transverse dunnage, spaced for a lifting fork.
    for x, y, length in [(-14.5, 14.9, 4.3), (-7.5, 15.1, 4.6)]:
        for dx in (-1.45, 1.45):
            box(
                p,
                "Timber stack bearer",
                (x + dx, y, 0.10),
                (0.21, 1.42, 0.18),
                "Timber dark",
            )
        for j in range(6):
            for k in range(5):
                box(
                    p,
                    "Sawn construction timber",
                    (
                        x + 0.045 * math.sin(k + 3 * j),
                        y + (k - 2) * 0.24,
                        0.27 + 0.17 * j,
                    ),
                    (length, 0.22, 0.15),
                    "Wood" if (k + j) % 3 else "Timber dark",
                )
        for dx in (-1.4, 1.4):
            cable(
                p,
                "Bundle strap",
                [
                    (x + dx, y - 0.61, 0.19),
                    (x + dx, y - 0.61, 1.20),
                    (x + dx, y + 0.61, 1.20),
                    (x + dx, y + 0.61, 0.19),
                ],
                0.024,
                "Gunmetal",
            )
    # Concrete pipe stock has open bores in both ends and visible wall thickness.
    for y, z in [(-0.44, 0.54), (0.5, 0.54), (0, 1.37)]:
        cy, cz = -0.8 + y, z
        verts = []
        faces = []
        n = 40
        for xx, rr in [(-20.1, 0.52), (-16.5, 0.52), (-16.5, 0.40), (-20.1, 0.40)]:
            for j in range(n):
                a = 2 * math.pi * j / n
                verts.append((xx, cy + rr * math.sin(a), cz + rr * math.cos(a)))
        for k in range(4):
            for j in range(n):
                faces.append(
                    (
                        k * n + j,
                        k * n + (j + 1) % n,
                        ((k + 1) % 4) * n + (j + 1) % n,
                        ((k + 1) % 4) * n + j,
                    )
                )
        solid(p, "Precast drainage pipe", verts, faces, "Pale concrete")
    for row in range(3):
        for col in range(5 - row):
            y = -12.85 + col * 0.20 + row * 0.10
            z = 0.20 + 0.17 * row
            rod(p, "Rebar stock", (-7.6, y, z), (-2.3, y, z), 0.083, "Rust", 12)
    for xx in (-6.8, -3.0):
        box(
            p, "Bar bundle bearer", (xx, -12.45, 0.09), (0.17, 1.5, 0.14), "Timber dark"
        )
    for j in range(3):
        i_beam(
            p, (-4.20 + 3 * j, 15.85, 0.32), (-4.20 + 3 * j, 12.85, 0.32), 0.32, 0.44
        )
    # Boundaries remain open toward the viewer and between working areas.
    for xx in range(-22, 23, 3):
        rod(p, "Perimeter post", (xx, 16.57, 0), (xx, 16.57, 1.83), 0.043, "Steel", 10)
    for z in (0.48, 1.52):
        rod(p, "Rear fence rail", (-22, 16.57, z), (22, 16.57, z), 0.037, "Steel", 12)
    for xx in range(-21, 22):
        rod(
            p,
            "Fence infill",
            (xx, 16.57, 0.48),
            (xx + 0.80, 16.57, 1.52),
            0.015,
            "Steel",
            8,
        )
    for x, y in [
        (-4.3, -11.5),
        (2.3, -11.3),
        (6.7, -4.1),
        (8.4, 1.4),
        (-19.6, 4.3),
        (-12.7, 1.8),
        (2.4, 5.9),
        (19.1, 8.8),
    ]:
        box(p, "Cone foot", (x, y, 0.027), (0.42, 0.42, 0.052), "Rubber")
        rod(p, "Traffic cone", (x, y, 0.05), (x, y, 0.62), 0.17, "Signal", 24, 0.035)
        rod(p, "Reflective band", (x, y, 0.29), (x, y, 0.40), 0.117, "Ivory", 24, 0.093)
    for x, y in [(-18.6, 12.6), (-19.3, 12.5), (-19, 13.2)]:
        rod(p, "Steel drum", (x, y, 0.035), (x, y, 0.94), 0.31, "Teal", 32)
        for zz in (0.14, 0.36, 0.68, 0.91):
            rod(p, "Drum hoop", (x, y, zz), (x, y, zz + 0.034), 0.322, "Steel", 32)
        rod(
            p,
            "Drum bung",
            (x + 0.13, y, 0.94),
            (x + 0.13, y, 0.953),
            0.044,
            "Gunmetal",
            14,
        )
    for x, y in [(-20.1, -13.1), (19.8, 14.3)]:
        box(p, "Site light base", (x, y, 0.12), (0.73, 0.68, 0.22), "Concrete")
        rod(p, "Light mast", (x, y, 0.22), (x, y, 4.57), 0.066, "Steel", 12)
        box(p, "Light yoke", (x, y, 4.47), (0.84, 0.1, 0.13), "Gunmetal")
        for off in (-0.34, 0.34):
            box(
                p,
                "Floodlight housing",
                (x + off, y - 0.05, 4.50),
                (0.46, 0.22, 0.28),
                "Gunmetal",
                0.05,
            )
            box(
                p,
                "Floodlight diffuser",
                (x + off, y - 0.174, 4.49),
                (0.40, 0.02, 0.21),
                "Light",
            )


def worker(
    name: str, origin: Point, yaw: float, pose: str, coat: str, skin: str, helmet: str
) -> None:
    """Pose a 1.75 m site worker in boots, reflective vest and hard hat.

    Args:
        name: Trade or activity shown in the outliner.
        origin: Boots' ground point, in world metres.
        yaw: Bearing in degrees about Z. Workers face local +X.
        pose: One of signal, shovel, plans, carry, walk or inspect.
        coat: Vest material entry in the site palette.
        skin: Skin pigment for the face and hands.
        helmet: Hard-hat material entry.
    """
    p = group("06 • CREW / " + name, origin, yaw)
    stride = 0.15 if pose in ("walk", "shovel", "carry") else 0.055
    for sign in (-1, 1):
        foot = (stride * sign, sign * 0.15, 0.1)
        knee = (stride * 0.35 * sign + 0.025, sign * 0.14, 0.53)
        hip = (0, sign * 0.12, 0.93)
        box(
            p,
            "Laced boot",
            (foot[0] + 0.07, foot[1], 0.09),
            (0.32, 0.175, 0.18),
            "Dark",
            0.065,
        )
        rod(p, "Work trouser calf", foot, knee, 0.092, "Navy", 14, 0.11)
        rod(p, "Work trouser thigh", knee, hip, 0.113, "Denim", 16, 0.127)
        rod(
            p,
            "Trouser cuff",
            midpoint(foot, knee, 0.52),
            midpoint(foot, knee, 0.61),
            0.105,
            "Cream",
            16,
        )
    rounded(p, "Utility trouser seat", (0, 0, 0.94), (0.154, 0.218, 0.17), "Denim")
    rounded(p, "Long sleeve work shirt", (0, 0, 1.20), (0.156, 0.215, 0.305), "Navy")
    rounded(p, "High visibility waistcoat", (0.0, 0, 1.19), (0.184, 0.248, 0.288), coat)
    for z in (1.13, 1.20):
        rounded(p, "Reflective torso band", (0, 0, z), (0.188, 0.252, 0.028), "Cream")
    for yy in (-0.102, 0.102):
        beam(
            p,
            "Reflective shoulder tape",
            (0.15, yy, 1.19),
            (0.10, yy, 1.41),
            0.038,
            0.04,
            "Cream",
        )
    rod(p, "Neck", (0, 0, 1.37), (0.01, 0, 1.51), 0.074, skin, 16)
    rounded(p, "Face", (0.026, 0, 1.54), (0.107, 0.103, 0.141), skin)
    for eye_y in (-0.045, 0.045):
        rounded(p, "Safety lens", (0.122, eye_y, 1.563), (0.017, 0.047, 0.021), "Dark")
    rounded(p, "Nose", (0.127, 0, 1.54), (0.032, 0.031, 0.033), skin)
    for yy in (-0.101, 0.101):
        rounded(p, "Ear", (0.018, yy, 1.54), (0.032, 0.017, 0.04), skin)
    rounded(p, "Helmet brim", (0.027, 0, 1.645), (0.158, 0.136, 0.026), helmet)
    rounded(p, "Hard hat shell", (0.005, 0, 1.686), (0.124, 0.121, 0.09), helmet)
    box(p, "Hard hat ridge", (0.004, 0, 1.766), (0.11, 0.035, 0.016), helmet, 0.008)
    poses = {
        "signal": [
            ((0.03, -0.33, 1.48), (0.07, -0.43, 1.82)),
            ((0.12, 0.37, 1.25), (0.26, 0.40, 1.36)),
        ],
        "shovel": [
            ((0.24, -0.28, 1.09), (0.48, -0.18, 1.18)),
            ((0.15, 0.30, 1.15), (0.34, 0.17, 0.88)),
        ],
        "plans": [
            ((0.23, -0.29, 1.13), (0.42, -0.22, 1.30)),
            ((0.21, 0.32, 1.13), (0.42, 0.23, 1.30)),
        ],
        "carry": [
            ((0.17, -0.32, 1.08), (0.27, -0.29, 1.24)),
            ((0.12, 0.27, 1.11), (0.25, 0.28, 1.23)),
        ],
        "walk": [
            ((0.07, -0.31, 1.05), (0.24, -0.29, 0.92)),
            ((-0.11, 0.30, 1.07), (-0.16, 0.24, 0.86)),
        ],
        "inspect": [
            ((0.16, -0.3, 1.14), (0.31, -0.13, 1.24)),
            ((0.19, 0.27, 1.13), (0.29, 0.15, 1.27)),
        ],
    }
    for sign, (elbow, hand) in zip((-1, 1), poses[pose]):
        shoulder = (0, 0.226 * sign, 1.35)
        rod(p, "Shirt sleeve", shoulder, elbow, 0.092, "Navy", 16, 0.074)
        rod(p, "Forearm", elbow, hand, 0.073, "Denim", 16, 0.050)
        rounded(p, "Work glove", hand, (0.061, 0.060, 0.073), "Cream")
    if pose == "plans":
        board = box(
            p, "Folded plan", (0.43, 0, 1.30), (0.34, 0.54, 0.02), "Ivory", 0.004
        )
        board.rotation_euler.y = -0.20
        for yy in (-0.13, 0.04, 0.15):
            box(
                p, "Plan line", (0.42, yy, 1.326), (0.15, 0.009, 0.003), "Steel blue", 0
            )
    if pose == "shovel":
        rod(
            p,
            "Shovel shaft",
            (0.19, 0.37, 0.12),
            (0.56, -0.31, 1.42),
            0.024,
            "Wood",
            14,
        )
        blade = box(
            p, "Shovel blade", (0.19, 0.37, 0.105), (0.29, 0.21, 0.074), "Steel", 0.03
        )
        blade.rotation_euler.y = 0.3
    if pose == "carry":
        box(p, "Carried timber", (0.29, 0, 1.21), (0.15, 1.18, 0.13), "Wood")


def crew() -> None:
    """Place six workers at task-relevant locations and orient them toward their activities."""
    worker(
        "banksman signalling excavation",
        (-8.8, -10.6, 0.03),
        105,
        "signal",
        "Orange",
        "Skin dark",
        "Ivory",
    )
    worker(
        "groundworker with shovel",
        (-3.2, -2.32, ground_z(-3.2, -2.32)),
        191,
        "shovel",
        "Lime",
        "Skin",
        "Gold",
    )
    worker(
        "engineer checking drawings",
        (-1.9, 3.9, 0.03),
        -49,
        "plans",
        "Orange",
        "Skin light",
        "Ivory",
    )
    worker(
        "steel lift signaller", (6.7, 3.6, 0.03), 120, "signal", "Lime", "Skin", "Gold"
    )
    worker(
        "carpenter moving timber",
        (-4.4, 13.7, 0.32),
        -40,
        "carry",
        "Orange",
        "Skin dark",
        "Ivory",
    )
    worker(
        "plant operative", (15.9, -5.7, 0.07), 168, "walk", "Lime", "Skin light", "Gold"
    )
