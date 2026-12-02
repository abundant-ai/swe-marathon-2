"""Command line: run a learner, or summarise runs against a reference."""

import argparse
import importlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

import torch

from incremental_cifar import data, results, runner
from incremental_cifar.learner import Learner
from incremental_cifar.spec import PAPER_SPEC

DEFAULT_DATA = Path("/opt/data/cifar-100-python")


def load_factory(reference: str) -> Callable[[], Learner]:
    """Resolve a ``module:attribute`` reference to a learner factory.

    Args:
        reference: An importable module name, a colon, and the name of a
            callable in it that takes no arguments and returns a learner.

    Returns:
        The callable.

    Raises:
        ValueError: The reference has no colon.
        TypeError: The reference does not name a callable.
    """
    module_name, _, attribute = reference.partition(":")
    if not attribute:
        raise ValueError(f"expected module:factory, got {reference!r}")
    factory = getattr(importlib.import_module(module_name), attribute, None)
    if not callable(factory):
        raise TypeError(f"{reference!r} is not callable")
    return factory


def run_command(args: argparse.Namespace) -> int:
    """Run one learner for one seed and write its result file.

    Args:
        args: Parsed ``run`` options.

    Returns:
        Zero on success.
    """
    spec = PAPER_SPEC
    if args.epochs_per_increment is not None:
        spec = runner.shortened(spec, args.epochs_per_increment)
    device = torch.device(
        args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    )
    arrays = data.load_cifar100(args.data)

    def progress(record: runner.IncrementRecord, net: torch.nn.Module) -> None:
        test = (
            "n/a"
            if record.test_accuracy is None
            else f"{100 * record.test_accuracy:.2f}"
        )
        print(
            f"increment {record.index:2d} classes {record.num_classes:3d} "
            f"test {test} validation {100 * record.validation_accuracy:.2f} "
            f"seconds {record.seconds:.0f}",
            flush=True,
        )

    result = runner.run(
        load_factory(args.learner),
        arrays,
        spec,
        args.seed,
        device,
        args.increments,
        progress,
    )
    results.write_result(args.output, result, spec, args.learner)
    return 0


def summarize_command(args: argparse.Namespace) -> int:
    """Write the relative-accuracy summary of paired result files.

    Args:
        args: Parsed ``summarize`` options; ``runs`` and ``references`` are
            matched by seed.

    Returns:
        Zero on success.

    Raises:
        ValueError: A run has no reference with the same seed, or the files
            come from different problems.
    """
    loaded = [results.read_result(path) for path in args.runs]
    references = {
        result.seed: (result, spec)
        for result, spec in map(results.read_result, args.references)
    }
    pairs = []
    for result, spec in loaded:
        if result.seed not in references:
            raise ValueError(f"no reference run for seed {result.seed}")
        reference, reference_spec = references[result.seed]
        if spec != reference_spec:
            raise ValueError(
                f"seed {result.seed}: run and reference use different problems"
            )
        pairs.append((result, reference))
    summary = results.summarize(pairs)
    text = json.dumps(summary, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser with the ``run`` and ``summarize`` subcommands.
    """
    parser = argparse.ArgumentParser(prog="python -m incremental_cifar")
    commands = parser.add_subparsers(dest="command", required=True)

    run_parser = commands.add_parser("run", help="train one learner for one seed")
    run_parser.add_argument(
        "--learner", required=True, help="module:factory returning a learner"
    )
    run_parser.add_argument("--seed", type=int, required=True)
    run_parser.add_argument(
        "--output", type=Path, required=True, help="result JSON to write"
    )
    run_parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    run_parser.add_argument(
        "--device", default=None, help="for example cuda:1; default cuda if present"
    )
    run_parser.add_argument(
        "--increments", type=int, default=None, help="stop after this many increments"
    )
    run_parser.add_argument(
        "--epochs-per-increment",
        type=int,
        default=None,
        help="shorter problem for quick experiments",
    )
    run_parser.set_defaults(handler=run_command)

    summary_parser = commands.add_parser(
        "summarize", help="relative accuracy against reference runs"
    )
    summary_parser.add_argument("--runs", type=Path, nargs="+", required=True)
    summary_parser.add_argument("--references", type=Path, nargs="+", required=True)
    summary_parser.add_argument("--output", type=Path, default=None)
    summary_parser.set_defaults(handler=summarize_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch to a subcommand.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        The process exit status.
    """
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
