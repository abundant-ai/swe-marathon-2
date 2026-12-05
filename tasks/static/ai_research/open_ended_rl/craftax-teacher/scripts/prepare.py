"""Stage the runtime inputs both images need. Author-side tooling; never shipped.

From the repository root:
    uv run --frozen python tasks/static/ai_research/open_ended_rl/craftax-teacher/scripts/prepare.py

It copies the fixed package into each image's build context, writes the
private seeds, checks that reference scores exist, and builds the upload
bundle under dist/.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
BUNDLE = TASK / "dist" / "swe-m2-airesearch-openended-craftax-teacher"
# Private settings of an evaluation: eight learners, their seeds, and the
# fixed real-game worlds every learner is scored on.
SEEDS = {
    "train_seeds": [91001, 91002, 91003, 91004, 91005, 91006, 91007, 91008],
    # Sixteen other seeds, used only when the reference teacher is measured.
    "calibration_seeds": list(range(92001, 92017)),
    "worlds_seed": 101,
    "eval_worlds": 20,
    "eval_attempts": 20,
    "eval_steps": 10000,
    "total_steps": 1e9,
}
# Packages only the checks need: they encode the episode film.
FILM_PACKAGES = ("imageio==2.38.2", "imageio-ffmpeg==0.8.2")
# Words that must not appear in anything the solver can read.
FORBIDDEN = (
    "verifier", "reference", "grading", "Dreaming in Code", "dicode",
    "gpt-", "openai", "claude", "haiku", "anthropic", "relace",
    "evaluat", "holdout", "held-out", "held out", "test set", "test world",
)  # fmt: skip


def stage_package(target: Path) -> None:
    """Copy the fixed package into an image's build context.

    Args:
        target: Folder that receives a fresh copy of common/craftax_teacher.
    """
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(
        TASK / "common" / "craftax_teacher",
        target,
        ignore=shutil.ignore_patterns("__pycache__"),
    )


def solver_visible_problems() -> list[str]:
    """Scan what the solver can read for grading vocabulary.

    Returns:
        One "file: word" entry per forbidden word found in the brief or in
        the staged package; empty when the readable tree is clean.
    """
    found = []
    readable = [
        TASK / "instruction.md",
        *sorted((TASK / "common" / "craftax_teacher").glob("*.py")),
    ]
    for path in readable:
        text = path.read_text().lower()
        found += [f"{path.name}: {word}" for word in FORBIDDEN if word.lower() in text]
    return found


def main() -> None:
    """Stage both images, check the readable tree, and build the bundle.

    With --calibration the bundle's verifier measures the learners it trains
    and publishes no reward. That is how the reference teacher's scores are
    produced: run the oracle on such a bundle, then copy the scores from its
    calibration.json into tests/private/reference.json.
    """
    calibration = "--calibration" in sys.argv[1:]
    problems = solver_visible_problems()
    if problems:
        raise SystemExit(
            "Solver-visible files mention grading terms: " + ", ".join(problems)
        )
    stage_package(TASK / "environment" / "data" / "craftax_teacher")
    private = TASK / "tests" / "private"
    stage_package(private / "craftax_teacher")
    shared = (TASK / "environment" / "requirements.txt").read_text()
    # The film packages are listed once, whether or not the shared list has them.
    film = [package for package in FILM_PACKAGES if package not in shared.split()]
    (private / "requirements.txt").write_text(
        "\n".join([shared.rstrip("\n"), *film]) + "\n"
    )
    (private / "seeds.json").write_text(json.dumps(SEEDS, indent=2))
    reference = private / "reference.json"
    if not reference.exists():
        reference.write_text(
            json.dumps({"scores": [], "status": "pending calibration"}, indent=2)
        )
    shutil.rmtree(BUNDLE, ignore_errors=True)
    BUNDLE.mkdir(parents=True)
    for name in ("task.toml", "instruction.md"):
        shutil.copyfile(TASK / name, BUNDLE / name)
    ignore = shutil.ignore_patterns("__pycache__", ".gitignore")
    for name in ("environment", "tests", "solution"):
        shutil.copytree(TASK / name, BUNDLE / name, ignore=ignore)
    if calibration:
        config = BUNDLE / "task.toml"
        marked = config.read_text().replace(
            "[verifier.env]\n", '[verifier.env]\nTEACHER_CALIBRATION = "1"\n'
        )
        config.write_text(marked)
    scores = json.loads(reference.read_text())["scores"]
    print(f"bundle: {BUNDLE}")
    print(
        f"reference scores: {len(scores)} ({'ready' if scores else 'PENDING CALIBRATION'})"
    )
    print(f"calibration bundle: {calibration}")


if __name__ == "__main__":
    main()
