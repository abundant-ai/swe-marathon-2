"""Check the production manual reader against a complete guide and a missing-evidence control."""

import json
import sys
from pathlib import Path

import logfire

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.judging.manual import read_manual


def calibrate(destination: Path) -> None:
    """Require verbatim supporting evidence from the complete manual and none from empty promises.

    Args:
        destination: New author-side output directory for decisions and their audit trace.
    """
    destination.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.manual_calibration", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    with logfire.span("swem2.pubg-squads.manual_calibration") as span:
        guide = read_manual((ROOT / "solution/project/README.md").read_text())
        absent = read_manual(
            "We plan to build a game. The team intends to write all the launch details, a picture, and the credits later."
        )
        (destination / "summary.json").write_text(
            json.dumps(
                {
                    "trace_id": format(span.context.trace_id, "032x"),
                    "complete": guide,
                    "missing": absent,
                },
                indent=2,
            )
        )
        if not all(guide.values()) or any(absent.values()):
            raise RuntimeError(
                "A documentation readout disagrees with the labelled controls"
            )


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
