"""Run the supplied systems and calibrate the grader's private configuration.

Author-side driver for a GPU machine; it is never shipped. After
``prepare_data.py`` has staged the data it

1. runs every supplied system for the public seeds on the public test half,
   writing ``environment/resources/reference_runs/<system>/seed<N>.json``;
2. draws the evaluation seeds at random (stored only under ``tests/private``)
   and runs every system for them on the private half, writing
   ``tests/private/reference/<system>/seed<N>.json``;
3. with ``--replicates R`` above one, repeats the evaluation-seed runs
   ``R - 1`` more times to estimate run-to-run noise;
4. writes ``tests/private/config.json`` and, beside it, ``calibration.json``
   with the numbers the configuration was derived from.

One run occupies one device; runs proceed in parallel across ``--devices``.
The command is resumable: a result file that already holds every increment is
kept, so rerun the same command after an interruption. ``--synthetic`` swaps
CIFAR-100 for generated images and ``--spec-json`` shrinks the problem, which
lets the checks exercise the whole flow on a CPU in seconds.
"""

import argparse
import json
import math
import queue
import secrets
import subprocess
import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING

from task_paths import (
    PUBLIC_SEEDS,
    REFERENCE_SYSTEM,
    SYSTEMS,
    TASK_ROOT,
    TaskPaths,
    task_paths,
)

sys.path.insert(0, str(task_paths().harness.parent))

if TYPE_CHECKING:
    from incremental_cifar.spec import ProblemSpec

LATE_START = 8
RANGE_POINTS = 1.5
TIME_FACTOR = 1.5
TEST_PER_CLASS = 50
DEFAULT_EVALUATION_SEEDS = 4
SEED_FLOOR = 10_000
SEED_CEILING = 2**31
SYNTHETIC_SPEC = {
    "num_classes": 6,
    "initial_classes": 2,
    "classes_per_increment": 2,
    "epochs_per_increment": 2,
    "batch_size": 8,
    "eval_batch_size": 16,
    "train_per_class": 12,
    "validation_per_class": 4,
}


@dataclass(frozen=True)
class Job:
    """One full-length run of a supplied system.

    Attributes:
        system: Factory name in ``incremental_cifar.baselines``.
        seed: Seed of the run.
        half: ``"public"`` or ``"private"``: which test half measures it.
        replicate: Zero for the run the grader compares against; higher
            numbers are repeats used only to estimate noise.
        output: Result file of the run.
    """

    system: str
    seed: int
    half: str
    replicate: int
    output: Path


def spec_overrides(text: str | None, synthetic: bool) -> dict[str, object]:
    """Parse the ``--spec-json`` option into ProblemSpec overrides.

    Called by :func:`main`. Performs no I/O.

    Args:
        text: A JSON object of ``ProblemSpec`` field values, or ``None``.
        synthetic: Whether generated images replace CIFAR-100; without
            ``text`` this selects a problem small enough for a CPU.

    Returns:
        The overrides; empty for the paper's problem.

    Raises:
        TypeError: ``text`` is not a JSON object.
    """
    if text is None:
        return dict(SYNTHETIC_SPEC) if synthetic else {}
    overrides = json.loads(text)
    if not isinstance(overrides, dict):
        raise TypeError("--spec-json must be a JSON object")
    return overrides


def problem_spec(overrides: Mapping[str, object]) -> "ProblemSpec":
    """Build the problem a campaign runs from ProblemSpec overrides.

    Called by :func:`main` and :func:`run_one`, so parent and children agree
    on the problem. Imports the harness; performs no other I/O.

    Args:
        overrides: Field values replacing the paper's; JSON lists become
            tuples. Empty for the paper's problem.

    Returns:
        The paper's specification with the overrides applied.

    Raises:
        ValueError: A key is not a ProblemSpec field, or the values do not
            form a valid problem.
    """
    from incremental_cifar.spec import PAPER_SPEC

    unknown = set(overrides) - {field.name for field in fields(PAPER_SPEC)}
    if unknown:
        raise ValueError(f"unknown ProblemSpec fields: {sorted(unknown)}")
    return replace(
        PAPER_SPEC,
        **{
            name: tuple(value) if isinstance(value, list) else value
            for name, value in overrides.items()
        },
    )


def plan_jobs(
    paths: TaskPaths,
    systems: Sequence[str],
    public_seeds: Sequence[int],
    evaluation_seeds: Sequence[int],
    replicates: int,
) -> list[Job]:
    """List every run the calibration needs, most important first.

    Called by :func:`main`. Performs no I/O. Evaluation-seed runs come
    before public ones, and noise replicates last, so an interrupted
    campaign has the grader's inputs first.

    Args:
        paths: Locations inside the task directory.
        systems: Supplied systems to run.
        public_seeds: Seeds measured on the public half.
        evaluation_seeds: Seeds measured on the private half.
        replicates: Runs per system and evaluation seed, at least one.

    Returns:
        One job per system, seed and replicate.
    """
    jobs = [
        Job(system, seed, "private", 0, reference_file(paths, "private", system, seed))
        for seed in evaluation_seeds
        for system in systems
    ]
    jobs += [
        Job(system, seed, "public", 0, reference_file(paths, "public", system, seed))
        for seed in public_seeds
        for system in systems
    ]
    jobs += [
        Job(system, seed, "private", copy, replicate_file(paths, copy, system, seed))
        for copy in range(1, replicates)
        for seed in evaluation_seeds
        for system in systems
    ]
    return jobs


def reference_file(paths: TaskPaths, half: str, system: str, seed: int) -> Path:
    """Return where the reference run of one system and seed is stored.

    Args:
        paths: Locations inside the task directory.
        half: ``"public"`` or ``"private"``.
        system: Supplied system name.
        seed: Seed of the run.

    Returns:
        ``<reference directory of the half>/<system>/seed<N>.json``.
    """
    root = paths.public_reference if half == "public" else paths.private_reference
    return root / system / f"seed{seed}.json"


def replicate_file(paths: TaskPaths, replicate: int, system: str, seed: int) -> Path:
    """Return where a noise replicate of an evaluation-seed run is stored.

    Replicates live outside ``reference/`` so the grader never mistakes one
    for the run it compares against.

    Args:
        paths: Locations inside the task directory.
        replicate: Replicate number, from one.
        system: Supplied system name.
        seed: Evaluation seed.

    Returns:
        ``tests/private/replicates/r<k>/<system>/seed<N>.json``.
    """
    return (
        paths.private_root
        / "replicates"
        / f"r{replicate}"
        / system
        / f"seed{seed}.json"
    )


def late_mean(
    run: Sequence[float], reference: Sequence[float], late_start: int
) -> float:
    """Average a run's accuracy advantage over the late increments.

    Called by :func:`calibrate`. Performs no I/O.

    Args:
        run: Test accuracy in [0, 1] of one run at every increment.
        reference: Test accuracy of the reference run of the same seed.
        late_start: Zero-based index of the first late increment.

    Returns:
        Mean over increments ``late_start`` onwards of ``100 * (run -
        reference)``, in percentage points.

    Raises:
        ValueError: The runs differ in length or have no late increment.
    """
    if len(run) != len(reference) or not 0 <= late_start < len(run):
        raise ValueError("runs must have equal length and a late increment")
    differences = [
        100.0 * (ours - theirs)
        for ours, theirs in zip(run[late_start:], reference[late_start:])
    ]
    return sum(differences) / len(differences)


def noise_margin(cells: Sequence[Sequence[float]], seeds: int) -> float:
    """Estimate two standard errors of a late mean averaged over seeds.

    Called by :func:`calibrate`. Each cell holds the late means of repeated
    runs of one system on one seed. The within-cell variances are pooled
    into one run-to-run variance; the mean over ``seeds`` independent runs
    then has standard error ``sqrt(variance / seeds)``.

    Args:
        cells: Late means, in percentage points, grouped by system and seed.
            Cells with fewer than two values carry no information.
        seeds: Number of evaluation seeds a graded mean averages over.

    Returns:
        Twice the standard error, in percentage points; zero when no cell
        has two values.

    Raises:
        ValueError: ``seeds`` is not positive.
    """
    if seeds < 1:
        raise ValueError("seeds must be at least 1")
    squares = 0.0
    freedom = 0
    for cell in cells:
        if len(cell) < 2:
            continue
        centre = sum(cell) / len(cell)
        squares += sum((value - centre) ** 2 for value in cell)
        freedom += len(cell) - 1
    if freedom == 0:
        return 0.0
    return 2.0 * math.sqrt(squares / freedom / seeds)


def calibrate(
    accuracy: Mapping[tuple[str, int, int], Sequence[float]],
    seconds: Mapping[tuple[str, int, int], float],
    systems: Sequence[str],
    evaluation_seeds: Sequence[int],
    replicates: int,
    late_start: int,
) -> dict[str, object]:
    """Derive the grader's thresholds from the evaluation-seed runs.

    Called by :func:`main` once every run has finished. Performs no I/O.

    Args:
        accuracy: Per-increment test accuracy on the private half, keyed by
            ``(system, seed, replicate)``.
        seconds: Sum of the per-increment seconds of each run, same keys.
        systems: Supplied systems, including the reference system.
        evaluation_seeds: The evaluation seeds.
        replicates: Runs per system and seed that were made.
        late_start: Zero-based index of the first late increment.

    Returns:
        ``late_mean_by_system`` (replicate 0, averaged over seeds),
        ``l_best`` (their maximum, never below the reference system's zero),
        ``margin``, ``base_seconds`` (every timed run of the base system) and
        ``time_limit_seconds`` (1.5 times the slowest of them).

    Raises:
        KeyError: A required run is missing from the inputs.
    """
    by_system: dict[str, float] = {}
    cells: list[list[float]] = []
    for system in systems:
        per_seed: list[float] = []
        for seed in evaluation_seeds:
            reference = accuracy[(REFERENCE_SYSTEM, seed, 0)]
            values = [
                late_mean(accuracy[(system, seed, copy)], reference, late_start)
                for copy in range(replicates)
            ]
            per_seed.append(values[0])
            cells.append(values)
        by_system[system] = sum(per_seed) / len(per_seed)
    base_seconds = [
        seconds[("base", seed, copy)]
        for seed in evaluation_seeds
        for copy in range(replicates)
    ]
    return {
        "late_mean_by_system": by_system,
        "l_best": max(0.0, *by_system.values()),
        "margin": noise_margin(cells, len(evaluation_seeds)),
        "base_seconds": base_seconds,
        "time_limit_seconds": TIME_FACTOR * max(base_seconds),
    }


def read_run(path: Path) -> tuple[list[float | None], float] | None:
    """Read the test accuracies and total seconds of a result file.

    Called to decide whether a job can be skipped and to collect finished
    runs for :func:`calibrate`.

    Args:
        path: A file written by the harness's result writer.

    Returns:
        Per-increment test accuracy and the summed seconds, or ``None`` when
        the file is missing or unreadable.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        increments = record["increments"]
        return (
            [item["test_accuracy"] for item in increments],
            float(sum(item["seconds"] for item in increments)),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_complete(path: Path, increments: int) -> bool:
    """Tell whether a result file already covers the whole run.

    Args:
        path: Result file of a job.
        increments: Number of increments of the problem.

    Returns:
        True when the file holds a test accuracy for every increment.
    """
    run = read_run(path)
    return (
        run is not None
        and len(run[0]) == increments
        and all(value is not None for value in run[0])
    )


def evaluation_seeds(path: Path, count: int | None) -> list[int]:
    """Load the evaluation seeds, drawing and storing them on first use.

    The seeds are drawn from the operating system's random source and
    written only to ``path`` under ``tests/private``, so they never appear
    in Git or in the agent image and a resumed campaign reuses them.

    Args:
        path: ``tests/private/seeds.json``.
        count: Requested number of seeds; ``None`` accepts whatever is
            stored, or the default when nothing is.

    Returns:
        Distinct seeds in ``[SEED_FLOOR, SEED_CEILING)``, in stored order.

    Raises:
        ValueError: Stored seeds exist and their number differs from ``count``.
        OSError: The file cannot be written.
    """
    if path.is_file():
        stored = [int(seed) for seed in json.loads(path.read_text("utf-8"))["seeds"]]
        if count is not None and count != len(stored):
            raise ValueError(
                f"{path} holds {len(stored)} seeds, not {count}; delete it and "
                "every evaluation-seed run to start over"
            )
        return stored
    drawn: list[int] = []
    while len(drawn) < (count or DEFAULT_EVALUATION_SEEDS):
        seed = SEED_FLOOR + secrets.randbelow(SEED_CEILING - SEED_FLOOR)
        if seed not in drawn:
            drawn.append(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"seeds": drawn}) + "\n", encoding="utf-8")
    return drawn


def run_one(args: argparse.Namespace) -> int:
    """Run a single job in this process; the ``--run-one`` entry point.

    Started by :func:`launch` in a process of its own because the session
    seeds PyTorch's global generator, which threads would share. Writes the
    result file after every increment, as the harness's command line does.

    Args:
        args: Parsed options; ``system``, ``seed``, ``half``, ``device`` and
            ``output`` describe the job.

    Returns:
        Zero when the run finished, one when the learner process failed.
    """
    import torch
    from incremental_cifar import data, results, session

    overrides = spec_overrides(args.spec_json, args.synthetic)
    spec = problem_spec(overrides)
    paths = task_paths(args.task_root.resolve())
    if args.synthetic:
        both = data.synthetic_arrays(spec, 2 * args.test_per_class, seed=0)
        cut = spec.num_classes * args.test_per_class
        part = slice(0, cut) if args.half == "public" else slice(cut, None)
        arrays = replace(
            both,
            test_images=both.test_images[part],
            test_labels=both.test_labels[part],
        )
    else:
        root = paths.public_data if args.half == "public" else paths.private_data
        arrays = data.load_cifar100(root)
    reference = f"incremental_cifar.baselines:{args.system}"
    order = tuple(int(c) for c in data.class_order(args.seed, spec.num_classes))
    done: list[session.IncrementRecord] = []

    def save(record: session.IncrementRecord, state: dict[str, torch.Tensor]) -> None:
        done.append(record)
        results.write_result(
            args.output,
            session.RunResult(args.seed, order, tuple(done)),
            spec,
            reference,
        )

    try:
        session.run(
            session.LearnerProcess(learner=reference, device=args.device),
            arrays,
            spec,
            args.seed,
            torch.device(args.device),
            None,
            None,
            save,
        )
    except session.LearnerError as error:
        print(f"{args.system} seed {args.seed}: {error}", file=sys.stderr)
        return 1
    return 0


def launch(job: Job, device: str, args: argparse.Namespace, log_root: Path) -> int:
    """Start one job as a child process on a device and wait for it.

    Called from a worker thread of :func:`run_jobs`. The child's output goes
    to a log file under the Git-ignored experiment directory.

    Args:
        job: The run to make.
        device: Device string for the learner and for measurement.
        args: The parent's parsed options, forwarded to the child.
        log_root: Directory for log files; created when missing.

    Returns:
        The child's exit status.
    """
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--run-one",
        "--task-root",
        str(args.task_root),
        "--system",
        job.system,
        "--seed",
        str(job.seed),
        "--half",
        job.half,
        "--device",
        device,
        "--output",
        str(job.output),
        "--test-per-class",
        str(args.test_per_class),
    ]
    if args.synthetic:
        command.append("--synthetic")
    if args.spec_json is not None:
        command += ["--spec-json", args.spec_json]
    log_root.mkdir(parents=True, exist_ok=True)
    log = log_root / f"{job.half}-r{job.replicate}-{job.system}-seed{job.seed}.log"
    with log.open("w", encoding="utf-8") as handle:
        return subprocess.run(
            command, check=False, stdout=handle, stderr=handle
        ).returncode


def run_jobs(
    jobs: Sequence[Job], devices: Sequence[str], args: argparse.Namespace, logs: Path
) -> list[Job]:
    """Run jobs in parallel, at most one per listed device at a time.

    Args:
        jobs: Runs still to make.
        devices: Device strings; a device listed twice runs two jobs at once.
        args: Parsed options forwarded to each child.
        logs: Directory for the children's log files.

    Returns:
        The jobs whose child exited with a non-zero status.
    """
    free: queue.Queue[str] = queue.Queue()
    for device in devices:
        free.put(device)

    def work(job: Job) -> int:
        device = free.get()
        try:
            print(
                f"start {job.half} {job.system} seed {job.seed} on {device}", flush=True
            )
            return launch(job, device, args, logs)
        finally:
            free.put(device)

    with ThreadPoolExecutor(max_workers=len(devices)) as pool:
        statuses = list(pool.map(work, jobs))
    return [job for job, status in zip(jobs, statuses) if status != 0]


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser for the campaign options and the internal ``--run-one`` mode.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--task-root", type=Path, default=TASK_ROOT)
    parser.add_argument(
        "--devices",
        default=None,
        help="comma-separated devices, one run each at a time; default: every "
        "visible GPU, or cpu with --synthetic",
    )
    parser.add_argument("--systems", nargs="+", default=list(SYSTEMS))
    parser.add_argument(
        "--public-seeds", type=int, nargs="*", default=list(PUBLIC_SEEDS)
    )
    parser.add_argument(
        "--evaluation-seeds",
        type=int,
        default=None,
        help=f"how many evaluation seeds to draw (default {DEFAULT_EVALUATION_SEEDS})",
    )
    parser.add_argument(
        "--replicates",
        type=int,
        default=1,
        help="runs per system and evaluation seed; above 1 estimates the noise margin",
    )
    parser.add_argument("--late-start", type=int, default=LATE_START)
    parser.add_argument("--test-per-class", type=int, default=TEST_PER_CLASS)
    parser.add_argument("--spec-json", default=None, help="ProblemSpec overrides")
    parser.add_argument(
        "--synthetic", action="store_true", help="generated images, for checks only"
    )
    parser.add_argument("--run-one", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--system", help=argparse.SUPPRESS)
    parser.add_argument("--seed", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--half", choices=("public", "private"), help=argparse.SUPPRESS)
    parser.add_argument("--device", help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the missing jobs, then write the grader configuration.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        Zero when every run exists and the configuration was written; one
        when a run failed, in which case no configuration is written.

    Raises:
        ValueError: An option is inconsistent with the problem or with
            stored evaluation seeds.
    """
    args = build_parser().parse_args(argv)
    if args.run_one:
        return run_one(args)
    paths = task_paths(args.task_root.resolve())
    overrides = spec_overrides(args.spec_json, args.synthetic)
    spec = problem_spec(overrides)
    if not 0 <= args.late_start < spec.num_increments:
        raise ValueError("--late-start is outside the run")
    if args.replicates < 1 or REFERENCE_SYSTEM not in args.systems:
        raise ValueError("need --replicates >= 1 and the reference system")
    if "base" not in args.systems:
        raise ValueError("the base system is required to calibrate the time limit")
    if args.devices is not None:
        devices = [device for device in args.devices.split(",") if device]
    elif args.synthetic:
        devices = ["cpu"]
    else:
        import torch

        devices = [f"cuda:{index}" for index in range(torch.cuda.device_count())]
    if not devices:
        raise ValueError("no device: pass --devices")

    seeds = evaluation_seeds(paths.private_root / "seeds.json", args.evaluation_seeds)
    if set(seeds) & set(args.public_seeds):
        raise ValueError("an evaluation seed equals a public seed")
    jobs = plan_jobs(paths, args.systems, args.public_seeds, seeds, args.replicates)
    pending = [job for job in jobs if not is_complete(job.output, spec.num_increments)]
    print(
        f"{len(jobs) - len(pending)} runs present, {len(pending)} to make", flush=True
    )
    failed = run_jobs(pending, devices, args, paths.experiment / "reference_logs")
    if failed:
        for job in failed:
            print(f"failed: {job.half} {job.system} seed {job.seed}", file=sys.stderr)
        return 1

    accuracy: dict[tuple[str, int, int], list[float]] = {}
    seconds: dict[tuple[str, int, int], float] = {}
    for job in jobs:
        if job.half == "private":
            values, total = read_run(job.output)  # type: ignore[misc]
            accuracy[(job.system, job.seed, job.replicate)] = values  # type: ignore[assignment]
            seconds[(job.system, job.seed, job.replicate)] = total
    numbers = calibrate(
        accuracy, seconds, args.systems, seeds, args.replicates, args.late_start
    )
    if args.replicates == 1:
        print(
            "warning: --replicates 1 gives no noise estimate; margin is 0. "
            "Rerun with --replicates 2 or more before release.",
            file=sys.stderr,
        )
    config = {
        "seeds": seeds,
        "spec": overrides,
        "late_start": args.late_start,
        "reference_system": REFERENCE_SYSTEM,
        "l_best": numbers["l_best"],
        "margin": numbers["margin"],
        "range": RANGE_POINTS,
        "time_limit_seconds": numbers["time_limit_seconds"],
        "devices": devices,
        "test_per_class": args.test_per_class,
    }
    paths.config.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    (paths.private_root / "calibration.json").write_text(
        json.dumps(
            {**numbers, "replicates": args.replicates, "systems": list(args.systems)},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({key: config[key] for key in config if key != "seeds"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
