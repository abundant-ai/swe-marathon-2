"""Calibrate long-sequence selection against an isolated brief change within a known timeline."""

import io
import json
import sys
from pathlib import Path

import logfire
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.judging.sequence import review_sequence
from verifier.judging.visual import Capture, visual_agent


def calibrate(output: Path) -> None:
    """Test a short-lived signal at a known time in positive and negative sequences.

    Args:
        output: New private directory for page indices and the model's actual judgments.
    """
    output.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.sequence_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 25)
    calls = {}
    judge = visual_agent()
    for case, expected in (("one-green", "demonstrated"), ("all-red", "contradicted")):
        sequence = []
        for i in range(64):
            img = Image.new("RGB", (350, 180), "#1b2834")
            draw = ImageDraw.Draw(img)
            draw.text((20, 15), f"Depot gate    {i / 10:.1f}s", font=font, fill="white")
            draw.ellipse(
                (131, 67, 211, 147),
                fill="#30d060" if case == "one-green" and i == 32 else "#e84040",
            )
            data = io.BytesIO()
            img.save(data, format="PNG")
            sequence.append(Capture("Depot", 100 * i, data.getvalue()))
        with logfire.span("swem2.pubg-squads.sequence_calibration", case=case) as span:
            verdict = review_sequence(
                judge,
                "At exactly 3.2 seconds the depot gate's circular light is green. Use the frame displaying 3.2s to decide. A red light at exactly that time contradicts the claim.",
                tuple(sequence),
                (),
                output / (case + ".json"),
                evidence_type="state",
            )
            calls[case] = {
                "trace_id": format(span.context.trace_id, "032x"),
                "expected": expected,
                "observed": verdict.outcome,
            }
    (output / "summary.json").write_text(json.dumps(calls, indent=2))
    if any(row["expected"] != row["observed"] for row in calls.values()):
        raise RuntimeError("Long-sequence calibration disagreed with the known frames")


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
