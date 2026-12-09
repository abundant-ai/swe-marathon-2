"""Harbor verifier entry point; only this trusted process publishes rewards."""

from __future__ import annotations

import dataclasses
import json
import os
import pwd
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import torch
from verifier.contracts import (
    CheckResult,
    EvaluationError,
    VerificationContext,
    VerificationResult,
)
from verifier.judging.review import KEY_VARIABLE
from verifier.registry import REGISTRY
from verifier.runner import forget_executed
from verifier.scoring import final_reward

WORKER_USER = "learner"
READER_USER = "reader"
# The reward is 0 unless every one of these requirements passes.
GATE = ("interface", "resume", "no_storage", "source_review")


def write_json(path: Path, data: Any) -> None:
    """Write JSON to a file through a temporary name, so a reader never sees half of it."""
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True))
    temporary.replace(path)


def default_context() -> VerificationContext:
    """Build the context for a run inside the verifier image.

    Returns:
        Paths under /app, /tests, and /logs, the two unprivileged worker
        users, and the GPU when one is attached.
    """
    user = pwd.getpwnam(WORKER_USER)
    reader = pwd.getpwnam(READER_USER)
    # The restored workspace is for this process only; the learner reads
    # the copy of its package and nothing else of it.
    os.chmod("/app", 0o700)
    return VerificationContext(
        submission=Path("/app/plasticity_retention_learner"),
        experiments=Path("/app/experiments"),
        private=Path("/tests/private"),
        output=Path("/logs/verifier"),
        sandbox=Path("/opt/submission"),
        scratch=Path("/var/lib/learner"),
        worker_uid=user.pw_uid,
        worker_gid=user.pw_gid,
        device="cuda" if torch.cuda.is_available() else "cpu",
        python=sys.executable,
        worker_script=Path("/opt/worker/worker_main.py"),
        reader_uid=reader.pw_uid,
        reader_gid=reader.pw_gid,
    )


def verify(context: VerificationContext) -> VerificationResult:
    """Run registered requirement checks and aggregate their results.

    The reward is K x A x (0.9 + 0.1 x D). K is 1 when every check in GATE
    passes, A is the panel accuracy from the streams check, and
    D is the development record's share.

    Args:
        context: Paths, worker user, and device for this evaluation.

    Returns:
        Every check's result and the metrics "gate", "accuracy", "raw_score",
        "development_record", and "reward". A check whose prerequisite failed
        is reported as skipped. An evaluation error propagates; the caller
        must then publish no reward.
    """
    results: dict[str, CheckResult] = {}
    forget_executed()
    for check in REGISTRY:
        blocked = [
            name for name in check.prerequisites if results[name].status != "passed"
        ]
        if blocked:
            results[check.requirement] = CheckResult(
                check.requirement, "skipped", f"Requires {', '.join(blocked)}"
            )
            continue
        results[check.requirement] = check.run(context)
    gate = all(results[name].status == "passed" for name in GATE)
    accuracy = float(results["streams"].metrics.get("accuracy", 0.0))
    record = float(results["development_record"].metrics.get("share", 0.0))
    metrics = {
        "gate": float(gate),
        "accuracy": accuracy,
        "raw_score": float(gate)
        * float(results["streams"].metrics.get("raw_score", 0.0)),
        "development_record": record,
        "reward": final_reward(gate, accuracy, record),
    }
    return VerificationResult(gate, tuple(results.values()), metrics)


def publish(context: VerificationContext) -> int:
    """Run the evaluation and write the report and reward atomically.

    Args:
        context: Paths, worker user, and device for this evaluation.

    Returns:
        Zero for a valid score, including a score of zero. An evaluation
        error leaves a diagnostic file and no reward file, and propagates.
    """
    out = context.output
    out.mkdir(parents=True, exist_ok=True)
    target = out / "reward.json"
    target.unlink(missing_ok=True)
    try:
        result = verify(context)
    except Exception as error:
        write_json(
            out / "infrastructure-error.json",
            {"type": type(error).__name__, "message": str(error)[:1500]},
        )
        raise
    report = {
        "metrics": dict(result.metrics),
        "reward_formula": "gate x accuracy x (0.9 + 0.1 x development_record)",
        "checks": [dataclasses.asdict(check) for check in result.checks],
        "device": context.device,
    }
    write_json(out / "report.json", report)
    streams = next(
        c.details.get("streams", {})
        for c in result.checks
        if c.requirement == "streams"
    )
    write_json(
        out / "raw_score.json",
        {
            "raw_score": result.metrics["raw_score"],
            "definition": (
                "Geometric mean over stream kinds of the mean stream score; a "
                "stream's score is sqrt(raw_plasticity x raw_retention), or "
                "raw_plasticity when it has no retention term, and 0 when the "
                "stream or the gate failed. Nothing is rescaled against another "
                "learner."
            ),
            "gate": result.metrics["gate"],
            "development_record": result.metrics["development_record"],
            "streams": {
                name: {
                    key: values.get(key)
                    for key in (
                        "kind",
                        "failure",
                        "raw_plasticity",
                        "raw_retention",
                        "raw_score",
                        "score",
                    )
                }
                for name, values in streams.items()
            },
        },
    )
    write_json(target, {"reward": result.metrics["reward"]})
    return 0


def require_review_key(context: VerificationContext) -> None:
    """Stop before any stream runs when the source review cannot be made.

    The review is the last gate check, so without this a missing key would
    surface only after hours of streams.

    Args:
        context: Supplies the output folder for the diagnostic file.

    Raises:
        EvaluationError: The review's key variable is unset or empty.
    """
    if os.environ.get(KEY_VARIABLE):
        return
    context.output.mkdir(parents=True, exist_ok=True)
    message = f"{KEY_VARIABLE} is not set; the review cannot run"
    write_json(
        context.output / "infrastructure-error.json",
        {"type": "EvaluationError", "message": message},
    )
    raise EvaluationError(message)


if __name__ == "__main__":
    os.umask(0o077)
    run_context = default_context()
    require_review_key(run_context)
    raise SystemExit(publish(run_context))
