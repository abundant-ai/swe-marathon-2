"""Check native-clock review against five phases and a single stale client on the last shrink."""

import hashlib
import json
import sys
from pathlib import Path

import logfire
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.application.zone_session import check_zone_hud
from verifier.application.zone_watch import CHECKPOINTS
from verifier.judging.visual import visual_agent
from verifier.scoring import CheckResult


def calibrate(output: Path) -> None:
    """Render two HUD timelines with independent expected results and retain their actual traces.

    Args:
        output: New author-only directory for original images and judgments.
    """
    output.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.zone_clock_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 35)
    judge = visual_agent()
    cases = {}
    for case, expected in (("synchronized", "passed"), ("stale", "failed")):
        room = output / case
        room.mkdir()
        records = []
        for i, t in enumerate(CHECKPOINTS):
            maps = []
            if i < 30 and i % 6 in (1, 4):
                phase = i // 6 + 1
                for seat in ("West", "East"):
                    state = "Holding" if i % 6 == 1 else "Shrinking"
                    left = 30 if i % 6 == 1 else 15
                    if (
                        case == "stale"
                        and phase == 5
                        and seat == "East"
                        and state == "Shrinking"
                    ):
                        state, left = "Holding", 58
                    img = Image.new("RGB", (640, 185), "#1c2832")
                    draw = ImageDraw.Draw(img)
                    draw.text((18, 12), seat + " player", font=font, fill="#a9cee6")
                    draw.text(
                        (18, 85),
                        f"{state}    0:{left:02}",
                        font=font,
                        fill="white",
                    )
                    path = room / f"hud-{i}-{seat}.png"
                    img.save(path)
                    maps.append(
                        {
                            "world": {
                                "relative_path": path.name,
                                "elapsed_ns": int(t * 1e9),
                                "actor": seat,
                                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            }
                        }
                    )
            records.append({"maps": maps})
        (room / "zone-samples.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records)
        )
        with logfire.span(
            "swem2.pubg-squads.zone_clock_calibration", case=case
        ) as span:
            proof = check_zone_hud(
                room,
                judge,
                CheckResult(
                    "zone.schedule", "passed", "Known reference timing", ("clock",)
                ),
            )
            cases[case] = {
                "expected": expected,
                "observed": proof.status,
                "trace_id": format(span.context.trace_id, "032x"),
            }
    (output / "summary.json").write_text(json.dumps(cases, indent=2))
    if not all(r["observed"] == r["expected"] for r in cases.values()):
        raise RuntimeError("HUD clock decisions disagreed with the independent labels")


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
