"""Exercise the native zone-clock transition review on labelled two-player capture sequences."""

import json
import sys
from io import BytesIO
from pathlib import Path

import logfire
from PIL import Image, ImageDraw
from visual_controls import road_frame

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.application.zone_session import verify_round_opening
from verifier.judging.visual import visual_agent


def calibrate(output: Path) -> None:
    """Compare a synchronized start with a session whose guest stays in a lobby with a character.

    Args:
        output: Fresh author-only directory for the original frames and model receipts.
    """
    output.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.round_opening", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    judge = visual_agent()
    summary = {}
    for case in ("started", "guest_waiting"):
        root = output / case
        root.mkdir()
        frames = []
        opening = {"actors": ["Birch", "Elm"], "maps": []}
        (root / "zone-origin.json").write_text(json.dumps({"origin_ns": 5_000_000_000}))
        for step, delta in enumerate((-1400, -400, 400, 650)):
            pair = []
            for slot, name in enumerate(opening["actors"]):
                playing = delta > 0 and (case == "started" or slot == 0)
                view = Image.open(BytesIO(road_frame(55 + slot * 40))).convert("RGB")
                draw = ImageDraw.Draw(view)
                if playing:
                    draw.rectangle((0, 0, 559, 37), fill="#1f2a37")
                    draw.text(
                        (8, 8),
                        f"{name}   HP 100     8 alive     2 squads     Hold 1:00",
                        font_size=19,
                        fill="white",
                    )
                else:
                    draw.rectangle((60, 24, 500, 260), fill="#1f2a37")
                    draw.text((84, 50), "SQUAD LOBBY", font_size=32, fill="white")
                    draw.text(
                        (84, 119),
                        f"{name}     Squad {slot + 1}    READY",
                        font_size=22,
                        fill="white",
                    )
                    draw.text(
                        (84, 190),
                        "Waiting for players" if delta > 0 else "Countdown: 1",
                        font_size=21,
                        fill="#fffaac",
                    )
                path = root / f"{name}-{step}.png"
                view.save(path)
                pair.append((5_000_000_000 + delta * 1_000_000, playing, path.name))
                if step == 3:
                    opening["maps"].append(
                        {
                            "world": {
                                "actor": name,
                                "elapsed_ns": delta * 1_000_000,
                                "relative_path": path.name,
                            }
                        }
                    )
            if step < 3:
                frames.append(json.dumps({"views": pair}))
        (root / "zone-opening.jsonl").write_text("\n".join(frames))
        with logfire.span(
            "swem2.pubg-squads.round_opening_calibration", case=case
        ) as span:
            try:
                verify_round_opening(root, judge, opening)
                accepted = True
            except RuntimeError:
                if not (root / "zone-opening-review.json").exists():
                    raise
                accepted = False
            summary[case] = {
                "passed": accepted,
                "expected": case == "started",
                "trace_id": format(span.context.trace_id, "032x"),
            }
    (output / "summary.json").write_text(json.dumps(summary, indent=2))
    if any(row["passed"] != row["expected"] for row in summary.values()):
        raise RuntimeError(
            "The round-clock review disagreed with the known transitions"
        )


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
