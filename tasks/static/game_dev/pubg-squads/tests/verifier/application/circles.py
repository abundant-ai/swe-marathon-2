"""Measure the two coloured map rings in captured pixels after a reviewer locates the map."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from statistics import median
from typing import Literal

from PIL import Image, ImageChops, ImageFilter


@dataclass(frozen=True)
class PixelCircle:
    """An estimated map circle in screen pixels."""

    x: float
    y: float
    radius: float


def colour_match(pixel: tuple[int, int, int], colour: str) -> bool:
    """Recognize a moderately antialiased blue or white map stroke.

    Args:
        pixel: Red, green and blue channel values from a private screen frame.
        colour: Current or destination boundary colour.

    Returns:
        Whether the pixel could be part of the specified stroke.
    """
    r, g, b = pixel
    if colour == "blue":
        return b - r > 42 and b > 110 and b >= g * 0.99
    return min(r, g, b) > 167 and max(r, g, b) - min(r, g, b) < 47


def coarse_ring(
    image: Image.Image, hint: PixelCircle, colour: str
) -> PixelCircle | None:
    """Find a broadly supported circular stroke when the initial visual estimate is imprecise.

    Args:
        image: Private source image.
        hint: Approximate location to disambiguate similarly coloured controls.
        colour: Requested boundary colour.

    Returns:
        A pixel-based circle seed, or None if there is no well-supported visible circle.
    """
    factor = 2 if min(image.size) > 300 else 1
    thumb = image.convert("RGB").resize(
        (image.width // factor, image.height // factor), Image.Resampling.BILINEAR
    )
    w, h = thumb.size
    mask = Image.frombytes(
        "L",
        thumb.size,
        bytes(255 if colour_match(p, colour) else 0 for p in thumb.getdata()),
    )
    edge = ImageChops.subtract(mask, mask.filter(ImageFilter.MinFilter(3)))
    points = [(i % w, i // w) for i, strength in enumerate(edge.getdata()) if strength]
    if len(points) < 35:
        return None
    rng = random.Random(78129)
    if len(points) > 18000:
        points = rng.sample(points, 18000)
    pixels = edge.load()
    angles = [
        (math.cos(j * math.tau / 48), math.sin(j * math.tau / 48)) for j in range(48)
    ]
    best = 0.0
    winner = None
    for _ in range(850):
        (ax, ay), (bx, by), (cx, cy) = rng.sample(points, 3)
        det = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
        if abs(det) < 10:
            continue
        aa, bb, cc = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
        x = (aa * (by - cy) + bb * (cy - ay) + cc * (ay - by)) / det
        y = (aa * (cx - bx) + bb * (ax - cx) + cc * (bx - ax)) / det
        radius = math.hypot(ax - x, ay - y)
        shift = math.hypot(x * factor - hint.x, y * factor - hint.y) + abs(
            radius * factor - hint.radius
        )
        if not 2 <= radius < max(w, h) or shift > max(230, hint.radius * 0.95):
            continue
        hits = 0
        for dx, dy in angles:
            for dr in (-1, 0, 1):
                px, py = round(x + (radius + dr) * dx), round(y + (radius + dr) * dy)
                if 0 <= px < w and 0 <= py < h and pixels[px, py]:
                    hits += 1
                    break
        score = hits - min(3, shift / 100)
        if hits >= 30 and score > best:
            best = score
            winner = PixelCircle(x * factor, y * factor, radius * factor)
    return winner


def fit_ring(
    image: Image.Image, seed: PixelCircle, colour: Literal["blue", "white"]
) -> PixelCircle | None:
    """Refine an approximate visible ring using visible contours across the map.

    Args:
        image: Real RGB frame captured under supervisor control.
        seed: Approximate centre and radius located on this same image.
        colour: Current blue boundary or the white destination.

    Returns:
        Robust fitted centre and radius, or None for an incomplete or ambiguous ring.
    """
    if (
        not all(math.isfinite(x) for x in (seed.x, seed.y, seed.radius))
        or seed.radius < 2
    ):
        return None
    pixels = image.convert("RGB").load()
    width, height = image.size
    current = coarse_ring(image, seed, colour) or seed
    for _ in range(4):
        span = min(48, max(12, round(current.radius * 0.22)))
        points = []
        for j in range(96):
            angle = math.tau * j / 96
            dx, dy = math.cos(angle), math.sin(angle)
            runs = []
            streak = []
            first = max(1, round(current.radius) - span)
            last = round(current.radius) + span
            for rad in range(first, last + 1):
                x, y = round(current.x + rad * dx), round(current.y + rad * dy)
                if not (0 <= x < width and 0 <= y < height):
                    break
                if colour_match(pixels[x, y], colour):
                    streak.append(rad)
                    continue
                if streak:
                    # A bounded stroke has two edges. A filled disk has just the outer edge.
                    runs.append(
                        streak[-1] + 0.5 if streak[0] == first else median(streak)
                    )
                    streak = []
            if streak and streak[0] > first and streak[-1] == last:
                # Only the start of the tinted exterior is a measured contour.
                runs.append(streak[0] - 0.5)
            if runs:
                radius = min(runs, key=lambda val: abs(val - current.radius))
                points.append((dx, dy, radius))
        if len(points) < 40 or any(
            sum(1 for dx, dy, _ in points if a * dx > 0.1 and b * dy > 0.1) < 5
            for a in (-1, 1)
            for b in (-1, 1)
        ):
            return None
        # Fit radial offset = dx*centre_shift_x + dy*centre_shift_y + radius_shift.
        for _ in range(2):
            matrix = [
                [
                    sum(
                        v[i] * v[k]
                        for v in ((x, y, 1, r - current.radius) for x, y, r in points)
                    )
                    for k in range(4)
                ]
                for i in range(3)
            ]
            for i in range(3):
                pivot = max(range(i, 3), key=lambda k: abs(matrix[k][i]))
                matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
                weight = matrix[i][i]
                if abs(weight) < 1e-8:
                    return None
                matrix[i] = [v / weight for v in matrix[i]]
                for k in range(3):
                    if k != i:
                        factor = matrix[k][i]
                        matrix[k] = [
                            a - factor * b
                            for a, b in zip(matrix[k], matrix[i], strict=True)
                        ]
            ox, oy, change = (row[3] for row in matrix)
            residuals = [
                abs(r - current.radius - ox * x - oy * y - change) for x, y, r in points
            ]
            cutoff = max(1.7, 3 * median(residuals))
            points = [
                v for v, delta in zip(points, residuals, strict=True) if delta <= cutoff
            ]
            if len(points) < 36:
                return None
        current = PixelCircle(current.x + ox, current.y + oy, current.radius + change)
        if current.radius < 1:
            return None
    return current


def ruler_length(
    image: Image.Image, label: tuple[int, int, int, int], hint: float
) -> float | None:
    """Measure a straight map scale bar near its visible distance label.

    Args:
        image: Original native map capture.
        label: Left, top, right and bottom of the numeric scale label in pixels.
        hint: Approximate length used to locate the bar, never returned as a measurement.

    Returns:
        The full pixel span of a visible stripe, including adjacent colour segments, or None.
    """
    from itertools import groupby

    left, top, right, bottom = label
    pixels = image.convert("RGB")
    margin = max(35, 2 * (bottom - top))
    area = (
        max(0, int(left - 1.7 * hint)),
        max(0, top - margin - 9),
        min(pixels.width, int(right + 1.7 * hint + 1)),
        min(pixels.height, bottom + margin + 10),
    )
    crop = pixels.crop(area)
    # A scale stripe differs from the map immediately above and below it. Measuring
    # that contrast across its entire span includes both colours of a segmented bar.
    masks = []
    for offset in (3, 8):
        bands = []
        for side in (-offset, offset):
            diff = ImageChops.difference(crop, ImageChops.offset(crop, 0, side))
            red, green, blue = diff.split()
            bands.append(ImageChops.lighter(red, ImageChops.lighter(green, blue)))
        masks.append(ImageChops.darker(*bands))
    mask = ImageChops.lighter(*masks)
    candidates = {}
    for y in range(8, crop.height - 8):
        world_y = y + area[1]
        points = [x for x in range(crop.width) if mask.getpixel((x, y)) >= 28]
        for _, contiguous in groupby(enumerate(points), lambda pair: pair[1] - pair[0]):
            run = [x for _, x in contiguous]
            width = len(run)
            if width < 12 or not 0.67 * hint <= width <= 1.55 * hint:
                continue
            start = area[0] + run[0]
            end = start + width - 1
            if top <= world_y <= bottom and start <= right and end >= left:
                continue
            dx = max(0, left - end, start - right)
            dy = max(0, top - world_y, world_y - bottom)
            if math.hypot(dx, dy) <= margin:
                candidates.setdefault((start, width), []).append(world_y)
    ranked = []
    for (start, width), ys in candidates.items():
        if not 1 <= len(ys) <= 16:
            continue
        dx = max(0, left - (start + width - 1), start - right)
        dy = min(max(0, top - y, y - bottom) for y in ys)
        ranked.append((math.hypot(dx, dy) + 0.20 * abs(width - hint), start, width))
    ranked.sort()
    if not ranked or (
        len(ranked) > 1
        and ranked[1][0] - ranked[0][0] < 1
        and abs(ranked[1][2] - ranked[0][2]) > 3
    ):
        return None
    return float(ranked[0][2])
