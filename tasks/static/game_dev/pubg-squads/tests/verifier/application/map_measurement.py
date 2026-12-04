"""Measure real map boundaries with native pixels, visible labels and independent scale bars."""

from __future__ import annotations

import io
import math
import os
import re
import subprocess
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from statistics import median

from PIL import Image, ImageOps
from verifier.application.circles import (
    PixelCircle,
    colour_match,
    fit_ring,
    ruler_length,
)
from verifier.application.desktop import TextLine, visible_text
from verifier.application.map_registration import map_labels, map_text
from verifier.judging.map_view import MapPoint, MarkerGuide, locate_rings


@dataclass(frozen=True)
class MapMeasurement:
    """Measurements on one native screen. Missing features stay unknown."""

    blue: PixelCircle | None
    white: PixelCircle | None
    labels: dict[str, complex]
    metres_per_pixel: float | None
    ruler_pixels: float | None
    own_marker: complex | None = None


METRIC = re.compile(
    r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*"
    r"(kilomet(?:er|re)s?|km|met(?:er|re)s?|m)\b",
    re.IGNORECASE,
)


def magnified_label(image: Image.Image, box: tuple[int, int, int, int]) -> str:
    """Read the actual glyphs near a possible scale label at a larger size.

    Args:
        image: Original game frame with the map open.
        box: Native bounds of the possible printed label.

    Returns:
        Text transcribed from these pixels or an empty string if unreadable.
    """
    left, top, right, bottom = box
    crop = image.crop(
        (
            max(0, left - 5),
            max(0, top - 4),
            min(image.width, right + 6),
            min(image.height, bottom + 5),
        )
    ).convert("L")
    if not crop.width or not crop.height:
        return ""
    enlarged = crop.resize((6 * crop.width, 6 * crop.height), Image.Resampling.LANCZOS)
    if crop.getpixel((0, 0)) < 128:
        enlarged = ImageOps.invert(enlarged)
    with io.BytesIO() as buffer:
        ImageOps.autocontrast(enlarged).save(buffer, format="PNG")
        try:
            run = subprocess.run(
                ["/usr/bin/tesseract", "stdin", "stdout", "--psm", "7", "-l", "eng"],
                input=buffer.getvalue(),
                capture_output=True,
                timeout=4,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except subprocess.TimeoutExpired:
            return ""
    return (
        run.stdout.decode("utf-8", errors="replace").strip()
        if run.returncode == 0
        else ""
    )


def measured_scale(
    image: Image.Image,
    lines: tuple[TextLine, ...],
    metres: float,
    hint: float,
    label_hint: MapPoint | None = None,
) -> float | None:
    """Read a labelled scale from a stripe or two aligned coordinate ticks.

    Args:
        image: Native map pixels from the ordinary game.
        lines: Independent OCR observations with their original bounding boxes.
        metres: Printed metric span independently transcribed on this screen.
        hint: Approximate visual length used to identify a feature among other map marks.
        label_hint: Optional visual location to focus a second OCR pass on small labels.

    Returns:
        Measured length in original pixels, or None when geometry remains ambiguous.
    """
    ticks = []
    focused = []
    for line in lines:
        centre = complex((line.left + line.right) / 2, (line.top + line.bottom) / 2)
        distance = (
            abs(centre - complex(label_hint.x, label_hint.y))
            if label_hint
            else math.inf
        )
        if not METRIC.search(line.text) and (
            distance < 48 or re.search(r"\d", line.text)
        ):
            focused.append((distance, (line.left, line.top, line.right, line.bottom)))
        for match in METRIC.finditer(line.text):
            value = float(match[1].replace(",", ".")) * (
                1000 if match[2].lower().startswith("k") else 1
            )
            box = (line.left, line.top, line.right, line.bottom)
            ticks.append(
                (value, (line.left + line.right) / 2, (line.top + line.bottom) / 2)
            )
            if not math.isclose(value, metres, abs_tol=0.01):
                continue
            length = ruler_length(image, box, hint)
            if length:
                return length
            # A vertical legend uses the same pixel measurement on transposed axes.
            vertical = ruler_length(
                image.transpose(Image.Transpose.TRANSPOSE),
                (line.top, line.left, line.bottom, line.right),
                hint,
            )
            if vertical:
                return vertical
    spans = []
    for (a, x1, y1), (b, x2, y2) in combinations(ticks, 2):
        if not math.isclose(abs(a - b), metres, abs_tol=0.01):
            continue
        dx, dy = abs(x1 - x2), abs(y1 - y2)
        length = max(dx, dy)
        if min(dx, dy) < 4 and abs(length / hint - 1) < 0.18:
            spans.append(length)
    if spans and max(spans) - min(spans) <= 3:
        return median(spans)
    if label_hint:
        x, y = round(label_hint.x), round(label_hint.y)
        focused.append(
            (
                48.0,
                (
                    max(0, x - 28),
                    max(0, y - 8),
                    min(image.width, x + 29),
                    min(image.height, y + 9),
                ),
            )
        )
    for _, box in sorted(focused)[:12]:
        if not (0 < box[2] - box[0] <= 150 and 0 < box[3] - box[1] <= 32):
            continue
        length = ruler_length(image, box, hint) or ruler_length(
            image.transpose(Image.Transpose.TRANSPOSE),
            (box[1], box[0], box[3], box[2]),
            hint,
        )
        if not length:
            continue
        reading = magnified_label(image, box)
        match = METRIC.fullmatch(reading.strip(" ."))
        if match:
            value = float(match[1].replace(",", ".")) * (
                1000 if match[2].lower().startswith("k") else 1
            )
            if math.isclose(value, metres, abs_tol=0.01):
                return length
    return None


def marker_position(image: Image.Image, guide: MarkerGuide) -> complex | None:
    """Measure a compact icon in the original pixels around an approximate visual observation.

    Args:
        image: Original map frame at its native resolution.
        guide: Approximate marker position and its visible fill colour.

    Returns:
        Centre of the nearest uniquely distinguishable compact component, or None when ambiguous.
    """
    colour = tuple(bytes.fromhex(guide.colour[1:]))
    rgb = image.convert("RGB")
    left, top = max(0, round(guide.x) - 96), max(0, round(guide.y) - 96)
    right, bottom = (
        min(rgb.width, round(guide.x) + 97),
        min(rgb.height, round(guide.y) + 97),
    )
    candidates = {
        (x, y)
        for y in range(top, bottom)
        for x in range(left, right)
        if max(abs(a - b) for a, b in zip(rgb.getpixel((x, y)), colour, strict=True))
        <= 72
    }
    points = []
    while candidates:
        pending = [candidates.pop()]
        connected = []
        while pending:
            x, y = pending.pop()
            connected.append((x, y))
            for point in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if point in candidates:
                    candidates.remove(point)
                    pending.append(point)
        if not 10 <= len(connected) <= 2500:
            continue
        xs, ys = zip(*connected, strict=True)
        if not (3 <= max(xs) - min(xs) <= 60 and 3 <= max(ys) - min(ys) <= 60):
            continue
        if (
            min(xs) == left
            or max(xs) == right - 1
            or min(ys) == top
            or max(ys) == bottom - 1
        ):
            continue
        point = complex((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        points.append((abs(point - complex(guide.x, guide.y)), point))
    points.sort(key=lambda row: row[0])
    if not points or (len(points) > 1 and points[1][0] - points[0][0] < 12):
        return None
    return points[0][1]


def read_map(path: Path) -> MapMeasurement:
    """Locate visible marks, measure their geometry in pixels and read any labelled scale.

    Args:
        path: Private full-size screenshot captured by the room supervisor.

    Returns:
        Raw pixel circles, named anchors and a metric scale if independently readable.

    Raises:
        RuntimeError: The screen is not a recognizable arena map or a reported ring is unreadable.
    """
    guide = locate_rings(path)
    if not guide.is_map:
        raise RuntimeError("The native screen did not show a readable map")
    lines = map_text(path, visible_text(path))
    circles = {}
    ratio = ruler = None
    with Image.open(path) as source:
        for colour in ("blue", "white"):
            hint = getattr(guide, colour)
            if hint is None:
                circles[colour] = None
                continue
            if hint.radius >= 2:
                answer = fit_ring(source, PixelCircle(**hint.model_dump()), colour)
            else:
                # Require actual coloured pixels at the indicated final point.
                x, y = round(hint.x), round(hint.y)
                rgb = source.convert("RGB")
                points = [
                    (i, j)
                    for i in range(max(0, x - 4), min(rgb.width, x + 5))
                    for j in range(max(0, y - 4), min(rgb.height, y + 5))
                    if colour_match(rgb.getpixel((i, j)), colour)
                ]
                answer = (
                    PixelCircle(
                        sum(i for i, _ in points) / len(points),
                        sum(j for _, j in points) / len(points),
                        0,
                    )
                    if points
                    else None
                )
            if answer is None:
                raise RuntimeError(
                    "Could not measure the " + colour + " boundary on its native map"
                )
            circles[colour] = answer
        if guide.ruler_metres and guide.ruler_pixels:
            ruler = measured_scale(
                source, lines, guide.ruler_metres, guide.ruler_pixels, guide.ruler_label
            )
            if ruler:
                ratio = guide.ruler_metres / ruler
    own_labels = [
        line
        for line in lines
        if line.text.strip().casefold()
        in {"you", "you are here", "your position", "your location"}
    ]
    own = None
    if len(own_labels) == 1:
        label = own_labels[0]
        own = complex((label.left + label.right) / 2, (label.top + label.bottom) / 2)
    elif guide.own_marker is not None:
        with Image.open(path) as image:
            own = marker_position(image, guide.own_marker)
    return MapMeasurement(
        circles["blue"], circles["white"], map_labels(lines), ratio, ruler, own
    )
