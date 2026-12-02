"""Create a fresh game build and require live evidence before publishing a grade."""

from pathlib import Path

from verifier.application.build import cooked_game
from verifier.scoring import CheckResult, Group, unplayable


def run_sessions(
    project: Path, output: Path, groups: tuple[Group, ...]
) -> tuple[CheckResult, ...]:
    """Build an isolated source transfer and return the measured session outcomes.

    Args:
        project: Quiescent source transfer that passed containment checks.
        output: Fresh private evidence directory for this verifier run.
        groups: Fixed rubric used to report failed prerequisites.

    Returns:
        One trusted result per criterion when the evaluation completes.

    Raises:
        RuntimeError: The game or infrastructure could not yet be fully evaluated.
    """
    with cooked_game(project, output) as build:
        if build.code:
            return unplayable(
                groups,
                f"Submitted build.sh exited {build.code}. See {build.transcript.name}.",
            )
        from verifier.application.multiplayer import evaluate

        return evaluate(build, project, output, groups)
