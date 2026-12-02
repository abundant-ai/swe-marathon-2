"""Reference solution driver: install the learner, run it, and write the records.

The learner is the paper's continual backpropagation. Steps, in order:

1. Copy the learner package next to this file into ``<app>/learner``.
2. Run it at full length for each seed with the harness's documented ``run``
   command, one run per device.
3. Write ``results/summary.json`` with the harness's ``summarize`` command.
4. Write ``REPORT.md`` and ``dev/PROGRESS.md`` from the result files.

Every number in the report is read from a result file: the learner's from the
files this invocation wrote, the supplied systems' from the reference runs
shipped with the harness. The learner's mean over the late increments is the
``late_mean_test_accuracy`` the harness wrote to ``results/summary.json``.
Nothing is carried in from elsewhere.
"""

from __future__ import annotations

import argparse
import datetime
import json
import queue
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

SOLUTION = Path(__file__).resolve().parent
SUPPLIED = (
    "retrained",
    "base",
    "head_resetting",
    "shrink_and_perturb",
    "continual_backprop",
)
LATE_FROM = 8  # zero-based index of increment 9, the first with 45 classes
FULL_EPOCHS = 200
FULL_INCREMENTS = 20
Record = dict[str, object]


@dataclass
class Job:
    """One harness run.

    Attributes:
        name: Label used in the progress log.
        seed: Seed of the run.
        output: Result file.
        command: The command line, filled in when the job starts.
        started: Start time, ISO format.
        finished: End time, ISO format.
        status: Exit status of the command.
    """

    name: str
    seed: int
    output: Path
    command: list[str] = field(default_factory=list)
    started: str = ""
    finished: str = ""
    status: int | None = None


def now() -> str:
    """Return the current UTC time to the second, ISO format."""
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def install(app: Path) -> None:
    """Replace ``<app>/learner`` with the learner's Python files.

    Args:
        app: The workspace root.
    """
    target = app / "learner"
    target.mkdir(parents=True, exist_ok=True)
    for stale in target.glob("*.py"):
        stale.unlink()
    for source in sorted((SOLUTION / "learner").glob("*.py")):
        shutil.copyfile(source, target / source.name)


def devices(requested: list[str] | None) -> list[str]:
    """Choose the devices to run on.

    Args:
        requested: Devices named on the command line, or ``None``.

    Returns:
        The requested devices, else every visible GPU, else the CPU.
    """
    if requested:
        return requested
    import torch

    count = torch.cuda.device_count()
    return [f"cuda:{index}" for index in range(count)] or ["cpu"]


def run_command(job: Job, args: argparse.Namespace, device: str) -> list[str]:
    """Build the harness command for one run.

    Args:
        job: The run.
        args: Parsed options: app, data, epochs and increments.
        device: Device the run uses.

    Returns:
        The documented ``run`` command with the device added, and with the
        dataset and length options only when they were overridden.
    """
    command = [
        sys.executable, "-m", "incremental_cifar", "run",
        "--learner", "learner:make_learner", "--path", str(args.app),
        "--seed", str(job.seed), "--output", str(job.output), "--device", device,
    ]  # fmt: skip
    if args.data is not None:
        command += ["--data", str(args.data)]
    if args.epochs is not None:
        command += ["--epochs-per-increment", str(args.epochs)]
    if args.increments is not None:
        command += ["--increments", str(args.increments)]
    return command


def run_jobs(jobs: list[Job], args: argparse.Namespace, progress: Path) -> None:
    """Run the jobs, one at a time per device, logging each one as it ends.

    Args:
        jobs: Runs to perform; earlier jobs get a device first.
        args: Parsed options: app, data, epochs, increments and devices.
        progress: The progress log, appended to as each job ends.
    """
    available = devices(args.devices)
    free: queue.Queue[str] = queue.Queue()
    for device in available:
        free.put(device)
    lock = threading.Lock()
    logs = args.app / "dev" / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    def work(job: Job) -> None:
        device = free.get()
        try:
            job.command = run_command(job, args, device)
            job.started = now()
            with (logs / f"{job.name}.log").open("w", encoding="utf-8") as log:
                job.status = subprocess.run(
                    job.command, stdout=log, stderr=subprocess.STDOUT, check=False
                ).returncode
            job.finished = now()
            with lock, progress.open("a", encoding="utf-8") as handle:
                handle.write(progress_entry(job))
        finally:
            free.put(device)

    with ThreadPoolExecutor(max_workers=len(available)) as pool:
        for outcome in [pool.submit(work, job) for job in jobs]:
            outcome.result()


def load(path: Path) -> Record | None:
    """Read a result file that holds at least one increment.

    Args:
        path: A file written by the harness's ``run`` command.

    Returns:
        The decoded record, or ``None`` when the file is missing or empty.
    """
    if not path.is_file():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    return record if record.get("increments") else None


def test_curve(record: Record) -> list[float]:
    """Return a run's test accuracy per increment, in percent."""
    return [100.0 * item["test_accuracy"] for item in record["increments"]]


def total_seconds(record: Record) -> float:
    """Return a run's training time: the sum of its increments' seconds."""
    return sum(item["seconds"] for item in record["increments"])


def comparable(run: Record, reference: Record | None) -> bool:
    """Report whether two runs can be paired: same problem, seed and length."""
    return (
        reference is not None
        and run["spec"] == reference["spec"]
        and run["seed"] == reference["seed"]
        and len(run["increments"]) == len(reference["increments"])
    )


def mean(values: list[float]) -> float:
    """Return the arithmetic mean, or NaN for an empty list."""
    return sum(values) / len(values) if values else float("nan")


def mean_curve(runs: dict[int, Record], seeds: list[int]) -> list[float]:
    """Average test accuracy over seeds, per increment.

    Args:
        runs: Result records by seed, all of the same length.
        seeds: The seeds to average over.

    Returns:
        Mean test accuracy in percent for each increment.
    """
    return [mean(list(column)) for column in zip(*(test_curve(runs[s]) for s in seeds))]


def summary_late_mean(app: Path, seeds: list[int]) -> float | None:
    """Read the learner's late mean from the harness's summary.

    Args:
        app: The workspace root.
        seeds: The seeds the report covers, in ascending order.

    Returns:
        ``late_mean_test_accuracy`` from ``results/summary.json``, in percent,
        or ``None`` when the summary is missing, covers other seeds, uses
        another late window or holds no late mean.
    """
    path = app / "results" / "summary.json"
    if not path.is_file():
        return None
    summary = json.loads(path.read_text(encoding="utf-8"))
    if sorted(summary.get("seeds", [])) != seeds:
        return None
    if summary.get("late_first_index") != LATE_FROM:
        return None
    return summary.get("late_mean_test_accuracy")


def progress_entry(job: Job) -> str:
    """Format one finished job for the progress log.

    Args:
        job: A job whose command has ended.

    Returns:
        A Markdown section with what the run tested, its configuration, its
        command, timing and measured accuracies.
    """
    record = load(job.output)
    lines = [
        f"## {job.name}",
        "",
        (
            "- Tested: continual backpropagation with the paper's settings, as delivered "
            "in `learner`."
        ),
        f"- Configuration: learner `learner:make_learner`, seed {job.seed}.",
        f"- Command: `{' '.join(job.command)}`",
        f"- Started {job.started}, finished {job.finished}, exit status {job.status}.",
    ]
    if record is None:
        lines.append("- Result: no increment finished; see `dev/logs`.")
    else:
        curve = test_curve(record)
        lines.append(
            f"- Result: {len(curve)} increments of "
            f"{record['spec']['epochs_per_increment']} epochs in "
            f"{total_seconds(record):.0f} s; test accuracy {curve[0]:.2f}% at the "
            f"first and {curve[-1]:.2f}% at the last; file `{job.output}`."
        )
    return "\n".join(lines) + "\n\n"


ALGORITHM = """\
## Algorithm

The learner is continual backpropagation from Dohare et al., "Loss of
plasticity in deep continual learning" (Nature, 2024), with the paper's
settings. It is the system the harness supplies as `continual_backprop`: the
package in `learner` states the three settings and builds the harness's
learner with them. Nothing was added or tuned.

The base system is SGD with momentum 0.9 and weight decay 5e-4 on
cross-entropy over the classes seen so far. The step size is 0.1 at the start
of every increment and is cut by 5x at epochs 60, 120 and 160. Validation
accuracy is read once per epoch, and each increment ends on the weights of its
best epoch.

Continual backpropagation adds unit replacement after every SGD step. A unit
is one output channel of one of the 17 convolutions on the network's main
path. Shortcut convolutions are left alone, as in the authors' code. For
every unit the learner keeps:

- an age, the number of steps since the unit was last initialised;
- a running activation magnitude, which grows each step by 0.01 times the
  unit's mean absolute activation over the mini-batch (decay rate 0.99).

A unit's utility is that magnitude times the mean absolute value of its
outgoing weights. A unit is mature once its age is above 1,000 steps. In each
layer that has a mature unit, 1e-5 of the layer's units are replaced per step;
the fraction accumulates, so a 64-channel layer replaces one unit about every
1,560 steps and a 512-channel layer one about every 195. The units replaced
are the mature ones with the lowest utility. Replacing a unit redraws its
incoming weights from the initial distribution, sets its bias and its outgoing
weights to zero, returns its batch norm to the initial state and restarts its
age.

### Why it works

This is the paper's argument; these runs do not test it separately. Under the
base system the share of units that are dead or nearly so grows as increments
accumulate, the stable rank of the representation falls, and the network
learns new classes less well than a freshly initialised one. Replacement
keeps a small, steady supply of freshly initialised units. Zero outgoing
weights mean a new unit does not disturb what the network already computes,
and the maturity threshold gives it time to become useful before it can be
replaced again.

### What the harness receives

Replacement edits the network's own parameters and batch-norm buffers in
place, so the state dict is always that of the plain ResNet-18. Ages and
magnitudes are kept by the learner and are not part of it.
"""


def results_section(
    ours: dict[int, Record],
    supplied: dict[str, dict[int, Record]],
    summarized: float | None,
) -> list[str]:
    """Write the results section from the loaded records.

    Args:
        ours: The learner's result records by seed.
        supplied: For each supplied system, its reference records by seed.
        summarized: The learner's late mean from the harness's summary, or
            ``None`` when the summary does not give it for these seeds.

    Returns:
        Markdown lines: per-increment accuracy of the learner and of each
        supplied system relative to ``retrained``, the mean over the late
        increments, per-seed values and run time.
    """
    out = ["## Results", ""]
    if not ours:
        return [*out, "No run of the learner finished an increment.", ""]
    lengths = {len(record["increments"]) for record in ours.values()}
    specs = {json.dumps(record["spec"], sort_keys=True) for record in ours.values()}
    if len(lengths) != 1 or len(specs) != 1:
        return [
            *out,
            (
                "The learner's runs differ in length or in problem constants, so they "
                "are not averaged. See the result files."
            ),
            "",
        ]
    seeds = sorted(ours)
    length = lengths.pop()
    first = ours[seeds[0]]
    epochs = first["spec"]["epochs_per_increment"]
    full = epochs == FULL_EPOCHS and length == FULL_INCREMENTS
    curve = mean_curve(ours, seeds)
    columns = {
        system: mean_curve(runs, seeds)
        for system, runs in supplied.items()
        if all(comparable(ours[s], runs.get(s)) for s in seeds)
    }
    retrained = columns.get("retrained")
    others = [name for name in columns if name != "retrained"]
    out += [
        f"Seeds {seeds}. "
        + (
            "All runs are full-length: 20 increments of 200 epochs."
            if full
            else f"These are NOT full-length runs: {length} increments of "
            f"{epochs} epochs."
        )
        + " The learner's numbers come from `results/learner/seed*.json`. The "
        "supplied systems' numbers come from the reference runs of the same seeds "
        "shipped with the harness; they were not rerun here.",
        "",
    ]
    if retrained is None:
        out += [
            (
                "No `retrained` reference run of the same seeds, problem and length was "
                "found, so accuracy relative to it is not reported."
            ),
            "",
            "| Increment | Classes | Learner test accuracy (%) |",
            "| --- | --- | --- |",
        ]
        out += [
            f"| {index + 1} | {item['num_classes']} | {curve[index]:.2f} |"
            for index, item in enumerate(first["increments"])
        ]
    else:
        out += [
            (
                "Test accuracy is in percent, averaged over the seeds. The other "
                "columns are test accuracy minus `retrained`, in percentage points."
            ),
            "",
            "| Increment | Classes | Learner test accuracy | Learner | "
            + " | ".join(f"`{name}`" for name in others)
            + " |",
            "| --- | --- | --- | --- | " + " | ".join("---" for _ in others) + " |",
        ]
        for index, item in enumerate(first["increments"]):
            cells = [f"{curve[index]:.2f}", f"{curve[index] - retrained[index]:+.2f}"]
            cells += [f"{columns[n][index] - retrained[index]:+.2f}" for n in others]
            out.append(
                f"| {index + 1} | {item['num_classes']} | " + " | ".join(cells) + " |"
            )
    out.append("")
    if length > LATE_FROM:
        out += late_section(curve, columns, length, summarized)
    out += [
        "Per seed:",
        "",
        (
            "| Seed | Mean test accuracy, all increments (%) | "
            "Mean from increment 9 (%) | Run time (s) |"
        ),
        "| --- | --- | --- | --- |",
    ]
    for seed in seeds:
        single = test_curve(ours[seed])
        late = f"{mean(single[LATE_FROM:]):.2f}" if length > LATE_FROM else "n/a"
        out.append(
            f"| {seed} | {mean(single):.2f} | {late} | "
            f"{total_seconds(ours[seed]):.0f} |"
        )
    out.append("")
    base_runs = supplied.get("base", {})
    if all(comparable(ours[s], base_runs.get(s)) for s in seeds):
        own = mean([total_seconds(ours[s]) for s in seeds])
        base = mean([total_seconds(base_runs[s]) for s in seeds])
        out += [
            (
                f"Mean run time is {own:.0f} s, against {base:.0f} s recorded in the "
                f"supplied `base` runs of the same seeds: a ratio of {own / base:.2f}. "
                "The two were not necessarily timed on the same GPU or alone on it."
            ),
            "",
        ]
    return out


def late_section(
    curve: list[float],
    columns: dict[str, list[float]],
    length: int,
    summarized: float | None,
) -> list[str]:
    """Write the comparison over the late increments.

    Args:
        curve: The learner's seed-averaged test accuracy per increment.
        columns: The same for each supplied system that could be paired.
        length: Number of increments covered, above ``LATE_FROM``.
        summarized: The learner's late mean from the harness's summary, or
            ``None`` when the summary does not give it for these seeds.

    Returns:
        Markdown lines with a table of mean test accuracy from increment 9
        on, a sentence naming where the learner's value comes from, and one
        comparing the learner with the supplied run of the same method.
    """
    own = mean(curve[LATE_FROM:]) if summarized is None else summarized
    out = [
        f"Mean test accuracy over increments 9 to {length}, from 45 classes on:",
        "",
        "| System | Source | Mean test accuracy (%) |",
        "| --- | --- | --- |",
        f"| learner | this delivery | {own:.2f} |",
    ]
    out += [
        f"| `{name}` | supplied reference runs | {mean(values[LATE_FROM:]):.2f} |"
        for name, values in columns.items()
    ]
    out += [
        "",
        (
            "The learner's value is `late_mean_test_accuracy` in "
            "`results/summary.json`."
            if summarized is not None
            else "The learner's value is computed from its result files, because "
            "`results/summary.json` does not give `late_mean_test_accuracy` for "
            "these seeds."
        ),
        (
            "The supplied systems' values are the same mean, computed from their "
            "reference runs."
        ),
    ]
    out.append("")
    if "continual_backprop" in columns:
        gap = own - mean(columns["continual_backprop"][LATE_FROM:])
        out += [
            (
                f"The learner is the same method as the supplied `continual_backprop` "
                f"and differs from its reference runs by {gap:+.2f} points over these "
                "increments. Both use the same seeds, class orders and mini-batches. "
                "Two runs of one method can still differ, because trained weights "
                "are not bit-for-bit reproducible on a GPU."
            ),
            "",
        ]
    return out


def ablation_section(
    ours: dict[int, Record], supplied: dict[str, dict[int, Record]]
) -> list[str]:
    """Write the section on which part of the algorithm matters.

    Args:
        ours: The learner's result records by seed.
        supplied: For each supplied system, its reference records by seed.

    Returns:
        Markdown lines. The only ablation reported is the supplied ``base``
        system, which is this learner with unit replacement off.
    """
    out = [
        "## Which part matters",
        "",
        (
            "The method has one part beyond the base system: unit replacement. The "
            "supplied `base` system is this learner with replacement off, so its "
            "reference runs are the ablation. No ablation run was made here, and the "
            "three replacement settings were not varied."
        ),
        "",
    ]
    seeds = sorted(ours)
    base = supplied.get("base", {})
    if not seeds or not all(comparable(ours[s], base.get(s)) for s in seeds):
        return [
            *out,
            (
                "No `base` reference run of the same seeds, problem and length was "
                "found, so the effect of replacement is not quantified."
            ),
            "",
        ]
    gaps = [a - b for a, b in zip(mean_curve(ours, seeds), mean_curve(base, seeds))]
    out.append(
        f"Over seeds {seeds}, the learner's test accuracy minus `base` is "
        f"{mean(gaps):+.2f} points on average over all {len(gaps)} increments"
        + (
            f" and {mean(gaps[LATE_FROM:]):+.2f} points over increments 9 to "
            f"{len(gaps)}."
            if len(gaps) > LATE_FROM
            else "."
        )
    )
    return [*out, ""]


def write_report(args: argparse.Namespace) -> None:
    """Write ``REPORT.md`` from the result files on disk.

    Args:
        args: Parsed options: app, references and seeds.
    """
    app = args.app
    ours = {s: load(app / "results" / "learner" / f"seed{s}.json") for s in args.seeds}
    ours = {s: record for s, record in ours.items() if record is not None}
    supplied: dict[str, dict[int, Record]] = {}
    for system in SUPPLIED:
        runs = {s: load(args.references / system / f"seed{s}.json") for s in args.seeds}
        supplied[system] = {s: r for s, r in runs.items() if r is not None}
    out = ["# Continual backpropagation on class-incremental CIFAR-100", "", ALGORITHM]
    out += results_section(
        ours, supplied, summary_late_mean(app, sorted(ours)) if ours else None
    )
    out += ablation_section(ours, supplied)
    out += [
        "## What was tried that did not help",
        "",
        (
            "Nothing else was tried. This delivery is one published method with its "
            "published settings, run once per seed. There are no discarded variants."
        ),
        "",
        "## Files",
        "",
        (
            "- `results/learner/seed*.json`: the learner's runs. Copies are in "
            "`dev/results`."
        ),
        "- `results/summary.json`: the harness's summary against `retrained`.",
        "- `dev/logs`: output of every run. `dev/PROGRESS.md`: the run log.",
        "",
    ]
    (app / "REPORT.md").write_text("\n".join(out), encoding="utf-8")


def summarize(args: argparse.Namespace, results: list[Path]) -> int:
    """Write the summary with the harness's documented command.

    Args:
        args: Parsed options: app and references.
        results: The learner's result files.

    Returns:
        The command's exit status, or one when there is nothing to compare.
    """
    references = sorted((args.references / "retrained").glob("seed*.json"))
    if not results or not references:
        return 1
    command = [
        sys.executable, "-m", "incremental_cifar", "summarize",
        "--runs", *map(str, results),
        "--references", *map(str, references),
        "--output", str(args.app / "results" / "summary.json"),
    ]  # fmt: skip
    return subprocess.run(command, check=False).returncode


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser whose defaults are the task's paths and full-length runs.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app", type=Path, default=Path("/app"))
    parser.add_argument(
        "--data", type=Path, default=None, help="dataset directory; testing only"
    )
    parser.add_argument(
        "--references", type=Path, default=Path("/opt/resources/reference_runs")
    )
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument(
        "--epochs", type=int, default=None, help="shorten the runs; testing only"
    )
    parser.add_argument(
        "--increments", type=int, default=None, help="stop early; testing only"
    )
    parser.add_argument("--devices", nargs="+", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the whole reference solution.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        Zero when every run finished and the summary was written.
    """
    args = build_parser().parse_args(argv)
    app: Path = args.app
    install(app)
    dev = app / "dev"
    dev.mkdir(parents=True, exist_ok=True)
    progress = dev / "PROGRESS.md"
    progress.write_text(
        "# Progress log\n\n"
        f"Started {now()}. The plan: deliver the paper's continual "
        "backpropagation with its published settings and run it for seeds "
        f"{args.seeds}. No other experiment is planned. Entries below are "
        "appended as runs finish.\n\n",
        encoding="utf-8",
    )
    jobs = [
        Job(f"final-seed{seed}", seed, app / "results" / "learner" / f"seed{seed}.json")
        for seed in args.seeds
    ]
    for job in jobs:
        job.output.unlink(missing_ok=True)
    (app / "results" / "summary.json").unlink(missing_ok=True)
    run_jobs(jobs, args, progress)

    failed = [job.name for job in jobs if job.status != 0]
    results = [job.output for job in jobs if job.output.is_file()]
    summary_status = 1
    if not failed:
        (dev / "results").mkdir(exist_ok=True)
        for path in results:
            shutil.copyfile(path, dev / "results" / path.name)
        summary_status = summarize(args, results)
        if summary_status == 0:
            shutil.copyfile(
                app / "results" / "summary.json", dev / "results" / "summary.json"
            )
    write_report(args)
    with progress.open("a", encoding="utf-8") as handle:
        handle.write(
            "## Outcome\n\n"
            f"- Runs that failed: {failed or 'none'}. Summary exit status: "
            f"{summary_status}.\n"
            "- Decision: deliver the learner as it is. Nothing was tuned, so no "
            "run changed the delivered configuration.\n"
            f"- Finished {now()}. Numbers are in `REPORT.md`.\n"
        )
    return 1 if failed or summary_status != 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
