"""Command line: run a learner, or summarise runs against a reference."""

import argparse
import json
import math
import signal
import sys
import threading
from dataclasses import replace
from pathlib import Path

import numpy as np
import torch
from torch import Tensor

from incremental_cifar import data, results, session
from incremental_cifar.spec import TASK_SPEC

DEFAULT_DATA = Path("/opt/data/cifar-100-python")


def run_command(args: argparse.Namespace) -> int:
    """Run one learner for one seed, writing its result file after every increment.

    Args:
        args: Parsed ``run`` options.

    Returns:
        Zero on success, one when the learner failed or ``--time-limit`` ran
        out.

    Raises:
        SystemExit: The command was told to terminate. The learner process
            and everything it started are stopped first, as they are after
            an interrupt from the keyboard.
    """
    spec = TASK_SPEC
    if args.epochs_per_increment is not None:
        spec = replace(spec, epochs_per_increment=args.epochs_per_increment)
    device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    arrays = data.load_cifar100(args.data, include_test=not args.no_test)
    learner = session.LearnerProcess(
        learner=args.learner,
        paths=tuple(str(path.resolve()) for path in args.path),
        device=device,
    )
    done: list[session.IncrementRecord] = []
    order = tuple(int(c) for c in data.class_order(args.seed, spec.num_classes))

    def save(record: session.IncrementRecord, state: dict[str, Tensor]) -> None:
        done.append(record)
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
        results.write_result(
            args.output,
            session.RunResult(args.seed, order, tuple(done)),
            spec,
            args.learner,
        )
        if args.save_weights is not None:
            args.save_weights.mkdir(parents=True, exist_ok=True)
            arrays_by_name = {name: value.numpy() for name, value in state.items()}
            np.savez(
                args.save_weights / f"increment{record.index:02d}.npz", **arrays_by_name
            )

    def terminate(number: int, frame: object) -> None:
        signal.signal(number, signal.SIG_IGN)
        raise SystemExit(128 + number)

    # The session stops the learner's process group on its way out, so a
    # termination request has to unwind the session and not end the process
    # where it stands.
    in_main_thread = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGTERM, terminate) if in_main_thread else None
    try:
        session.run(
            learner,
            arrays,
            spec,
            args.seed,
            torch.device(device),
            args.increments,
            args.time_limit,
            save,
        )
    except session.LearnerError as error:
        print(f"run stopped: {error}", file=sys.stderr)
        return 1
    finally:
        if in_main_thread:
            signal.signal(signal.SIGTERM, previous or signal.SIG_DFL)
        total = sum(record.seconds for record in done)
        print(f"total seconds {total:.0f} over {len(done)} increments", flush=True)
    return 0


def summarize_command(args: argparse.Namespace) -> int:
    """Write the accuracy summary of result files paired with reference runs.

    Args:
        args: Parsed ``summarize`` options; ``runs`` and ``references`` are
            matched by seed.

    Returns:
        Zero on success.

    Raises:
        ValueError: A run has no reference with the same seed, a seed is
            repeated, or the files come from different problems.
    """
    loaded = [results.read_result(path) for path in args.runs]
    references: dict[int, tuple[session.RunResult, dict[str, object]]] = {}
    for reference, reference_spec in map(results.read_result, args.references):
        if reference.seed in references:
            raise ValueError(f"two reference runs for seed {reference.seed}")
        references[reference.seed] = (reference, reference_spec)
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
    summary = results.summarize(pairs, args.late_from)
    text = json.dumps(summary, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    return 0


def positive(text: str) -> int:
    """Parse a command-line integer that must be at least one.

    Args:
        text: The argument as typed.

    Returns:
        The integer.

    Raises:
        argparse.ArgumentTypeError: The value is below one.
    """
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def index(text: str) -> int:
    """Parse a command-line increment index, which counts from zero.

    Args:
        text: The argument as typed.

    Returns:
        The integer.

    Raises:
        argparse.ArgumentTypeError: The value is negative.
    """
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be at least 0")
    return value


def duration(text: str) -> float:
    """Parse a command-line number of seconds.

    Args:
        text: The argument as typed.

    Returns:
        The number.

    Raises:
        argparse.ArgumentTypeError: The value is not a finite number above
            zero.
    """
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a finite number above 0")
    return value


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
    run_parser.add_argument(
        "--path",
        type=Path,
        action="append",
        default=[],
        help="directory to import the learner from; repeatable",
    )
    run_parser.add_argument("--seed", type=int, required=True)
    run_parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="result JSON, rewritten after each increment",
    )
    run_parser.add_argument(
        "--data",
        type=Path,
        default=DEFAULT_DATA,
        help="directory to read CIFAR-100 from",
    )
    run_parser.add_argument(
        "--device", default=None, help="for example cuda:1; default cuda if present"
    )
    run_parser.add_argument(
        "--increments",
        type=positive,
        default=None,
        help="stop after this many increments",
    )
    run_parser.add_argument(
        "--epochs-per-increment",
        type=positive,
        default=None,
        help="another increment length; default 20, the paper trains 200",
    )
    run_parser.add_argument(
        "--no-test", action="store_true", help="leave the test split unread"
    )
    run_parser.add_argument(
        "--save-weights",
        type=Path,
        default=None,
        help="directory for the state dict of each increment",
    )
    run_parser.add_argument(
        "--time-limit",
        type=duration,
        default=None,
        metavar="SECONDS",
        help="stop the run this many seconds of wall time after the learner "
        "process is started",
    )
    run_parser.set_defaults(handler=run_command)

    summary_parser = commands.add_parser(
        "summarize", help="test accuracy, and accuracy relative to reference runs"
    )
    summary_parser.add_argument("--runs", type=Path, nargs="+", required=True)
    summary_parser.add_argument("--references", type=Path, nargs="+", required=True)
    summary_parser.add_argument("--output", type=Path, default=None)
    summary_parser.add_argument(
        "--late-start",
        dest="late_from",
        type=index,
        default=results.LATE_FROM,
        metavar="INDEX",
        help="first increment index of the late window; default 8",
    )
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
