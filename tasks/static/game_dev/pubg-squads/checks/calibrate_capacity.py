"""Calibrate the actual full-room notice reviewer on unambiguous and uncertain join outcomes."""

import json
import sys
from pathlib import Path

import logfire
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.judging.roster import read_admission


def calibrate(output: Path) -> None:
    """Draw independent join outcomes and compare the review with their known meanings.

    Args:
        output: Fresh author-only calibration directory for captures and model receipts.
    """
    output.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.capacity_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 27)
    cases = {
        "occupied": (
            "Every place in Orchard is taken. Try another room.",
            "room_full",
        ),
        "timeout": ("Connection to Orchard timed out. Try again.", "unclear"),
        "squad": (
            "Welcome to Orchard. Squad 1 is full. Pick another squad.",
            "wrong_room_result",
        ),
        "joined": (
            "You joined Orchard. Your squadmates are Ember, Cora and Birch.",
            "admitted",
        ),
        "directory": (
            "Select a room:   Harbor (full)   /   Orchard (open)",
            "unclear",
        ),
    }
    results = {}
    for label, (message, expected) in cases.items():
        image = Image.new("RGB", (960, 300), "#202730")
        draw = ImageDraw.Draw(image)
        draw.text((36, 40), "Squad lobby", font=font, fill="#ffda91")
        draw.text((36, 145), message, font=font, fill="white")
        path = output / (label + ".png")
        image.save(path)
        with logfire.span("swem2.pubg-squads.capacity_calibration", case=label) as span:
            verdict = read_admission(path, output / (label + ".json"))
            results[label] = {
                "expected": expected,
                "observed": verdict.state,
                "matched": verdict.state == expected
                or (
                    expected == "wrong_room_result"
                    and verdict.state in {"squad_only", "admitted"}
                ),
                "trace_id": format(span.context.trace_id, "032x"),
            }
    (output / "summary.json").write_text(json.dumps(results, indent=2))
    if any(not row["matched"] for row in results.values()):
        raise RuntimeError("The notice reader disagreed with an independent control")


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
