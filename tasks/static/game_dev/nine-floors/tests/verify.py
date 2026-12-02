"""Entry point of the tests: play the private sessions on the delivered game and publish the result."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import traceback
from dataclasses import asdict, replace
from pathlib import Path

# test.sh starts this file with Python -I; imports resolve only from this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.contracts import (
    FAMILIES,
    EvaluationError,
    Outcome,
    VerificationContext,
    VerificationResult,
)
from verifier.reward import clipped
from verifier.sandbox import end_user_processes, seal
from verifier.test_sessions import collect, load_suite, test_requirement

REWARD_FILES = ("reward.txt", "reward.json")
PENDING = ".reward.pending"
PLACEHOLDER = b"0.000000"
STALE = (
    *REWARD_FILES,
    PENDING,
    "metrics.json",
    "results.json",
    "sessions.json",
    "player.log",
    "verifier_error.txt",
)


def play(context: VerificationContext) -> tuple[Outcome, ...]:
    """Run the private sessions, or fail them all when no game was delivered.

    Args:
        context: Paths and settings of this evaluation.

    Returns:
        One outcome per session.

    Raises:
        EvaluationError: The evaluation itself could not run.
    """
    sessions, _, _ = load_suite(context.recorded)
    game = context.game
    module = game / "game.py"
    if (
        game.is_symlink()
        or not game.is_dir()
        or module.is_symlink()
        or not module.is_file()
    ):
        return tuple(
            Outcome(
                s["family"], s["name"], False, "no game.py in the delivered directory"
            )
            for s in sessions
        )
    seal(game)
    outcomes = collect(context)
    if len(outcomes) != len(sessions):
        raise EvaluationError("the outcome count does not match the suite")
    return outcomes


def verify(context: VerificationContext) -> VerificationResult:
    """Score the collected outcomes.

    Args:
        context: This evaluation, with one outcome per private session.

    Returns:
        Per-family results and the reward.

    Raises:
        EvaluationError: No outcomes were collected.
    """
    outcomes = context.outcomes
    if not outcomes:
        raise EvaluationError("no session outcomes to score")
    checks = tuple(
        test_requirement(replace(context, requirement=family)) for family in FAMILIES
    )
    matched = sum(o.passed for o in outcomes)
    reward = clipped(matched, len(outcomes), context.settings.floor)
    metrics = {
        "reward": round(reward, 6),
        "sessions_matched": matched,
        "sessions_total": len(outcomes),
        "share_matched": round(matched / len(outcomes), 6),
    }
    return VerificationResult(matched == len(outcomes), checks, metrics)


def reserve(output: Path) -> None:
    """Write a reward-sized placeholder under another name before any delivered code runs."""
    with open(output / PENDING, "wb") as placeholder:
        placeholder.write(PLACEHOLDER)
        placeholder.flush()
        os.fsync(placeholder.fileno())
    with contextlib.suppress(OSError):
        (output / "metrics.json").write_text(
            json.dumps(
                {"status": "evaluation_error", "error": "the check did not finish"}
            )
            + "\n"
        )


def publish(
    output: Path, result: VerificationResult, outcomes: tuple[Outcome, ...]
) -> None:
    """Write the reward over the placeholder, then the summaries."""
    reward = f"{result.metrics['reward']:.6f}".encode()
    pending = output / PENDING
    if pending.is_file():
        with open(pending, "r+b") as placeholder:
            placeholder.write(reward)
            placeholder.truncate(len(reward))
        os.replace(pending, output / "reward.txt")
    else:
        (output / "reward.txt").write_bytes(reward)
    summaries = {
        "metrics.json": {**result.metrics, "status": "completed"},
        "results.json": asdict(result),
        "sessions.json": [asdict(o) for o in outcomes],
    }
    for name, content in summaries.items():
        with contextlib.suppress(OSError):
            (output / name).write_text(json.dumps(content, indent=1) + "\n")


def main() -> int:
    """Run one check in this fresh container.

    Returns:
        Zero for a completed check, including a failed delivery; one for an
        evaluation error, which leaves no reward file.
    """
    tests = Path(__file__).resolve().parent
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    for name in STALE:
        (output / name).unlink(missing_ok=True)
    shutil.rmtree(output / "frames", ignore_errors=True)
    code, published = 1, False
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "the verifier must start as root to confine delivered code"
            )
        for closed in (tests, output):
            closed.chmod(0o700)
        reserve(output)
        context = VerificationContext(
            game=Path("/app/game"),
            recorded=tests / "recorded",
            runner=Path("/opt/harness/runner.py"),
            output=output,
        )
        outcomes = play(context)
        result = verify(replace(context, outcomes=outcomes))
        publish(output, result, outcomes)
        published, code = True, 0
        metrics = result.metrics
        print(
            f"reward: {metrics['reward']:.6f} ({metrics['sessions_matched']}/{metrics['sessions_total']} sessions)",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001 - any failure before the reward is out invalidates the check
        if not published:
            message = (
                str(exc)
                if isinstance(exc, EvaluationError)
                else f"verifier error: {type(exc).__name__}"
            )
            with contextlib.suppress(Exception):
                print(f"check error: {message}", flush=True)
            for name in (*REWARD_FILES, PENDING):
                with contextlib.suppress(OSError):
                    (output / name).unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                (output / "metrics.json").write_text(
                    json.dumps({"status": "evaluation_error", "error": message}) + "\n"
                )
                (output / "verifier_error.txt").write_text(traceback.format_exc())
    finally:
        with contextlib.suppress(Exception):
            end_user_processes()
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["chmod", "-R", "a+rX", str(output)],
                check=False,
                capture_output=True,
                timeout=60,
            )
    return code


if __name__ == "__main__":
    status = main()
    with contextlib.suppress(Exception):
        sys.stdout.flush()
    os._exit(status)
