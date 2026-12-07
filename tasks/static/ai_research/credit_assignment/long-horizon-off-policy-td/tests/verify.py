"""Verifier entry point: build the context, run the checks, write the report.

Exit status 0 means a valid reward was written. Any evaluation error exits
with status 2 and leaves no reward file.
"""

from __future__ import annotations

import argparse
import os
import json
import secrets
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def version_salt(path: Path) -> int:
    """The fixed salt stored with the private cases, or a random one if the file has none.

    A fixed salt keeps the freshly built counterexample cases, and so a submission's reward,
    the same across evaluations of one task version; the cases stay private.
    """
    try:
        salt = json.loads(path.read_text()).get("salt")
    except (OSError, ValueError, AttributeError):
        salt = None
    return int(salt) if isinstance(salt, int) else secrets.randbits(31)


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=Path("/app"))
    parser.add_argument("--library", type=Path, required=True, help="directory containing trusted credit_lab")
    parser.add_argument("--worker", type=Path, default=HERE / "verifier" / "worker.py",
                        help="worker script readable by the sandbox user")
    parser.add_argument("--private", type=Path, default=HERE / "private")
    parser.add_argument("--output", type=Path, default=Path("/logs/verifier"))
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--sandbox-user", default="nobody",
                        help="comma-separated users for learner processes, one per parallel run; "
                             "'' runs the learner as the current user")
    parser.add_argument("--salt", type=int, default=None)
    parser.add_argument("--quick", action="store_true", help="skip the fresh counterexample screen")
    parser.add_argument("--formal-template", type=Path, default=Path("/opt/formal"),
                        help="trusted Lean project with Spec.lean and prebuilt Mathlib")
    parser.add_argument("--formal-user", default="leanbuild", help="user for the Lean build; '' builds as the "
                        "current user")
    parser.add_argument("--learner-python", type=Path, default=Path("/opt/learner-env/bin/python"),
                        help="solver-image Python environment for the learner and its tests")
    parser.add_argument("--elan-home", type=Path, default=Path("/opt/elan"))
    parser.add_argument("--no-judges", action="store_true", help="skip the LLM judges; only with --quick")
    args = parser.parse_args(argv)
    if args.no_judges and not args.quick:
        parser.error("--no-judges is only for local --quick runs")
    sys.path[:0] = [str(args.library), str(HERE)]

    from verifier.config import load_config
    from verifier.contracts import EvaluationError, VerificationContext
    from verifier.ladder import load_ladder, load_references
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
        ladder = load_ladder(args.private / "ladder.json")
        references = load_references(args.private / "reference_results.json", ladder)
        users = tuple(u for u in args.sandbox_user.split(",") if u)
        if args.formal_user and args.formal_user in users:
            raise EvaluationError("the Lean build user must differ from the learner sandbox user")
        if users and not args.learner_python.is_file():
            raise EvaluationError(f"learner environment {args.learner_python} is missing")
        args.scratch.mkdir(parents=True, exist_ok=True)
        os.chmod(args.scratch, 0o711)
        context = VerificationContext(
            app=args.app.resolve(), library=args.library.resolve(), worker=args.worker.resolve(),
            private=args.private, output=args.output, scratch=args.scratch.resolve(),
            sandbox_user=users[0] if users else None, sandbox_users=users, limits=limits, scoring=scoring,
            salt=args.salt if args.salt is not None else version_salt(args.private / "ladder.json"),
            quick=args.quick,
            judge=judge, judges_enabled=not args.no_judges,
            formal_template=args.formal_template if args.formal_template.is_dir() else None,
            elan_home=args.elan_home,
            formal_user=(args.formal_user or None) if users else None,
            learner_python=args.learner_python if args.learner_python.is_file() else None,
            ladder=ladder, references=references)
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
