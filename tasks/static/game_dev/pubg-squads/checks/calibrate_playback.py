"""Check the deployed visual judge on genuinely synchronized, independently operated recordings."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import logfire

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.judging.visual import Capture, judge_visual, visual_agent


def calibrate(directory: Path, output: Path) -> None:
    """Review marked times from the real two-window recording with three known outcomes.

    Args:
        directory: Author-only decoded frames and their measured timestamps for the paired desktop control.
        output: New, private calibration evidence directory for the current judge specification.
    """
    output.mkdir(parents=True, exist_ok=True)
    rows = json.loads((directory / "index.json").read_text())
    shots = []
    for at in (0, 2700, 4050):
        for name in ("recording-track0", "recording-track1"):
            r = min(
                (r for r in rows if r["actor"] == name), key=lambda r: abs(r["ms"] - at)
            )
            shots.append(Capture(name, r["ms"], (directory / r["path"]).read_bytes()))
    cases = (
        (
            "separate",
            "At the middle pair of frames the first track has changed label and the second still shows its original label. In the last pair both tracks show the changed label.",
            shots,
            "demonstrated",
        ),
        (
            "together",
            "At the middle pair of frames both tracks already show the changed label.",
            shots,
            "contradicted",
        ),
        (
            "one-time",
            "The two labels changed one after the other across this recording.",
            shots[-2:],
            "insufficient",
        ),
    )
    logfire.configure(
        service_name="swem2.pubg-squads.playback_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    observed = {}
    with logfire.span("swem2.pubg-squads.playback_calibration") as span:
        agent = visual_agent()
        for key, criterion, frames, expected in cases:
            result = judge_visual(
                agent, criterion, tuple(frames), (), output / (key + ".json")
            )
            observed[key] = {"expected": expected, "actual": result.outcome}
        manifest = {
            "trace_id": format(span.context.trace_id, "032x"),
            "cases": observed,
        }
        (output / "summary.json").write_text(json.dumps(manifest, indent=2))
    if any(d["expected"] != d["actual"] for d in observed.values()):
        raise RuntimeError(
            "One or more playback labels disagreed with the recorded control"
        )


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]), Path(sys.argv[2]))
