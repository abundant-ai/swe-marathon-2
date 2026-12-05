"""Entry point of the verifier: run the evaluation and publish its outcome.

Evidence is written first and the reward last. Any evaluation failure exits
non-zero and leaves no reward file, including one from an earlier attempt.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.contracts import EvaluationError, VerificationContext, VerificationResult

REWARD_FILES = ("reward.txt", "reward.json", "checks.json")


def clear_stale(out: Path) -> None:
    """Remove reward and check files left by an earlier attempt.

    Called before anything else so that a failure in this attempt cannot leave
    an old score behind.

    Args:
        out: Verifier-owned output directory. Created with mode 0700 if missing.
    """
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in REWARD_FILES:
        (out / name).unlink(missing_ok=True)


def write_atomically(path: Path, text: str) -> None:
    """Write a file so that readers see either the old content or the new.

    Args:
        path: Destination file inside the verifier's output directory.
        text: Full content to store.
    """
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    with os.fdopen(handle, "w") as sink:
        sink.write(text)
    os.replace(temporary, path)


def publish(result: VerificationResult, out: Path) -> None:
    """Store the per-criterion outcomes, then the reward.

    Args:
        result: A complete result whose metrics include `reward`.
        out: Verifier-owned output directory, already cleared by `clear_stale`.

    Raises:
        EvaluationError: The result has no reward metric.
    """
    if "reward" not in result.metrics:
        raise EvaluationError("The result has no reward")
    record = {
        "passed": result.passed,
        "checks": [asdict(check) for check in result.checks],
        "metrics": dict(result.metrics),
    }
    write_atomically(out / "checks.json", json.dumps(record, indent=1))
    write_atomically(out / "reward.txt", f"{result.metrics['reward']:.6f}\n")


def verify(context: VerificationContext) -> VerificationResult:
    """Run every registered check and aggregate the results.

    The scripted sessions and the frame judge are not implemented yet, so this
    always raises. It exists so that the entry point, the output handling and
    the scoring can be exercised before the sessions are written.

    Args:
        context: Paths and the time budget of this evaluation.

    Raises:
        EvaluationError: Always, until sessions exist under `context.private`.
    """
    raise EvaluationError(
        f"No sessions are configured under {context.private}; the verifier is not finished"
    )


def main() -> int:
    """Read the context from the environment, evaluate and publish.

    Returns:
        0 after a published reward, 3 after an evaluation failure.
    """
    out = Path(os.environ.get("VERIFIER_OUT", "/logs/verifier"))
    clear_stale(out)
    context = VerificationContext(
        project=Path(
            os.environ.get("SUBMISSION_PROJECT", "/workspace/exports/project")
        ),
        private=Path(os.environ.get("VERIFIER_PRIVATE", "/tests/private")),
        out=out,
        engine=Path(os.environ.get("UE_ROOT", "/opt/unreal")),
        wall_budget_s=float(os.environ.get("VERIFIER_WALL_BUDGET_S", "10800")),
    )
    try:
        publish(verify(context), out)
    except EvaluationError as error:
        write_atomically(out / "evaluation-error.txt", f"{error}\n")
        print(f"evaluation error: {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
