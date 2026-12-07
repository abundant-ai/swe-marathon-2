"""Verifier entry point: build the context, run the checks, write the report.

Exit status 0 means a valid reward was written. Any evaluation error exits
with status 2 and leaves no reward file.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=Path("/app"))
    parser.add_argument("--library", type=Path, required=True, help="directory containing trusted rulelab")
    parser.add_argument("--worker", type=Path, default=HERE / "verifier" / "worker.py",
                        help="worker script readable by the sandbox users")
    parser.add_argument("--rule-python", type=Path, default=Path("/opt/rule-env/bin/python"),
                        help="solver-image Python environment for the rule processes")
    parser.add_argument("--private", type=Path, default=HERE / "private")
    parser.add_argument("--output", type=Path, default=Path("/logs/verifier"))
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--sandbox-user", default="",
                        help="comma-separated users for rule processes, one per parallel worker; "
                             "'' runs them as the current user")
    parser.add_argument("--salt", type=int, default=None, help="override the salt stored with the cases")
    parser.add_argument("--quick", action="store_true", help="reduced cell and instance subset for local runs")
    parser.add_argument("--workers", type=int, default=None, help="override the number of parallel rule processes")
    parser.add_argument("--no-judges", action="store_true", help="skip the LLM judges; only with --quick")
    args = parser.parse_args(argv)
    if args.no_judges and not args.quick:
        parser.error("--no-judges is only for local --quick runs")
    sys.path[:0] = [str(args.library), str(HERE)]

    from verifier.cases import load_private
    from verifier.config import load_config
    from verifier.contracts import EvaluationError, VerificationContext
    from verifier.registry import CHECKS
    from verifier.reporting import clear_rewards, write_report
    from verifier.runner import run_checks

    args.output.mkdir(parents=True, exist_ok=True)
    clear_rewards(args.output)
    try:
        scoring, limits, judge = load_config()
        if args.workers is not None:
            limits = dataclasses.replace(limits, workers=max(1, args.workers))
        spans = None
        if not args.no_judges:
            if not os.environ.get(judge.model_env):
                raise EvaluationError(f"judge model variable {judge.model_env} is not set")
            from verifier.judging.telemetry import configure
            spans = configure(args.output)
        cases, references = load_private(args.private)
        users = tuple(u for u in args.sandbox_user.split(",") if u)
        rule_python = args.rule_python if args.rule_python.is_file() else Path(sys.executable)
        if users and not args.rule_python.is_file():
            raise EvaluationError(f"rule environment {args.rule_python} is missing")
        args.scratch.mkdir(parents=True, exist_ok=True)
        os.chmod(args.scratch, 0o711)
        context = VerificationContext(
            app=args.app.resolve(), library=args.library.resolve(), worker=args.worker.resolve(),
            rule_python=rule_python, output=args.output, scratch=args.scratch.resolve(), sandbox_users=users,
            limits=limits, scoring=scoring, judge=judge, cases=cases, references=references,
            salt=args.salt if args.salt is not None else int(cases["salt"]), quick=args.quick,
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
        print(f"  {check.requirement}: {check.status} - {check.explanation[:200]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
