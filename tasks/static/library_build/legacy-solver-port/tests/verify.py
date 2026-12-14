"""Harbor entry point for the released PM7 workflows."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_core
from corpus import load_release
from test_accuracy import VerificationContext, VerificationResult, test_accuracy


def verify(context: VerificationContext) -> VerificationResult:
    """Clear stale output and publish a reward only after a complete evaluation.

    The manifest registers the required workflow IDs and both job counts.
    Run the jobs once under a single shared clock, then evaluate each area's
    measurements independently and reconcile all outcomes before returning.

    Args:
        context: Paths and time budget supplied by the trusted image.

    Returns:
        The results of the full accuracy suite.

    Raises:
        BaseException: Evaluation errors propagate after removing reward files.
    """
    output = context.output
    details = output.with_name(output.stem + "_details.json")
    output.unlink(missing_ok=True)
    details.unlink(missing_ok=True)
    try:
        areas = load_release(context.manifest, context.private)
        metrics = verify_core.main(
            [
                "--areas",
                ",".join(str(a.id) for a in areas),
                "--expected-visible",
                ",".join(str(a.visible) for a in areas),
                "--expected-hidden",
                ",".join(str(a.hidden) for a in areas),
                "--solver",
                str(context.solver),
                "--refs",
                str(context.private),
                "--out",
                str(output),
                "--reward-mode",
                "area",
                "--time-budget",
                str(context.budget_seconds),
            ]
        )
        steps = json.loads(details.read_bytes())["steps"]
        if set(steps) != {str(a.id) for a in areas}:
            raise ValueError("Measured workflows differ from the release registry")
        checks = tuple(
            test_accuracy(context._replace(area=a, evidence=steps[str(a.id)]))
            for a in areas
        )
        complete = sum(check.status == "passed" for check in checks)
        if metrics["reward"] != complete / len(areas):
            raise ValueError("Area checks disagree with the reported reward")
        return VerificationResult(complete == len(areas), checks, metrics)
    except BaseException:
        output.unlink(missing_ok=True)
        details.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    verify(
        VerificationContext(
            solver=Path("/workspace/solver"),
            private=Path("/tests/private"),
            manifest=Path("/tests/release.json"),
            output=Path("/logs/verifier/reward.json"),
            budget_seconds=34_000,
        )
    )
