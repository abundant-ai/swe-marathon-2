"""Rehearse the real verifier image on 2 x RTX PRO 6000 on Modal. Author-side tooling.

Builds the verifier image from the packaged bundle, places the reference
teacher at /app/teacher, and runs /tests/verify.py as root with a short
training budget. No model credential is given, so generate falls back to its
rule; this checks the image, the worker user, both GPUs and the scoring path.

From the repository root, after scripts/prepare.py:
    MODAL_ENVIRONMENT=testing uv run --frozen modal run <this file>
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import modal

TASK = Path(__file__).resolve().parents[1]
BUNDLE = TASK / "dist" / "swe-m2-airesearch-openended-craftax-teacher"
app = modal.App("craftax-teacher-verifier-rehearsal")
image = modal.Image.from_dockerfile(
    BUNDLE / "tests" / "Dockerfile", context_dir=BUNDLE / "tests"
).add_local_dir(TASK / "solution" / "teacher", "/app/teacher", copy=True)


@app.function(image=image, gpu="RTX-PRO-6000:2", cpu=16, memory=98304, timeout=3 * 3600)
def rehearse(steps: float, calibration: bool) -> dict:
    """Run the verifier once and return what it wrote.

    Args:
        steps: Training steps per learner.
        calibration: True to record scores without publishing a reward.

    Returns:
        The exit status, the tail of the output, every JSON file the verifier
        left in /logs/verifier, and the bytes of the episode film.
    """
    environment = {
        **os.environ,
        "TEACHER_TOTAL_STEPS": str(steps),
        "TEACHER_BLOCK_WINDOWS": "1",
        "TEACHER_LEARNERS": "2",
        "TEACHER_CALIBRATION": "1" if calibration else "0",
    }
    done = subprocess.run(
        ["bash", "/tests/test.sh"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    files = {}
    for path in sorted(Path("/logs/verifier").glob("*")):
        if path.suffix == ".json":
            files[path.name] = json.loads(path.read_text())
        elif path.suffix == ".log":
            files[path.name] = path.read_text()[-3000:]
    film = Path("/logs/verifier/episode.mp4")
    return {
        "exit": done.returncode,
        "stderr": done.stderr[-3000:],
        "files": files,
        "film": film.read_bytes() if film.is_file() else b"",
    }


@app.local_entrypoint()
def main(steps: float = 1.7e7, calibration: bool = True) -> None:
    """Run the rehearsal remotely and save its result under experiment/."""
    result = rehearse.remote(steps, calibration)
    film = result.pop("film")
    if film:
        (TASK / "experiment" / "verifier_rehearsal_episode.mp4").write_bytes(film)
    result["film_bytes"] = len(film)
    out = TASK / "experiment" / "verifier_rehearsal_pixels.json"
    out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2)[:6000])
