"""Driver for the Load Balancing reference method: install, run, write the records.

Author-only. This is not the task's reference solution and sets no pass mark,
and the learner does not conform to the task's fixed forward pass; see the
README beside this file. The report and progress log written here are the
author's notes on the method; the task asks a solver for the learner package
only. Steps, in order:

1. Copy the learner package next to this file into ``<app>/learner``.
2. Run the delivered learner at full length for each seed with the harness's
   documented ``run`` command, one run per device.
3. Run shortened ablations: the delivered learner, its three variants, and
   the harness's ``retrained`` and ``base`` systems at the same length.
4. Write ``results/summary.json`` with the harness's ``summarize`` command.
5. Write ``REPORT.md`` and ``dev/PROGRESS.md`` from the result files.

Every number in the report is read from a result file written by the harness
in this invocation. Nothing is carried in from elsewhere.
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

HERE = Path(__file__).resolve().parent
SUPPLIED = ("base", "head_resetting", "shrink_and_perturb", "continual_backprop")
LATE_FROM = 8  # zero-based index of increment 9, the first with 45 classes
ABLATIONS = {
    "make_learner": "the delivered learner (50% target, L2 on weights only)",
    "wide_band": "target range widened to 5-95%",
    "unbalanced": "controller off: SGD with L2 on weights only",
    "l2_on_everything": "controller on, L2 also on biases and batch-norm parameters",
}
SHORT_REFERENCES = ("retrained", "base")


def full_length_epochs() -> int:
    """Return the task's epochs per increment, the harness default.

    Returns:
        ``TASK_SPEC.epochs_per_increment``: 3, where the paper trains 200.
    """
    from incremental_cifar.spec import TASK_SPEC

    return TASK_SPEC.epochs_per_increment


@dataclass
class Job:
    """One harness run.

    Attributes:
        name: Label used in the progress log.
        purpose: What the run tests, for the progress log.
        learner: ``module:factory`` reference.
        seed: Seed of the run.
        output: Result file.
        epochs: Epochs per increment, or ``None`` for the task's full
            length, the harness default.
        required: Whether a failure makes the driver exit non-zero.
        command: The command line, filled in when the job starts.
        started: Start time, ISO format.
        finished: End time, ISO format.
        status: Exit status of the command.
    """

    name: str
    purpose: str
    learner: str
    seed: int
    output: Path
    epochs: int | None
    required: bool
    command: list[str] = field(default_factory=list)
    started: str = ""
    finished: str = ""
    status: int | None = None


def now() -> str:
    """Return the current UTC time to the second, ISO format."""
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def install(app: Path) -> None:
    """Copy the learner's Python files into ``<app>/learner``.

    Args:
        app: The workspace root.
    """
    target = app / "learner"
    target.mkdir(parents=True, exist_ok=True)
    for source in sorted((HERE / "learner").glob("*.py")):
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


def run_jobs(jobs: list[Job], args: argparse.Namespace, progress: Path) -> None:
    """Run the jobs in order, one at a time per device, logging each one.

    Args:
        jobs: Runs to perform; earlier jobs get a device first.
        args: Parsed options: app, data, increments and devices.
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
            job.command = [
                sys.executable, "-m", "incremental_cifar", "run",
                "--learner", job.learner, "--path", str(args.app),
                "--seed", str(job.seed), "--output", str(job.output),
                "--data", str(args.data), "--device", device,
            ]  # fmt: skip
            if job.epochs is not None:
                job.command += ["--epochs-per-increment", str(job.epochs)]
            if args.increments is not None:
                job.command += ["--increments", str(args.increments)]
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


def load(path: Path) -> dict[str, object] | None:
    """Read a result file if it exists.

    Args:
        path: A file written by the harness's ``run`` command.

    Returns:
        The decoded record, or ``None`` when the file is missing.
    """
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def test_curve(record: dict[str, object]) -> list[float]:
    """Return a run's test accuracy per increment, in percent."""
    return [100.0 * item["test_accuracy"] for item in record["increments"]]


def comparable(
    run: dict[str, object] | None, reference: dict[str, object] | None
) -> bool:
    """Report whether two runs can be paired: same problem, seed and length."""
    return (
        run is not None
        and reference is not None
        and run["spec"] == reference["spec"]
        and run["seed"] == reference["seed"]
        and len(run["increments"]) == len(reference["increments"]) > 0
    )


def paired_mean(
    runs: dict[int, dict[str, object]], references: dict[int, dict[str, object]]
) -> tuple[list[int], list[float]]:
    """Average a system's accuracy relative to the reference over seeds.

    Args:
        runs: Result records by seed.
        references: Reference records by seed.

    Returns:
        The seeds that could be paired and, per increment, the mean
        difference in percentage points over those seeds.
    """
    seeds = [s for s in sorted(runs) if comparable(runs[s], references.get(s))]
    curves = [
        [a - b for a, b in zip(test_curve(runs[s]), test_curve(references[s]))]
        for s in seeds
    ]
    return seeds, [sum(column) / len(column) for column in zip(*curves)]


def mean(values: list[float]) -> float:
    """Return the arithmetic mean, or NaN for an empty list."""
    return sum(values) / len(values) if values else float("nan")


def progress_entry(job: Job) -> str:
    """Format one finished job for the progress log.

    Args:
        job: A job whose command has ended.

    Returns:
        A Markdown section with the run's purpose, command, timing and
        measured accuracies.
    """
    record = load(job.output)
    lines = [
        f"## {job.name}",
        "",
        f"- Tested: {job.purpose}",
        (
            f"- Configuration: learner `{job.learner}`, seed {job.seed}, "
            f"{full_length_epochs() if job.epochs is None else job.epochs} "
            "epochs per increment"
        ),
        f"- Command: `{' '.join(job.command)}`",
        f"- Started {job.started}, finished {job.finished}, exit status {job.status}",
    ]
    if record is None or not record["increments"]:
        lines.append("- Result: no increment finished; see `dev/logs`.")
    else:
        done = record["increments"]
        curve = test_curve(record)
        seconds = sum(item["seconds"] for item in done)
        lines.append(
            f"- Result: {len(done)} increments in {seconds:.0f} s; test accuracy "
            f"{curve[0]:.2f}% at the first and {curve[-1]:.2f}% at the last; "
            f"file `{job.output}`"
        )
    return "\n".join(lines) + "\n\n"


ALGORITHM = """\
## Algorithm

The learner is a re-implementation of load balancing from Robine, Hoeftmann and
Harmeling, "Load Balancing Neurons: Firing-Rate Control Sustains Plasticity in
Continual Learning" (arXiv:2611.32691, CC BY 4.0). The paper has no released
code; the learner is written from its Section 4, Algorithm 1 and Appendix C.

The network has 17 ReLUs, each fed by a batch norm: one in the stem and two in
each of the eight residual blocks, 3,904 channels in all. For every channel the
learner keeps a shift `beta`, initially 0, and a running firing rate, initially
0.5. During training the ReLU receives `bn(x) + beta`, and `beta` is a constant
for backpropagation. After each mini-batch, per channel:

1. `rate` is the fraction of batch and spatial positions where the shifted
   input is positive.
2. The running rate moves 1% of the way towards `rate` (decay 0.99).
3. `beta` rises by 0.001 if the running rate is below 0.49 and falls by 0.001
   if it is above 0.51.

The second ReLU of a block acts on `bn2(...) + shortcut`; its shift is added to
that sum. Everything else is the base system: SGD with momentum 0.9, step size
0.1 cut by 5x at 30% and 60% of each increment (epochs 1 and 2 of 3),
cross-entropy over the classes seen so far, and a return to the best-validated state at the end of
each increment. One change to the optimiser comes from the paper: the L2
penalty (5e-4) applies to convolution and linear weights only, not to biases or
batch-norm parameters.

### What the harness receives

Training runs the harness network's own layers in their usual order with the
shift added before each ReLU. A batch norm ends by adding its shift, so
`bn(x) + beta` is the same batch norm with shift `bias + beta`. Before every
validation request and at the end of every increment the learner adds each
`beta` to the preceding batch-norm shift. The state dict the harness reads is
then a plain ResNet-18 that computes, in evaluation mode, exactly what the
training-time network computes. After a validation request the trained shifts
are put back from a saved copy. The best-state checkpoint holds the unfolded
weights, the shifts and the running rates, so the next increment continues from
the best epoch with all three consistent.

### Why it works

This is the paper's argument, not something these runs test separately. Under
the base system more and more ReLUs stop firing, or fire always, as increments
accumulate; a unit in either state no longer contributes a nonlinearity and, if
dead, receives no gradient. Retraining from scratch avoids this at the cost of
discarding what was learned. Holding every channel's firing rate near 50%
keeps each unit in the regime where it splits its inputs, which is where the
entropy of a unit's on/off pattern is highest, while the weights keep what
earlier increments taught them. The L2 exclusion matters because a penalty on
the batch-norm shift would pull against the shift added right after it.

Because the L2 penalty leaves batch-norm shifts alone, keeping `beta` apart
from the batch-norm shift is bookkeeping: adding the same plus or minus 0.001
directly to the batch-norm shift after each step gives the same weights.

### Differences from the paper's setting

| Paper | Here |
| --- | --- |
| Mini-batch of 128 | 90, fixed by the harness; the controller constants are unchanged, so shifts get about 1.4 times as many updates per epoch |
| fp16 mixed precision and `torch.compile` | float32, not compiled |
| Shifts stored as buffers of the model | Shifts kept by the learner and folded into batch-norm shifts on delivery |
| 15 seeds, 100 test images per class | the seeds and test images listed below |
"""


def write_report(args: argparse.Namespace, short_epochs: int) -> None:
    """Write ``REPORT.md`` from the result files on disk.

    Args:
        args: Parsed options: app, references and seeds.
        short_epochs: Epochs per increment of the shortened ablation runs.
    """
    app = args.app
    ours = {s: load(app / "results" / "learner" / f"seed{s}.json") for s in args.seeds}
    ours = {s: r for s, r in ours.items() if r is not None and r["increments"]}
    retrained = {
        s: load(args.references / "retrained" / f"seed{s}.json") for s in args.seeds
    }
    out = ["# Load balancing on class-incremental CIFAR-100", "", ALGORITHM]

    out += ["## Results", ""]
    seeds, curve = paired_mean(ours, retrained)
    columns: dict[str, list[float]] = {}
    if seeds:
        columns["learner"] = curve
        for system in SUPPLIED:
            runs = {s: load(args.references / system / f"seed{s}.json") for s in seeds}
            paired, values = paired_mean(
                {s: r for s, r in runs.items() if r is not None}, retrained
            )
            if paired == seeds:
                columns[system] = values
    if not seeds:
        out += [
            (
                "No run of the learner could be paired with a `retrained` reference "
                "run of the same seed and length, so no relative accuracy is reported."
            ),
            "",
        ]
    else:
        length = len(curve)
        epochs = full_length_epochs()
        full = all(
            ours[s]["spec"]["epochs_per_increment"] == epochs and length == 20
            for s in seeds
        )
        out += [
            f"Test accuracy minus the `retrained` reference run of the same seed, "
            f"in percentage points, averaged over seeds {seeds}. "
            + (
                f"All runs are full-length (20 increments of {epochs} epochs)."
                if full
                else f"These are NOT full-length runs: {length} increments of "
                f"{ours[seeds[0]]['spec']['epochs_per_increment']} epochs."
            )
            + " The learner's column comes from `results/learner/seed*.json`; the "
            "other columns from the supplied reference runs of the same seeds.",
            "",
            "| Increment | Classes | " + " | ".join(columns) + " |",
            "| --- | --- | " + " | ".join("---" for _ in columns) + " |",
        ]
        classes = [i["num_classes"] for i in ours[seeds[0]]["increments"]]
        for index in range(length):
            cells = " | ".join(f"{values[index]:+.2f}" for values in columns.values())
            out.append(f"| {index + 1} | {classes[index]} | {cells} |")
        late = {name: mean(values[LATE_FROM:]) for name, values in columns.items()}
        if length > LATE_FROM:
            cells = " | ".join(f"{late[name]:+.2f}" for name in columns)
            out.append(f"| 9 to {length} (mean) | 45 to {classes[-1]} | {cells} |")
        out.append("")
        below = [i + 1 for i, value in enumerate(curve) if value < 0]
        out.append(
            "The learner's seed-averaged accuracy is at or above `retrained` at "
            "every increment."
            if not below
            else "The learner's seed-averaged accuracy is below `retrained` at "
            f"increments {below}."
        )
        if length > LATE_FROM and len(columns) > 1:
            best = max((n for n in columns if n != "learner"), key=lambda n: late[n])
            margin = late["learner"] - max(late[best], 0.0)
            out.append(
                f"Over increments 9 to {length} the learner averages "
                f"{late['learner']:+.2f} points; the best supplied system is "
                f"`{best}` at {late[best]:+.2f} and `retrained` is 0 by definition, "
                f"so the margin over the best of them is {margin:+.2f} points."
            )
        if length == 20:
            out.append(
                f"Over increments 15 to 20, the window of the paper's Table 4, the "
                f"learner averages {mean(curve[14:]):+.2f} points. The paper reports "
                "+1.36 ± 0.06 for this method with batches of 128, fp16 and 15 seeds."
            )
        out += [
            "",
            "Per seed, mean over the late increments and over all increments:",
            "",
        ]
        out += [
            "| Seed | Late mean | Overall mean | Run time (s) |",
            "| --- | --- | --- | --- |",
        ]
        for s in seeds:
            _, single = paired_mean({s: ours[s]}, retrained)
            seconds = sum(i["seconds"] for i in ours[s]["increments"])
            late_mean = (
                f"{mean(single[LATE_FROM:]):+.2f}" if length > LATE_FROM else "n/a"
            )
            out.append(f"| {s} | {late_mean} | {mean(single):+.2f} | {seconds:.0f} |")
        base_times = [
            sum(i["seconds"] for i in run["increments"])
            for s in seeds
            if (run := load(args.references / "base" / f"seed{s}.json")) is not None
        ]
        if base_times:
            own = mean(
                [sum(i["seconds"] for i in ours[s]["increments"]) for s in seeds]
            )
            out += [
                "",
                (
                    f"Mean run time is {own:.0f} s against {mean(base_times):.0f} s recorded "
                    f"in the supplied `base` runs, a ratio of {own / mean(base_times):.2f}. "
                    "The two were not necessarily timed on the same GPU or alone on it."
                ),
            ]
    out.append("")

    out += ["## Ablations", ""]
    ablation_root = app / "dev" / "ablations"
    seed = args.ablation_seed
    short_reference = load(ablation_root / "retrained" / f"seed{seed}.json")
    rows = []
    names = {**ABLATIONS, "base": "the harness's base system (L2 on every parameter)"}
    for name, description in names.items():
        run = load(ablation_root / name / f"seed{seed}.json")
        if comparable(run, short_reference):
            _, values = paired_mean({seed: run}, {seed: short_reference})
            rows.append((name, description, values))
    if not rows:
        out += ["No ablation run finished, so none is reported.", ""]
    else:
        length = len(rows[0][2])
        out += [
            (
                f"Shortened runs, not comparable with the full-length numbers above: "
                f"seed {seed} only, {length} increments of {short_epochs} epochs, with "
                "the step-size milestones scaled to the shorter increment. Each row is "
                "test accuracy minus a `retrained` run of the same shortened problem, "
                "in percentage points. Files are under `dev/ablations`. One seed does "
                "not separate differences of a few tenths of a point."
            ),
            "",
            "| Variant | What changes | Mean over all increments | Mean from increment 9 |",
            "| --- | --- | --- | --- |",
        ]
        for name, description, values in rows:
            late_value = (
                f"{mean(values[LATE_FROM:]):+.2f}" if length > LATE_FROM else "n/a"
            )
            out.append(
                f"| `{name}` | {description} | {mean(values):+.2f} | {late_value} |"
            )
        scores = {name: mean(values) for name, _, values in rows}
        out.append("")
        if "make_learner" in scores:
            delivered = scores["make_learner"]
            for name, text in (
                ("unbalanced", "Turning the controller off"),
                ("wide_band", "Widening the target range to 5-95%"),
                (
                    "l2_on_everything",
                    "Putting L2 back on biases and batch-norm parameters",
                ),
                ("base", "The base system"),
            ):
                if name in scores:
                    out.append(
                        f"- {text} changes the all-increment mean by "
                        f"{scores[name] - delivered:+.2f} points relative to the "
                        "delivered learner."
                    )
    out += [
        "",
        "## What was tried that did not help",
        "",
        (
            "This learner implements one published method with its published "
            "hyperparameters. Nothing was tuned, and no mechanism beyond the variants "
            "in the ablation table was tried. Any variant with a negative change in "
            "that table did worse than the delivered learner in its shortened run."
        ),
        "",
        "## Files",
        "",
        "- `results/learner/seed*.json`: the learner's runs. Copies are in `dev/results`.",
        "- `results/summary.json`: the harness's summary against `retrained`.",
        "- `dev/ablations/<variant>/seed*.json`: the shortened runs.",
        "- `dev/logs`: output of every run. `dev/PROGRESS.md`: the run log.",
        "",
    ]
    (app / "REPORT.md").write_text("\n".join(out), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser whose defaults are the task's paths and full-length runs.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app", type=Path, default=Path("/app"))
    parser.add_argument("--data", type=Path, default=Path("/opt/data/cifar-100-python"))
    parser.add_argument(
        "--references", type=Path, default=Path("/opt/resources/reference_runs")
    )
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    parser.add_argument(
        "--epochs", type=int, default=None, help="shorten the main runs; testing only"
    )
    parser.add_argument(
        "--increments", type=int, default=None, help="stop early; testing only"
    )
    parser.add_argument("--ablation-epochs", type=int, default=5)
    parser.add_argument("--ablation-seed", type=int, default=0)
    parser.add_argument("--devices", nargs="+", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the whole reference method.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        Zero when every main run finished and the summary was written.
    """
    args = build_parser().parse_args(argv)
    app: Path = args.app
    install(app)
    dev = app / "dev"
    dev.mkdir(parents=True, exist_ok=True)
    progress = dev / "PROGRESS.md"
    progress.write_text(
        "# Progress log\n\n"
        f"Started {now()}. The plan: run the published load-balancing method "
        "with its published hyperparameters at full length for seeds "
        f"{args.seeds}, then shortened ablations of each of its parts on seed "
        f"{args.ablation_seed}. Entries below are appended as runs finish.\n\n",
        encoding="utf-8",
    )

    jobs = [
        Job(
            f"final-seed{seed}",
            "the delivered learner on the full problem",
            "learner:make_learner",
            seed,
            app / "results" / "learner" / f"seed{seed}.json",
            args.epochs,
            True,
        )
        for seed in args.seeds
    ]
    seed = args.ablation_seed
    for name, description in ABLATIONS.items():
        jobs.append(
            Job(
                f"ablation-{name}",
                f"shortened run of {description}",
                f"learner:{name}",
                seed,
                dev / "ablations" / name / f"seed{seed}.json",
                args.ablation_epochs,
                False,
            )
        )
    for name in SHORT_REFERENCES:
        jobs.append(
            Job(
                f"ablation-{name}",
                f"the harness's `{name}` system at the shortened length, as the "
                "reference for the ablations",
                f"incremental_cifar.baselines:{name}",
                seed,
                dev / "ablations" / name / f"seed{seed}.json",
                args.ablation_epochs,
                False,
            )
        )
    run_jobs(jobs, args, progress)

    failed = [job.name for job in jobs if job.required and job.status != 0]
    results = sorted((app / "results" / "learner").glob("seed*.json"))
    summary_status = 1
    if not failed:
        (dev / "results").mkdir(exist_ok=True)
        for path in results:
            shutil.copyfile(path, dev / "results" / path.name)
        command = [
            sys.executable, "-m", "incremental_cifar", "summarize",
            "--runs", *map(str, results),
            "--references", *map(str, sorted((args.references / "retrained").glob("seed*.json"))),
            "--output", str(app / "results" / "summary.json"),
        ]  # fmt: skip
        summary_status = subprocess.run(command, check=False).returncode
        if summary_status == 0:
            shutil.copyfile(
                app / "results" / "summary.json", dev / "results" / "summary.json"
            )
    write_report(args, args.ablation_epochs)

    skipped = [job.name for job in jobs if not job.required and job.status != 0]
    with progress.open("a", encoding="utf-8") as handle:
        handle.write(
            "## Outcome\n\n"
            f"- Main runs failed: {failed or 'none'}. Ablation runs failed: "
            f"{skipped or 'none'}. Summary exit status: {summary_status}.\n"
            "- Decision: deliver the learner with the published hyperparameters. "
            "No tuning was done, so the ablations describe the method and did "
            "not change the delivered configuration.\n"
            f"- Finished {now()}. Numbers are in `REPORT.md`.\n"
        )
    return 1 if failed or summary_status != 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
