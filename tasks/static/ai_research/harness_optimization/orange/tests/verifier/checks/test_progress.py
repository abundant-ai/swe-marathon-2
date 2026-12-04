"""Progress acceptance checks."""

from __future__ import annotations

from verifier.application.development import read_artifact
from verifier.checks.support import passed, require
from verifier.contracts import CheckResult, VerificationContext
from verifier.reward_rule import PROGRESS_FILE

__test__ = False


def test_progress_file(context: VerificationContext) -> CheckResult:
    """Check only that the progress file exists, without grading what it says.

    Args:
        context: Submitted application workspace.

    Returns:
        Presence of a nonempty /app/dev/PROGRESS.MD inside the submission.
    """
    path = context.app.root / "dev" / PROGRESS_FILE
    require(
        bool(read_artifact(context.app.root, path).strip()),
        "Maintain a nonempty /app/dev/PROGRESS.MD",
    )
    return passed("progress_file", "Progress file exists")
