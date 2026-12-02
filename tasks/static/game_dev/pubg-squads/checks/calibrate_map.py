"""Calibrate map-location guidance and pixel reconstruction against independent screen geometry."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

import logfire
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.application.circles import PixelCircle, fit_ring
from verifier.application.map_measurement import marker_position
from verifier.judging.map_view import locate_rings


def calibrate(destination: Path) -> None:
    """Check that the model locates the real drawn UI and pixels recover both radii.

    Args:
        destination: Fresh author-only directory for a labelled map, its control and trace.
    """
    destination.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.map_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    scene = Image.new("RGB", (1280, 720), (26, 34, 39))
    draw = ImageDraw.Draw(scene)
    draw.rectangle((280, 20, 1000, 694), fill=(81, 94, 76))
    blue, white = PixelCircle(620, 351, 249), PixelCircle(657, 331, 136)
    for c, colour in ((blue, (57, 153, 246)), (white, (242, 242, 236))):
        draw.ellipse(
            (c.x - c.radius, c.y - c.radius, c.x + c.radius, c.y + c.radius),
            outline=colour,
            width=3,
        )
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 21)
    for where, name in (
        ((507, 365), "Farm"),
        ((715, 301), "Depot"),
        ((651, 403), "Ridge"),
    ):
        draw.text(where, name, font=font, fill="white")
    draw.line((315, 648, 395, 648), width=3, fill="white")
    draw.text((317, 609), "100 m", font=font, fill="white")
    map_path = destination / "map.png"
    draw.polygon(((768, 433), (755, 464), (768, 457), (781, 464)), fill="#ffbf38")
    draw.polygon(((46, 535), (35, 560), (46, 554), (57, 560)), fill="#ffbf38")
    draw.text((70, 535), "Local navigator", fill="#ffbf38", font=font)
    draw.ellipse((645, 390, 655, 400), fill="#47d286")
    scene.save(map_path)
    menu_path = destination / "menu.png"
    menu = Image.new("RGB", scene.size, "#162127")
    ImageDraw.Draw(menu).text((550, 322), "Join game", font=font, fill="white")
    menu.save(menu_path)
    with logfire.span("swem2.pubg-squads.map_calibration") as span:
        guide = locate_rings(map_path)
        missing = locate_rings(menu_path)
        marker = (
            marker_position(scene, guide.own_marker)
            if guide.own_marker is not None
            else None
        )
        if marker is None or abs(marker - complex(768, 449)) > 4:
            raise RuntimeError(
                f"Map reader did not ground the local arrow in its original pixels: {marker}"
            )
        if missing.own_marker is not None:
            raise RuntimeError("A non-map control was assigned a player marker")
        if not guide.is_map or not guide.blue or not guide.white or missing.is_map:
            raise RuntimeError("Map reader confused a live map with a menu")
        (destination / "raw.json").write_text(json.dumps(guide.model_dump(), indent=2))
        rows = []
        for desc, colour, true in (
            (guide.blue, "blue", blue),
            (guide.white, "white", white),
        ):
            circle = fit_ring(scene, PixelCircle(**desc.model_dump()), colour)
            if circle is None or any(
                abs(getattr(circle, f) - getattr(true, f)) > 2
                for f in ("x", "y", "radius")
            ):
                raise RuntimeError(
                    "Pixel fitting failed for an independently labelled ring"
                )
            rows.append(asdict(circle))
        (destination / "summary.json").write_text(
            json.dumps(
                {
                    "trace_id": format(span.context.trace_id, "032x"),
                    "guide": guide.model_dump(),
                    "fitted": rows,
                    "measured_marker": [marker.real, marker.imag],
                    "negative": missing.model_dump(),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
