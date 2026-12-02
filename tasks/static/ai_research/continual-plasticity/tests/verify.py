"""Entry point of the grader.

``test.sh`` starts this file as root with ``python -I``. It builds the
production context, runs ``verifier.runner.verify`` and writes the report and
the reward. A submission that fails is a completed evaluation with exit
status zero: reward zero for a missing or oversized package, and for a seed
the learner failed a zero for that seed in the mean. A fault on the trusted side is an evaluation error: no
reward file, non-zero exit status.
"""

from __future__ import annotations

import subprocess
import sys
import traceback
from pathlib import Path

# test.sh starts this file with Python -I; imports resolve only from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier import isolation
from verifier.contracts import EvaluationError, Isolation, VerificationContext
from verifier.reporting import remove_rewards, write_outputs
from verifier.runner import verify

TESTS_DIR = Path("/tests")
OUTPUT_DIR = Path("/logs/verifier")
LEARNER_BASE_UID = 2001
LEARNER_ACCOUNTS = 8
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/dev/mqueue", "/run/lock")


def production_context() -> VerificationContext:
    """Build the context for a run inside the grader image.

    Returns:
        Paths of the grader image, with privilege dropping, directory
        closing and the preflight all enabled.
    """
    return VerificationContext(
        app_dir=Path("/app"),
        private_dir=TESTS_DIR / "private",
        harness_dir=Path("/opt/harness"),
        output_dir=OUTPUT_DIR,
        work_dir=Path("/work"),
        python=Path(sys.executable),
        isolation=Isolation(
            drop_privileges=True,
            base_uid=LEARNER_BASE_UID,
            accounts=LEARNER_ACCOUNTS,
            sealed_dirs=(TESTS_DIR, Path("/app"), OUTPUT_DIR),
            shared_dirs=tuple(Path(path) for path in SHARED_DIRS),
        ),
        preflight=True,
    )


def _sweep_learner_users(context: VerificationContext) -> None:
    """Stop every process of every learner user, ignoring failures.

    Last-resort cleanup at the end of an evaluation, whatever its outcome.

    Args:
        context: Supplies the uids in use and the interpreter.
    """
    if not context.isolation.drop_privileges:
        return
    for index in range(context.isolation.accounts):
        try:
            isolation.kill_owned_processes(
                context.isolation.base_uid + index, context.python
            )
        except EvaluationError:
            pass


def _without_reward(output: Path) -> None:
    """Remove every reward file, reporting but never raising a failure.

    Args:
        output: The output directory.
    """
    try:
        remove_rewards(output)
    except Exception:  # noqa: BLE001 - called on the error path, which must finish
        print(
            f"a reward file could not be removed: {traceback.format_exc()[-2000:]}",
            file=sys.stderr,
        )


def _write_minimal_report(output: Path, message: str) -> None:
    """Write a report holding only the evaluation error, ignoring failures.

    Used when the full report cannot be built from a partly filled context.

    Args:
        output: The output directory.
        message: Diagnostic text of the evaluation error.
    """
    try:
        write_outputs(output, None, None, message)
    except Exception:  # noqa: BLE001 - nothing more can be reported
        print("no error report could be written", file=sys.stderr)


def run(context: VerificationContext) -> int:
    """Evaluate one delivery and publish the outcome.

    Called by :func:`main` with the production context and by the author
    checks with a context pointing at temporary directories.

    Args:
        context: Trusted paths and settings.

    Returns:
        Zero when the evaluation completed, including for a failing
        submission, with ``report.json`` and ``reward.json`` written. One on
        an evaluation error, with ``report.json`` only and no reward file.
    """
    output = context.output_dir
    code = 1
    try:
        output.mkdir(parents=True, exist_ok=True)
        remove_rewards(output)
        (output / "report.json").unlink(missing_ok=True)
        result = verify(context)
        write_outputs(output, context, result, None)
        code = 0
    except Exception as error:  # noqa: BLE001 - any trusted-side fault withholds the reward
        message = (
            str(error)
            if isinstance(error, EvaluationError)
            else f"internal error: {traceback.format_exc()[-4000:]}"
        )
        print(f"evaluation error: {message}", file=sys.stderr)
        # The reward goes first, so that nothing below can leave one behind.
        _without_reward(output)
        try:
            write_outputs(output, context, None, message)
        except Exception:  # noqa: BLE001 - a failing report must not hide the error above
            print(
                f"the error report could not be written: {traceback.format_exc()[-2000:]}",
                file=sys.stderr,
            )
            _write_minimal_report(output, message)
        _without_reward(output)
    finally:
        _sweep_learner_users(context)
        if context.isolation.drop_privileges:
            # Learner processes are gone; let the trial runner collect the logs.
            subprocess.run(["chmod", "-R", "a+rX", str(output)], check=False)
    return code


def main() -> int:
    """Run the grader with the image's fixed paths.

    Returns:
        The exit status from :func:`run`.
    """
    return run(production_context())


if __name__ == "__main__":
    raise SystemExit(main())
