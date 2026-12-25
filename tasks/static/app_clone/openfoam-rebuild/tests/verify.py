"""Harbor entry point: builds the submission, replays every recorded OpenFOAM run with it and
writes the report and reward to /logs/verifier."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python -I

from verifier import compare as C
from verifier import recorded as R
from verifier.contracts import (
    EvaluationError,
    Test,
    VerificationContext,
    VerificationResult,
)
from verifier.runner import verify

APP = Path("/app/rebuild")
DATASET = Path("/data/openfoam-tests")
OUTPUT = Path("/logs/verifier")
WORK = Path("/work")
UID = GID = 10001
WORKER_UID_BASE = 10100
MAX_WORKERS = 64
BUILD_TIMEOUT = 2 * 3600
# Build and replay together: if the overall deadline is reached before every case is measured,
# lingering workers are terminated cleanly and EvaluationError is raised (no reward file) with a
# 15-minute margin before the 6-hour verifier timeout in task.toml.
DEADLINE = 5.75 * 3600


def processors() -> int:
    """Processors this container may use: those it is allowed to run on, fewer if a CPU quota
    (cgroup v2 cpu.max) allows less. os.cpu_count() would give the host's count."""
    n = len(os.sched_getaffinity(0))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return n


def load_tests(dataset: Path) -> tuple[Test, ...]:
    """Load the pinned manifest and check that every input and expected file is readable.

    Args:
        dataset: Root of the private dataset baked into the verifier image.
    Returns:
        All scheduled cases with fixed check denominators.
    Raises:
        EvaluationError: A record or one of its referenced blobs is missing or unreadable.
    """
    tests = []
    checked: set[str] = set()
    with open(dataset / "tests.jsonl") as stream:
        for line in stream:
            t = json.loads(line)
            if not (dataset / t["record"]).is_file():
                raise EvaluationError(f"dataset incomplete: {t['record']} missing")
            rec = R.Record.load(dataset / t["record"], dataset / "files")
            for part in ("input", "output"):
                for blob in rec.files(part).values():
                    if blob not in checked:
                        path = Path(blob)
                        if not path.is_file() or not os.access(path, os.R_OK):
                            raise EvaluationError(
                                f"unreadable dataset blob {path.name} in {t['record']}"
                            )
                        checked.add(blob)
            for m in t["masked"]:
                if not C.is_valid_masked_key(m):
                    raise EvaluationError(
                        f"ambiguous legacy masked key {m!r} in {t['record']}"
                    )
            for k, tol in t["tolerances"].items():
                if not C.is_valid_tolerance_key(k, tol):
                    raise EvaluationError(
                        f"invalid or overly broad legacy tolerance {k!r}={tol!r} in {t['record']}"
                    )
            tests.append(
                Test(
                    t["record"],
                    t["source"],
                    t["program"],
                    tuple(t["checks"]),
                    tuple(t["masked"]),
                    t["tolerances"],
                    t["seconds"],
                    R.processes(t["program"], t["args"]),
                )
            )
    if not tests:
        raise EvaluationError("dataset has no recorded runs")
    return tuple(tests)


def write_report(
    output: Path,
    context: VerificationContext | None,
    result: VerificationResult | None,
    error: str | None,
) -> None:
    """Save the diagnostic report and publish scores for a completed evaluation.

    Args:
        output: Directory that holds this trial's verifier artifacts.
        context: Per-case outcomes when evaluation reached the grading stage.
        result: Completed evaluation, including its raw aggregate and final reward.
        error: Diagnostic message if grading failed.
    """
    report = {"error": error}
    if result is not None and context is not None:
        report |= {
            "metrics": dict(result.metrics),
            "checks": [
                {
                    "requirement": c.requirement,
                    "status": c.status,
                    "explanation": c.explanation,
                    "metrics": dict(c.metrics),
                }
                for c in result.checks
            ],
            "tests": {
                r: {n: {"passed": ok, "mismatch": m} for n, (ok, m) in out.items()}
                for r, out in context.outcomes.items()
            },
        }
    (output / "report.json").write_text(json.dumps(report, indent=1))
    if result is not None and error is None:
        raw_scores = {
            key: value for key, value in result.metrics.items() if key != "reward"
        }
        (output / "raw_scores.json").write_text(
            json.dumps(raw_scores, allow_nan=False) + "\n"
        )
        (output / "reward.json").write_text(
            json.dumps({"reward": result.metrics["reward"]}) + "\n"
        )


def main() -> int:
    """Run the verifier and publish raw scores before the final reward.

    Returns:
        Zero for a graded submission or one if evaluation fails.
    """
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)  # also when it was already there
    for name in ("raw_scores.json", "reward.json", "reward.txt"):
        (OUTPUT / name).unlink(missing_ok=True)
    context = None
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "the verifier must start as root to run the submission as another user"
            )
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")
        shutil.rmtree(WORK, ignore_errors=True)
        WORK.mkdir(mode=0o711)
        workers = min(processors(), MAX_WORKERS)
        worker_uids = tuple(
            (WORKER_UID_BASE + i, WORKER_UID_BASE + i) for i in range(workers)
        )
        context = VerificationContext(
            app=APP,
            dataset=DATASET,
            tests=load_tests(DATASET),
            output=OUTPUT,
            uid=UID,
            gid=GID,
            workers=workers,
            worker_uids=worker_uids,
            build_timeout=BUILD_TIMEOUT,
            deadline=time.time() + DEADLINE,
            work=WORK,
        )
        result = verify(context)
        write_report(OUTPUT, context, result, None)
        print(json.dumps(dict(result.metrics)))
        return 0
    except Exception as e:  # noqa: BLE001 - Handle failures at the task boundary.
        for name in ("raw_scores.json", "reward.json"):
            (OUTPUT / name).unlink(missing_ok=True)
        write_report(OUTPUT, context, None, f"{type(e).__name__}: {e}")
        print(f"evaluation error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
