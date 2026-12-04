"""Harbor entry point. Only the verifier-owned supervisor publishes scores."""

from __future__ import annotations

import fcntl
import json
import os
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

# Isolated Python ignores both PYTHONPATH and the script directory.
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

from verifier.context import VerificationContext
from verifier.delivery import RejectedSubmission, inspect_project
from verifier.evidence_export import export_evidence
from verifier.scoring import CheckResult, Group, grade, load_rubric, unplayable


@dataclass(frozen=True)
class VerificationResult:
    """Complete fixed-denominator observations and their derived reward."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


def verify(context: VerificationContext) -> VerificationResult:
    """Inspect the transfer, then evaluate a freshly built game in a private session.

    Args:
        context: Locations supplied by the trusted runner, never by the game.

    Returns:
        A score and all supporting checks for a successfully evaluated submission.

    Raises:
        RuntimeError: Transfer, trusted infrastructure, or evidence acquisition failed.
            No terminal reward should be published in that case.
    """
    groups: tuple[Group, ...] = load_rubric(TESTS / "rubric.json")
    try:
        inspect_project(context.project)
    except RejectedSubmission as exc:
        checks = unplayable(groups, str(exc))
    else:
        from verifier.playtest import run_sessions

        checks = run_sessions(context.project, context.output, groups)
    score = grade(groups, checks, evidence_root=context.output)
    return VerificationResult(score == 1, checks, {"reward": float(score)})


def main() -> None:
    """Publish evidence first and the reward last, using atomic replacement.

    The trusted entry point always clears terminal files from earlier attempts.
    Infrastructure exceptions propagate to Harbor and leave no valid grade.
    """
    out = Path("/logs/verifier")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    publish(Path("/app/pubg"), out)


def publish(project: Path, out: Path) -> None:
    """Publish each attempt's reports and cited evidence before its terminal reward.

    Args:
        project: Fixed, quiescent game transfer.
        out: Verifier-owned Harbor logs directory. Concurrent invocations are serialized.
    """
    with (out / ".verification.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name in ("reward.txt", "reward.json", "checks.json"):
            (out / name).unlink(missing_ok=True)
        attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=out))
        with tempfile.TemporaryDirectory(
            prefix="squad-evidence-", dir="/var/tmp"
        ) as temporary:
            scratch = Path(temporary)
            required: set[str] = set()
            try:
                result = verify(VerificationContext(project, scratch))
                required.update(
                    name for check in result.checks for name in check.evidence
                )
            finally:
                export_evidence(scratch, attempt, required)
        content = (
            json.dumps(
                {**asdict(result), "evidence_root": attempt.name},
                indent=2,
                allow_nan=False,
            )
            + "\n"
        )
        (attempt / "checks.json").write_text(content)
        (attempt / "publish-report").write_text(content)
        os.replace(attempt / "publish-report", out / "checks.json")
        reward = attempt / "publish-reward"
        reward.write_text(f"{result.metrics['reward']:.12g}\n")
        os.replace(reward, out / "reward.txt")


if __name__ == "__main__":
    main()
