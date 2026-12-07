"""Verifier entry point: build the context, run the checks, write the report.

Exit status 0 means a valid reward was written. Any evaluation error exits
with status 2 and leaves no reward file.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
THREADS = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
           "XLA_FLAGS": "--xla_cpu_multi_thread_eigen=false", "XLA_PYTHON_CLIENT_PREALLOCATE": "false",
           "PYTHONHASHSEED": "0"}


def load_private(private: Path) -> tuple[dict, dict]:
    """The private cases and the stored reference results.

    Raises:
        EvaluationError: A file is missing, malformed, or a scored case has no reference.
    """
    from verifier.contracts import EvaluationError

    try:
        cases = json.loads((private / "cases.json").read_text())
        references = json.loads((private / "references.json").read_text())
    except (OSError, ValueError) as exc:
        raise EvaluationError(f"private cases unreadable: {exc}") from exc
    if not isinstance(cases.get("salt"), int):
        raise EvaluationError("cases.json has no integer salt")
    missing = [c["name"] for c in cases["tabular"] if c["name"] not in references.get("tabular", {})]
    missing += [c["name"] for group in ("standard", "delay") for c in cases["deep"][group]
                if c["name"] not in references.get("deep", {})]
    if missing:
        raise EvaluationError(f"no reference results for {missing}")
    return cases, references


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=Path("/app"))
    parser.add_argument("--library", type=Path, required=True, help="directory containing trusted credit_lab")
    parser.add_argument("--worker", type=Path, default=HERE / "verifier" / "worker.py",
                        help="export worker script readable by the sandbox user")
    parser.add_argument("--private", type=Path, default=HERE / "private")
    parser.add_argument("--output", type=Path, default=Path("/logs/verifier"))
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--sandbox-user", default="nobody",
                        help="comma-separated sandbox users; '' runs submitted code as the current user")
    parser.add_argument("--runtime-python", type=Path, default=Path("/opt/runtime-env/bin/python"),
                        help="Python environment of the solver image, for tracing and unit tests")
    parser.add_argument("--salt", type=int, default=None)
    parser.add_argument("--no-judges", action="store_true", help="skip the LLM judges (local runs only)")
    args = parser.parse_args(argv)
    os.environ.update(THREADS)
    sys.path[:0] = [str(args.library), str(HERE)]

    from verifier.config import load_config
    from verifier.contracts import EvaluationError, VerificationContext
    from verifier.registry import CHECKS
    from verifier.reporting import clear_rewards, write_report
    from verifier.runner import run_checks

    args.output.mkdir(parents=True, exist_ok=True)
    clear_rewards(args.output)
    try:
        scoring, limits, judge = load_config()
        spans = None
        if not args.no_judges:
            from verifier.judging.telemetry import configure
            spans = configure(args.output)
        cases, references = load_private(args.private)
        users = tuple(u for u in args.sandbox_user.split(",") if u)
        if not args.runtime_python.is_file():
            raise EvaluationError(f"runtime environment {args.runtime_python} is missing")
        args.scratch.mkdir(parents=True, exist_ok=True)
        os.chmod(args.scratch, 0o711)
        context = VerificationContext(
            app=args.app.resolve(), library=args.library.resolve(), worker=args.worker.resolve(),
            output=args.output, scratch=args.scratch.resolve(), sandbox_users=users,
            runtime_python=args.runtime_python, limits=limits, scoring=scoring, judge=judge, cases=cases,
            references=references, salt=args.salt if args.salt is not None else int(cases["salt"]),
            judges_enabled=not args.no_judges)
        result = run_checks(context, CHECKS)
        if spans is not None:
            spans.verify()
        write_report(args.output, result, judges_skipped=args.no_judges)
    except EvaluationError as exc:
        clear_rewards(args.output)
        (args.output / "evaluation_error.txt").write_text(f"{exc}\n{traceback.format_exc()}")
        print(f"evaluation error: {exc}", file=sys.stderr)
        return 2
    except Exception:
        clear_rewards(args.output)
        (args.output / "evaluation_error.txt").write_text(traceback.format_exc())
        traceback.print_exc()
        return 2
    print(f"reward {result.metrics['reward']:.4f} passed={result.passed}")
    for check in result.checks:
        print(f"  {check.requirement}: {check.status} - {check.explanation[:300]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
