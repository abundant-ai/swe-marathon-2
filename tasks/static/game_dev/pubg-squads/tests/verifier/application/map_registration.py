"""Compare map positions across independently captured views of the same labelled arena."""

from __future__ import annotations

import math
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from PIL import Image
from verifier.application.circles import PixelCircle
from verifier.application.desktop import TextLine, visible_text


@dataclass(frozen=True)
class MapRegistration:
    """A uniform zoom, rotation and translation between two game maps."""

    factor: complex
    offset: complex
    error_pixels: float

    def circle(self, source: PixelCircle) -> PixelCircle:
        """Express a measured circle in the second screenshot's coordinate frame.

        Args:
            source: Position and radius measured in the first screenshot.

        Returns:
            The same game location and radius in pixels of the second screenshot.
        """
        point = self.factor * complex(source.x, source.y) + self.offset
        return PixelCircle(point.real, point.imag, abs(self.factor) * source.radius)


def map_labels(lines: tuple[TextLine, ...]) -> dict[str, complex]:
    """Read the centres of the three named landmarks independently of either circle.

    Args:
        lines: OCR text and pixel bounds from the live map.

    Returns:
        Pixel locations for unambiguous labels present in this frame.
    """
    points = {}
    for label in ("farm", "depot", "ridge"):
        matches = [line for line in lines if line.text.strip().casefold() == label]
        if len(matches) == 1:
            line = matches[0]
            points[label] = complex(
                (line.left + line.right) / 2, (line.top + line.bottom) / 2
            )
    return points


def map_text(image: Path, lines: tuple[TextLine, ...]) -> tuple[TextLine, ...]:
    """Recognize labels and map scales on native menus with dark or light artwork.

    Args:
        image: Original supervisor-captured map.
        lines: Already recognized text on the unmodified native screen.

    Returns:
        Measured words and bounds in original pixels, deduplicated across OCR passes.
    """
    recognized = list(lines)
    with Image.open(image) as original, tempfile.TemporaryDirectory() as temporary:
        gray = original.convert("L")
        out = Path(temporary) / "map-text.png"
        for table in (
            [0 if v > 150 else 255 for v in range(256)],
            [0 if v < 90 else 255 for v in range(256)],
        ):
            gray.point(table).resize((gray.width * 2, gray.height * 2)).save(out)
            for line in visible_text(out):
                scaled = TextLine(
                    line.text,
                    round(line.left / 2),
                    round(line.top / 2),
                    round(line.right / 2),
                    round(line.bottom / 2),
                )
                if not any(
                    old.text.strip().casefold() == scaled.text.strip().casefold()
                    and abs(old.left - scaled.left) <= 5
                    and abs(old.top - scaled.top) <= 5
                    for old in recognized
                ):
                    recognized.append(scaled)
    return tuple(recognized)


def register_maps(
    source: Mapping[str, complex], target: Mapping[str, complex]
) -> MapRegistration:
    """Align map pixels using named places independently of zone position or schedule.

    Args:
        source: Landmark pixel centres on the earlier screen.
        target: Landmark pixel centres on the later screen.

    Returns:
        The best-fitting similarity transform with the worst landmark residual.

    Raises:
        ValueError: Landmarks are missing, poorly separated or inconsistent.
    """
    names = sorted(source.keys() & target.keys())
    if (
        len(names) < 3
        or max(abs(source[a] - source[b]) for a, b in combinations(names, 2)) < 30
    ):
        raise ValueError(
            "Three distinct readable arena landmarks are needed to align the maps"
        )
    a = sum(source[k] for k in names) / len(names)
    b = sum(target[k] for k in names) / len(names)
    spread = sum(abs(source[k] - a) ** 2 for k in names)
    factor = sum((source[k] - a).conjugate() * (target[k] - b) for k in names) / spread
    offset = b - factor * a
    residual = max(abs(factor * source[k] + offset - target[k]) for k in names)
    if (
        not all(math.isfinite(v) for v in (abs(factor), abs(offset), residual))
        or abs(factor) == 0
        or residual > 4
    ):
        raise ValueError(
            "Map landmark positions do not agree on a single map transform"
        )
    return MapRegistration(factor, offset, residual)
