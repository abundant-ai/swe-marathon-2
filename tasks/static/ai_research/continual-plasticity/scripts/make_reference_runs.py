"""Run the supplied systems and calibrate the grader's private configuration.

Author-side driver for a GPU machine; it is never shipped. After
``prepare_data.py`` has staged the data it

1. runs every supplied system for the public seeds on the public test half,
   writing ``environment/resources/reference_runs/<system>/seed<N>.json``;
2. draws the evaluation seeds at random (stored only under ``tests/private``)
   and runs the pass system, continual backpropagation, for them on the
   private half, writing ``tests/private/reference/<system>/seed<N>.json``;
3. repeats those private runs ``--replicates - 1`` more times to estimate
   run-to-run noise;
4. writes ``tests/private/config.json`` and, beside it, ``calibration.json``
   with the numbers the configuration was derived from.

The grader's reward is the submission's own late accuracy. The stored runs of
the pass system only set the pass mark ``A_pass``. ``pass_margin`` is two
standard errors of the difference between two such means, the submission's
and the pass system's: ``2 * sqrt(2 * variance / seeds)``, with the
run-to-run variance pooled within seeds. The time limit is 1.5 times the
slowest ``base`` run, by the sum of its per-increment seconds, times 1.10 for
variation between machines and between runs.

The problem is the harness default, ``TASK_SPEC``: 20 epochs per increment,
where the paper trains 200. The supplied systems keep the paper's
hyperparameters, which were tuned for the long run.

One run occupies one device; runs proceed in parallel across ``--devices``.
The command is resumable: a result file that already holds every increment of
the same seed and problem is kept, so rerun the same command after an
interruption. A result file of another seed or problem is never overwritten;
the command stops and names it. ``--synthetic`` swaps CIFAR-100 for generated
images and ``--spec-json`` shrinks the problem, which lets the checks
exercise the whole flow on a CPU in seconds; both require ``--task-root`` to
name a scratch copy, never the maintained task directory.
"""

import argparse
import json
import math
import os
import queue
import secrets
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING

from task_paths import (
    PASS_SYSTEM,
    PUBLIC_SEEDS,
    SYSTEMS,
    TASK_ROOT,
    TIMED_SYSTEM,
    TaskPaths,
    task_paths,
)

sys.path.insert(0, str(task_paths().harness.parent))

if TYPE_CHECKING:
    from incremental_cifar.spec import ProblemSpec

LATE_START = 8
# CPU threads per run. The grader fixes the same number for the seed process
# and the learner process (``THREADS_PER_PROCESS`` in
# ``tests/verifier/isolation.py``), so the runs behind the time limit are
# timed under the conditions a graded run meets.
THREADS_PER_RUN = 4
THREAD_VARIABLES = (
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)
# The published limit: a run may take 1.5 times the base learner's time, both
# timed as the sum of the per-increment seconds a result file records.
TIME_FACTOR = 1.5
# The same code does not take exactly the same time on another machine of the
# same type, or twice on one machine, so the enforced limit is 10% above the
# published one. The grader
# compares the same sum of seconds; wall time is only its backstop, and it
# adds its own allowance for that.
TIME_SLACK = 1.10
TEST_PER_CLASS = 50
DEFAULT_EVALUATION_SEEDS = 4
# Evaluation seeds are drawn from [0, 2**63), too many values to enumerate.
SEED_BITS = 63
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
        The overrides; empty for the task's problem.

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
        overrides: Field values replacing the task's; JSON lists become
            tuples. Empty for the task's problem.

    Returns:
        The task's specification with the overrides applied.

    Raises:
        ValueError: A key is not a ProblemSpec field, or the values do not
            form a valid problem.
    """
    from incremental_cifar.spec import TASK_SPEC

    unknown = set(overrides) - {field.name for field in fields(TASK_SPEC)}
    if unknown:
        raise ValueError(f"unknown ProblemSpec fields: {sorted(unknown)}")
    return replace(
        TASK_SPEC,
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

    Called by :func:`main`. Performs no I/O. The pass system's
    evaluation-seed runs come first, then the public runs, then the noise
    replicates, so an interrupted campaign has the grader's inputs first.

    Args:
        paths: Locations inside the task directory.
        systems: Supplied systems to run on the public seeds.
        public_seeds: Seeds measured on the public half.
        evaluation_seeds: Seeds measured on the private half, for the pass
            system only.
        replicates: Runs of the pass system per evaluation seed, at least one.

    Returns:
        One job per public system and seed, and one per evaluation seed and
        replicate of the pass system.
    """
    jobs = [
        Job(
            PASS_SYSTEM,
            seed,
            "private",
            0,
            reference_file(paths, "private", PASS_SYSTEM, seed),
        )
        for seed in evaluation_seeds
    ]
    jobs += [
        Job(system, seed, "public", 0, reference_file(paths, "public", system, seed))
        for seed in public_seeds
        for system in systems
    ]
    jobs += [
        Job(
            PASS_SYSTEM,
            seed,
            "private",
            copy,
            replicate_file(paths, copy, PASS_SYSTEM, seed),
        )
        for copy in range(1, replicates)
        for seed in evaluation_seeds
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


def late_mean(run: Sequence[float], late_start: int) -> float:
    """Average one run's test accuracy over the late increments, in percent.

    Called by :func:`late_accuracy`. Performs no I/O.

    Args:
        run: Test accuracy in [0, 1] of one run at every increment.
        late_start: Zero-based index of the first late increment.

    Returns:
        100 times the mean accuracy over increments ``late_start`` onwards.

    Raises:
        ValueError: The run has no late increment.
    """
    if not 0 <= late_start < len(run):
        raise ValueError("the run has no late increment")
    late = run[late_start:]
    return math.fsum(100.0 * value for value in late) / len(late)


def late_accuracy(runs: Sequence[Sequence[float]], late_start: int) -> float:
    """Compute ``A`` for a set of runs, as the grader does.

    Called by :func:`calibrate`. Performs no I/O.

    Args:
        runs: Per-increment test accuracy in [0, 1], one sequence per seed.
        late_start: Zero-based index of the first late increment.

    Returns:
        The mean over seeds of each run's late mean, in percent (0 to 100).

    Raises:
        ValueError: There are no runs, or one has no late increment.
    """
    if not runs:
        raise ValueError("no runs")
    return math.fsum(late_mean(run, late_start) for run in runs) / len(runs)


def noise_margin(cells: Sequence[Sequence[float]]) -> float:
    """Estimate two standard errors of ``A_sub - A_pass`` from repeated runs.

    Called by :func:`calibrate`. Each cell holds the late means of repeated
    runs of the pass system on one evaluation seed. The within-cell variances
    are pooled into one run-to-run variance. ``A``, a mean over one run per
    seed, has variance ``variance / number of seeds``. The grader compares
    two such means on the same seeds, the submission's and the stored one,
    and both are noisy, so their difference has twice that variance. The
    submission's run-to-run variance is taken to equal the pass system's.

    Args:
        cells: Late means in percent, one cell per evaluation seed. Cells
            with fewer than two values carry no information.

    Returns:
        ``2 * sqrt(2 * variance / number of seeds)``, in percentage points;
        zero when no cell has two values.

    Raises:
        ValueError: ``cells`` is empty.
    """
    if not cells:
        raise ValueError("no evaluation seeds")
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
    return 2.0 * math.sqrt(2.0 * squares / freedom / len(cells))


def calibrate(
    accuracy: Mapping[tuple[int, int], Sequence[float]],
    timed_seconds: Sequence[float],
    evaluation_seeds: Sequence[int],
    replicates: int,
    late_start: int,
) -> dict[str, object]:
    """Derive the pass mark's noise margin and the time limit.

    Called by :func:`main` once every run has finished. Performs no I/O.

    Args:
        accuracy: Per-increment test accuracy of the pass system on the
            private half, keyed by ``(seed, replicate)``.
        timed_seconds: Total seconds of every finished ``base`` run.
        evaluation_seeds: The evaluation seeds.
        replicates: Runs of the pass system per seed that were made.
        late_start: Zero-based index of the first late increment.

    Returns:
        ``a_pass`` (``A`` of replicate 0, the runs the grader reads),
        ``a_pass_by_seed``, ``a_by_replicate``, ``pass_margin`` (two standard
        errors of the difference of two such means, from
        :func:`noise_margin`), ``base_seconds``, ``slowest_base_seconds``,
        ``published_limit_seconds`` (``TIME_FACTOR`` times the slowest base
        run) and ``time_limit_seconds`` (that times ``TIME_SLACK``, the
        limit the grader enforces).

    Raises:
        KeyError: A required run is missing from ``accuracy``.
        ValueError: There is no evaluation seed or no timed run.
    """
    if not timed_seconds:
        raise ValueError("no base run to time")
    cells = [
        [late_mean(accuracy[(seed, copy)], late_start) for copy in range(replicates)]
        for seed in evaluation_seeds
    ]
    slowest = max(timed_seconds)
    return {
        "a_pass": late_accuracy(
            [accuracy[(seed, 0)] for seed in evaluation_seeds], late_start
        ),
        "a_pass_by_seed": {
            str(seed): cell[0] for seed, cell in zip(evaluation_seeds, cells)
        },
        "a_by_replicate": [
            late_accuracy(
                [accuracy[(seed, copy)] for seed in evaluation_seeds], late_start
            )
            for copy in range(replicates)
        ],
        "pass_margin": noise_margin(cells),
        "base_seconds": list(timed_seconds),
        "slowest_base_seconds": slowest,
        "published_limit_seconds": TIME_FACTOR * slowest,
        "time_limit_seconds": TIME_FACTOR * slowest * TIME_SLACK,
    }


def spec_constants(spec: "ProblemSpec") -> dict[str, object]:
    """Return a problem's constants as a result file records them.

    Args:
        spec: The problem of a campaign.

    Returns:
        The fields of ``spec`` after a JSON round trip, so tuples are lists.
    """
    return json.loads(json.dumps(asdict(spec)))


def stored_identity(path: Path) -> tuple[object, object] | None:
    """Read which seed and problem a result file belongs to.

    Args:
        path: A file that may hold a result.

    Returns:
        The stored ``seed`` and ``spec``, or ``None`` when the file is
        missing or is not a JSON object.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    return record.get("seed"), record.get("spec")


def read_run(
    path: Path, seed: int, constants: Mapping[str, object]
) -> tuple[list[float | None], float] | None:
    """Read the test accuracies and total seconds of one job's result file.

    Called to decide whether a job can be skipped and to collect finished
    runs for :func:`calibrate`.

    Args:
        path: A file written by the harness's result writer.
        seed: The seed of the job.
        constants: The campaign's problem, from :func:`spec_constants`.

    Returns:
        Per-increment test accuracy and the summed seconds, or ``None`` when
        the file is missing, unreadable, or records another seed or another
        problem.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["seed"] != seed or record["spec"] != constants:
            return None
        increments = record["increments"]
        return (
            [item["test_accuracy"] for item in increments],
            float(sum(item["seconds"] for item in increments)),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_complete(path: Path, seed: int, spec: "ProblemSpec") -> bool:
    """Tell whether a result file already covers the whole run of a job.

    Args:
        path: Result file of a job.
        seed: The seed of the job.
        spec: The campaign's problem.

    Returns:
        True when the file records this seed and this problem and holds a
        test accuracy for every increment.
    """
    run = read_run(path, seed, spec_constants(spec))
    return (
        run is not None
        and len(run[0]) == spec.num_increments
        and all(value is not None for value in run[0])
    )


def foreign_outputs(jobs: Sequence[Job], spec: "ProblemSpec") -> list[Path]:
    """Find result files a campaign would replace with runs of something else.

    Called by :func:`main` before any run starts. A job's output that exists
    and records another seed or another problem belongs to a different
    campaign, possibly hundreds of GPU-hours of it, so it is never
    overwritten. A partial file of the same seed and problem is this
    campaign's own interrupted run and may be redone.

    Args:
        jobs: Every job of the campaign.
        spec: The campaign's problem.

    Returns:
        The outputs that hold a result of another seed or problem. Files
        that are not JSON objects are not listed.
    """
    constants = spec_constants(spec)
    return [
        job.output
        for job in jobs
        if (found := stored_identity(job.output)) is not None
        and found != (job.seed, constants)
    ]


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
        Distinct seeds in ``[0, 2**SEED_BITS)``, in stored order.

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
        seed = secrets.randbits(SEED_BITS)
        if seed not in drawn and seed not in PUBLIC_SEEDS:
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


def run_environment(base: Mapping[str, str]) -> dict[str, str]:
    """Build the environment of one run with the grader's thread counts.

    Called by :func:`launch`.

    Args:
        base: The parent's environment.

    Returns:
        A copy of ``base`` with every thread-count variable set to
        ``THREADS_PER_RUN``, whatever the parent had.
    """
    return {**base, **dict.fromkeys(THREAD_VARIABLES, str(THREADS_PER_RUN))}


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
            command,
            check=False,
            stdout=handle,
            stderr=handle,
            env=run_environment(os.environ),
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


def grader_devices(
    option: str | None, task_root: Path, run_devices: Sequence[str], synthetic: bool
) -> list[str]:
    """Decide the device list written to the grader configuration.

    Called by :func:`main`. The grader runs one evaluation seed per listed
    device, inside its own container, so the list describes that container
    and not the calibration machine.

    Args:
        option: The ``--grader-devices`` value, comma-separated, or ``None``.
        task_root: The task directory, whose ``task.toml`` gives the number
            of GPUs of the grader's container.
        run_devices: The devices this campaign runs on.
        synthetic: Whether this is a CPU run for the checks.

    Returns:
        ``option`` split at commas; without it, ``run_devices`` for a
        synthetic campaign and otherwise ``cuda:0`` to ``cuda:<gpus - 1>``.

    Raises:
        ValueError: The list is empty, repeats an accelerator, or
            ``task.toml`` is needed and does not give a positive GPU count.
        OSError: ``task.toml`` is needed and cannot be read.
    """
    if option is not None:
        devices = [device for device in option.split(",") if device]
    elif synthetic:
        devices = list(run_devices)
    else:
        config = tomllib.loads((task_root / "task.toml").read_text(encoding="utf-8"))
        gpus = config.get("verifier", {}).get("environment", {}).get("gpus", 0)
        if not isinstance(gpus, int) or gpus < 1:
            raise ValueError("task.toml: [verifier.environment] gpus must be positive")
        devices = [f"cuda:{index}" for index in range(gpus)]
    accelerators = [device for device in devices if device != "cpu"]
    if not devices or len(set(accelerators)) != len(accelerators):
        raise ValueError("--grader-devices must name each accelerator once")
    return devices


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser for the campaign options and the internal ``--run-one`` mode.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--task-root",
        type=Path,
        default=None,
        help="task directory to write into; default: the maintained one. "
        "Required, and not the maintained one, with --synthetic or --spec-json",
    )
    parser.add_argument(
        "--devices",
        default=None,
        help="comma-separated devices, one run each at a time; default: every "
        "visible GPU, or cpu with --synthetic",
    )
    parser.add_argument(
        "--grader-devices",
        default=None,
        help="comma-separated devices written to config.json, as the grader's "
        "container sees them; default: cuda:0.. up to [verifier.environment] gpus "
        "in task.toml, or the --devices list with --synthetic",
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
        default=2,
        help="runs of the pass system per evaluation seed; at least 2 are needed "
        "to estimate pass_margin",
    )
    parser.add_argument(
        "--allow-zero-margin",
        action="store_true",
        help="write pass_margin 0 when it cannot be estimated; package.py "
        "refuses such a configuration",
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
        Zero when every run exists and the configuration was written. One
        when a run failed, when the pass mark is not strictly between 0 and
        100, or when the noise margin came out zero without
        ``--allow-zero-margin``; no configuration is written then.

    Raises:
        ValueError: An option is inconsistent with the problem, with stored
            evaluation seeds, or would leave ``pass_margin`` unestimated;
            ``--synthetic`` or ``--spec-json`` is aimed at the maintained
            task directory; or an existing result file records another seed
            or problem than the job that would write it.
    """
    args = build_parser().parse_args(argv)
    reduced = args.synthetic or args.spec_json is not None
    if reduced and (
        args.task_root is None or args.task_root.resolve() == TASK_ROOT.resolve()
    ):
        raise ValueError(
            "--synthetic and --spec-json are for checks: pass --task-root with a "
            "scratch copy, not the maintained task directory"
        )
    args.task_root = (args.task_root or TASK_ROOT).resolve()
    if args.run_one:
        return run_one(args)
    paths = task_paths(args.task_root)
    overrides = spec_overrides(args.spec_json, args.synthetic)
    spec = problem_spec(overrides)
    if not 0 <= args.late_start < spec.num_increments:
        raise ValueError("--late-start is outside the run")
    if args.replicates < 1:
        raise ValueError("--replicates must be at least 1")
    if args.replicates < 2 and not args.allow_zero_margin:
        raise ValueError(
            "--replicates 1 gives no noise estimate, so pass_margin would be 0; "
            "use --replicates 2 or more, or pass --allow-zero-margin"
        )
    if TIMED_SYSTEM not in args.systems or not args.public_seeds:
        raise ValueError(
            f"the {TIMED_SYSTEM} system and a public seed are required to "
            "calibrate the time limit"
        )
    if args.devices is not None:
        devices = [device for device in args.devices.split(",") if device]
    elif args.synthetic:
        devices = ["cpu"]
    else:
        import torch

        devices = [f"cuda:{index}" for index in range(torch.cuda.device_count())]
    if not devices:
        raise ValueError("no device: pass --devices")
    graded_on = grader_devices(args.grader_devices, paths.root, devices, args.synthetic)
    if len(graded_on) != len(devices):
        print(
            f"warning: {len(devices)} runs at a time here, {len(graded_on)} in the "
            "grader; time the base system under the grader's load before release.",
            file=sys.stderr,
        )

    seeds = evaluation_seeds(paths.private_root / "seeds.json", args.evaluation_seeds)
    if set(seeds) & set(args.public_seeds):
        raise ValueError("an evaluation seed equals a public seed")
    jobs = plan_jobs(paths, args.systems, args.public_seeds, seeds, args.replicates)
    foreign = foreign_outputs(jobs, spec)
    if foreign:
        raise ValueError(
            "these result files record another seed or another problem and will "
            "not be overwritten; move them away to run this campaign:\n"
            + "\n".join(str(path) for path in foreign)
        )
    pending = [job for job in jobs if not is_complete(job.output, job.seed, spec)]
    print(
        f"{len(jobs) - len(pending)} runs present, {len(pending)} to make", flush=True
    )
    failed = run_jobs(pending, devices, args, paths.experiment / "reference_logs")
    if failed:
        for job in failed:
            print(f"failed: {job.half} {job.system} seed {job.seed}", file=sys.stderr)
        return 1

    accuracy: dict[tuple[int, int], list[float]] = {}
    timed: list[float] = []
    public_runs: dict[str, list[list[float]]] = {}
    constants = spec_constants(spec)
    for job in jobs:
        values, total = read_run(job.output, job.seed, constants)  # type: ignore[misc]
        if job.half == "private":
            accuracy[(job.seed, job.replicate)] = values  # type: ignore[assignment]
        else:
            public_runs.setdefault(job.system, []).append(values)  # type: ignore[arg-type]
            if job.system == TIMED_SYSTEM:
                timed.append(total)
    numbers = calibrate(accuracy, timed, seeds, args.replicates, args.late_start)
    if not 0.0 < numbers["a_pass"] < 100.0:  # type: ignore[operator]
        print(
            f"A_pass is {numbers['a_pass']}; the grader needs it strictly between "
            "0 and 100. No configuration written.",
            file=sys.stderr,
        )
        return 1
    if numbers["pass_margin"] <= 0.0 and not args.allow_zero_margin:  # type: ignore[operator]
        print(
            "the replicates agree exactly, so pass_margin is 0. No configuration "
            "written; pass --allow-zero-margin to write it anyway.",
            file=sys.stderr,
        )
        return 1
    config = {
        "seeds": seeds,
        "spec": overrides,
        "late_start": args.late_start,
        "pass_system": PASS_SYSTEM,
        "pass_margin": numbers["pass_margin"],
        "time_limit_seconds": numbers["time_limit_seconds"],
        "devices": graded_on,
        "test_per_class": args.test_per_class,
    }
    paths.config.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    (paths.private_root / "calibration.json").write_text(
        json.dumps(
            {
                **numbers,
                "time_factor": TIME_FACTOR,
                "time_slack": TIME_SLACK,
                "replicates": args.replicates,
                "systems": list(args.systems),
                "run_devices": devices,
                "public_late_accuracy_by_system": {
                    system: late_accuracy(runs, args.late_start)
                    for system, runs in public_runs.items()
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({key: config[key] for key in config if key != "seeds"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
