"""Calibrate a CUA Judge on saved Oddish trials without launching a solver."""

import argparse
import asyncio
import json
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from cua_verifier import MultimodalJudge
from cua_verifier.judge import DEFAULT_JUDGE_PROMPT

from .codex import codex_model
from .compare import compare
from .oddish import collect
from .replay import Packet


def main(argv: list[str] | None = None) -> None:
    """Dispatch one local operation. Only collect contacts Oddish. Only a model run calls a Judge."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("collect", help="Download a pinned Oddish trial")
    get.add_argument("trial")
    get.add_argument(
        "--source", choices=["solver", "reference", "defect"], default="solver"
    )
    get.add_argument("--split", choices=["train", "heldout"], default="train")
    get.add_argument(
        "--family",
        help="Shared app name for related task IDs. Defaults to the task ID.",
    )
    review = commands.add_parser(
        "review", help="Write blind review pages and a blank label file"
    )
    run = commands.add_parser(
        "run", help="Export saved grades or replay with --judge-model"
    )
    for cmd in (get, review, run):
        cmd.add_argument("--out", type=Path, required=True)
    for cmd in (review, run):
        cmd.add_argument("packet", type=Path)
        cmd.add_argument(
            "--criterion", action="append", help="Limit to this criterion (repeatable)"
        )
        cmd.add_argument(
            "--selection",
            choices=["recorded", "named", "available"],
            default="recorded",
        )
    run.add_argument(
        "--judge-model",
        help="Pydantic AI model identifier or codex:MODEL. Omit for the original grades.",
    )
    run.add_argument("--prompt", type=Path)
    score = commands.add_parser(
        "compare", help="Compare paired predictions and optional labels"
    )
    score.add_argument("results", nargs="+", type=Path)
    score.add_argument("--labels", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            print(json.dumps(compare(args.results, args.labels), indent=2))
            return
        if args.out.exists():
            raise ValueError(f"Output already exists: {args.out}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        if args.command == "collect":
            with TemporaryDirectory(dir=args.out.parent) as tmp:
                root = Path(tmp) / "packet"
                root.mkdir(mode=0o700)
                collect(args.trial, root, args.source, args.split, args.family)
                root.rename(args.out)
            return
        packet = Packet(
            args.packet, set(args.criterion) if args.criterion else None, args.selection
        )
        if args.command == "review":
            packet.review(args.out)
            return
        if args.prompt and not args.judge_model:
            raise ValueError("--prompt requires --judge-model")
        judge = None
        if args.judge_model:
            model = args.judge_model
            local = model.startswith("codex:")
            judge = MultimodalJudge(
                codex_model(model[6:]) if local else model,
                model_retries=2 if local else 5,
                system_prompt_path=args.prompt or DEFAULT_JUDGE_PROMPT,
                include_explorer_report=packet.report.provenance[
                    "include_explorer_report"
                ]
                == "true",
            )
        rows = asyncio.run(packet.run(judge))
        with args.out.open("x") as output:
            for row in rows:
                output.write(json.dumps(row) + "\n")
    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
        tarfile.TarError,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
