"""Verifier entry point: build the context, run the checks, write the report.

Exit status 0 means a reward was written. An evaluation error exits with
status 2 and leaves no reward file.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=Path("/app"))
    parser.add_argument("--library", type=Path, required=True, help="directory with trusted coop_lab")
    parser.add_argument("--worker", type=Path, required=True, help="worker.py readable by the sandbox users")
    parser.add_argument("--private", type=Path, default=HERE / "private")
    parser.add_argument("--output", type=Path, default=Path("/logs/verifier"))
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--sandbox-user", default="", help="comma-separated users, at least one per worker; "
                        "'' runs learners as the current user (local runs only)")
    parser.add_argument("--learner-python", type=Path, default=Path("/opt/learner-env/bin/python"))
    parser.add_argument("--workers", type=int, default=None, help="override grade_config's worker count")
    parser.add_argument("--only", default="", help="comma-separated case groups to keep (local runs only)")
    parser.add_argument("--no-judges", action="store_true", help="skip the LLM judges (local runs only)")
    args = parser.parse_args(argv)
    sys.path[:0] = [str(args.library), str(HERE)]

    from dataclasses import replace

    from verifier.cases import load_cases, load_references
    from verifier.config import load_config
    from verifier.contracts import EvaluationError, VerificationContext
    from verifier.registry import CHECKS
    from verifier.reporting import clear_rewards, write_report
    from verifier.runner import run_checks

    args.output.mkdir(parents=True, exist_ok=True)
    clear_rewards(args.output)
    try:
        limits, scoring, judge = load_config()
        if args.workers is not None:
            limits = replace(limits, workers=args.workers)
        users = tuple(u for u in args.sandbox_user.split(",") if u)
        if users and len(users) < limits.workers:
            raise EvaluationError("need at least one sandbox user per worker")
        if not args.learner_python.is_file():
            raise EvaluationError(f"learner interpreter {args.learner_python} is missing")
        spans = None
        if not args.no_judges:
            from verifier.judging.client import model_name
            from verifier.judging.telemetry import configure
            model_name()
            spans = configure(args.output)
        cases = load_cases(args.private / "ladder.json")
        references = load_references(args.private / "reference_results.json", cases)
        if args.only:
            keep = set(args.only.split(","))
            cases = tuple(c for c in cases if c.group in keep or c.id in keep)
        args.scratch.mkdir(parents=True, exist_ok=True)
        os.chmod(args.scratch, 0o711)
        context = VerificationContext(
            app=args.app.resolve(), library=args.library.resolve(), worker=args.worker.resolve(),
            private=args.private, output=args.output, scratch=args.scratch.resolve(), sandbox_users=users,
            learner_python=args.learner_python.absolute(), limits=limits, scoring=scoring, judge=judge,
            judges_enabled=not args.no_judges, cases=cases, references=references)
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
        print(f"  {check.requirement}: {check.status} {check.metrics.get('score', 0.0):.3f} - "
              f"{check.explanation[:200]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
