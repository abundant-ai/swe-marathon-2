"""CLI entry point for task-level CUA verifier QA (`python -m cua.qa`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from cua_verifier.schema import lint_task

from cua.qa.report import render
from cua.qa.review import run_qa


def _load_params(raw: str) -> dict:
    """Parse --params from either a JSON object string or a JSON file path."""
    path = Path(raw)
    text = path.read_text(encoding="utf-8") if path.is_file() else raw
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise TypeError("--params must be a JSON object")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m cua.qa",
        description="Task-level CUA verifier review, coverage discovery and calibration.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser(
        "check",
        prog=os.environ.get("CUA_QA_PROG"),
        help="Run Stage A (parallel review + coverage) and Stage B (calibration) on a task.",
    )
    check.add_argument("task", type=Path, help="Path to the task or step directory")
    check.add_argument(
        "--model",
        default=os.environ.get("CUA_QA_MODEL"),
        help="Pydantic AI model ID (or set CUA_QA_MODEL), e.g. openai-codex:MODEL",
    )
    check.add_argument(
        "--reference-image",
        default=os.environ.get("CUA_QA_IMAGE"),
        help="Local Docker image for isolated reference desktop & challenges (or set CUA_QA_IMAGE)",
    )
    check.add_argument(
        "--review-only",
        action="store_true",
        help="Run Stage A (review + coverage) only without Stage B calibration",
    )
    check.add_argument(
        "--calibrate-only",
        action="store_true",
        help="Run Stage B (calibration) only using --cases, --challenges or cached plans",
    )
    check.add_argument(
        "--cases",
        type=Path,
        help="JSONL file of labeled controls pointing to saved reward-details.json reports",
    )
    check.add_argument(
        "--challenges",
        type=Path,
        help="JSON file with pinned working/defective variant setups for Explorer+Judge runs",
    )
    check.add_argument(
        "--baseline",
        type=Path,
        help="Prior report.json to compare calibration metrics against on the same labels",
    )
    check.add_argument(
        "--criterion",
        action="append",
        metavar="ID",
        help="Limit review sessions and calibration to this criterion (repeatable)",
    )
    check.add_argument(
        "--params",
        help="Static rubric parameters as JSON string or path to a JSON file",
    )
    check.add_argument(
        "--concurrency",
        type=int,
        default=3,
        help="Max parallel desktop containers (default 3)",
    )
    check.add_argument(
        "--minutes",
        type=int,
        default=30,
        help="Total time budget in minutes (1–240, default 30)",
    )
    check.add_argument(
        "--report",
        type=Path,
        metavar="DIR",
        help="Directory for report.md, report.json and session caches (default TASK/experiment/cua-qa)",
    )
    check.add_argument(
        "--fresh",
        action="store_true",
        help="Ignore cached sessions, coverage and variants for a clean full pass",
    )
    check.add_argument(
        "--json", action="store_true", help="Print the full report as JSON on stdout"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.review_only and args.calibrate_only:
        parser.error("Use at most one of --review-only and --calibrate-only")
    if not 1 <= args.minutes <= 240:
        parser.error("--minutes must be between 1 and 240")
    if not 1 <= args.concurrency <= 16:
        parser.error("--concurrency must be between 1 and 16")
    if args.review_only and (args.cases or args.challenges or args.baseline):
        parser.error(
            "--review-only cannot be combined with --cases, --challenges or --baseline"
        )

    report_dir = args.report or (args.task / "experiment/cua-qa")
    try:
        params = _load_params(args.params) if args.params else {}
        rubric = lint_task(args.task, params=params or None)
        lint_error = None
    except (OSError, TypeError, ValueError) as exc:
        params = {}
        rubric = None
        lint_error = str(exc)

    try:
        report = asyncio.run(
            run_qa(
                args.task,
                rubric,
                report_dir,
                lint_error=lint_error,
                model=args.model,
                image=args.reference_image,
                params=params,
                cases=args.cases,
                challenges_path=args.challenges,
                baseline=args.baseline,
                selected=set(args.criterion) if args.criterion else None,
                review_only=args.review_only,
                calibrate_only=args.calibrate_only,
                minutes=args.minutes,
                concurrency=args.concurrency,
                fresh=args.fresh,
            )
        )
        (report_dir / "report.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        (report_dir / "report.md").write_text(
            render(report, markdown=True), encoding="utf-8"
        )
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"overall": "INCOMPLETE", "error": str(exc)}))
        else:
            print(exc, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report))
    else:
        print(render(report), end="")
        print(f"Full report  {report_dir / 'report.md'}")
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[report["overall"]]


if __name__ == "__main__":
    raise SystemExit(main())
