"""Calibrate the input pilot on two true native controls in an offline container."""

import json
import subprocess
import sys
import time
from pathlib import Path

import logfire

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from verifier.judging.pilot import pilot_agent, plan_moves


def calibrate(directory: Path) -> None:
    """Request a click from real desktop captures and check its actual effect on both seats.

    Args:
        directory: Fresh private directory for captures, requested actions and audit.
    """
    directory = directory.resolve()
    directory.mkdir(parents=True)
    logfire.configure(
        service_name="swem2.pubg-squads.native_input", send_to_logfire=True
    )
    logfire.instrument_pydantic_ai(include_binary_content=False)
    with subprocess.Popen(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{ROOT}/tests:/task/tests:ro",
            "-v",
            f"{ROOT}/checks:/task/checks:ro",
            "-v",
            f"{directory}:/capture",
            "-e",
            "PYTHONPATH=/task/tests",
            "pubg-squads-capture-controls:local",
            "python",
            "-B",
            "/task/checks/pilot_scene.py",
            "/capture",
        ]
    ) as fixture:
        until = time.monotonic() + 20
        while (
            not (directory / "ready").exists()
            and time.monotonic() < until
            and fixture.poll() is None
        ):
            time.sleep(0.1)
        with logfire.span("swem2.pubg-squads.pilot_calibration") as span:
            output = plan_moves(
                pilot_agent(),
                "Click the Ready button once on seat 0. Leave seat 1 alone.",
                {i: directory / f"before-{i}.png" for i in range(2)},
                [],
                {0: "SeatA", 1: "SeatB"},
            )
            tmp = directory / "moves.tmp"
            tmp.write_text(json.dumps([a.model_dump() for a in output.actions]))
            tmp.replace(directory / "moves.json")
            if fixture.wait(timeout=18):
                raise RuntimeError("Live click calibration failed")
            (directory / "summary.json").write_text(
                json.dumps(
                    {"passed": True, "trace_id": format(span.context.trace_id, "032x")},
                    indent=2,
                )
            )


if __name__ == "__main__":
    calibrate(Path(sys.argv[1]))
