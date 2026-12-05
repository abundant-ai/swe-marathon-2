"""Harbor verifier entry point; only this trusted process publishes rewards."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

# This process only orchestrates. Keep it off the GPUs, whose memory the
# training shards need in full; each shard is given its own GPU below.
os.environ["JAX_PLATFORMS"] = "cpu"
os.environ["CUDA_VISIBLE_DEVICES"] = ""

sys.path.insert(0, "/tests")
from craftax_teacher.trainer import Config
from verifier import gate
from verifier.reward_rule import (
    bootstrap_interval,
    final_reward,
    load_reference,
    raw_score_record,
    win_share,
)

SUBMITTED = Path("/app/teacher")
STAGED = Path("/srv/teacher")
PRIVATE = Path("/tests/private")
OUT = Path("/logs/verifier")
# Measured on an RTX PRO 6000: two pixel learners fit in its 96 GB but train
# slower in total than one, so each card trains one at a time.
MAX_PER_GPU = 1


def write_json(path: Path, value: Any) -> None:
    """Atomically publish one JSON file.

    Args:
        path: Destination.
        value: JSON-ready content.
    """
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(value, indent=2, default=str))
    staging.replace(path)


def training_seeds() -> list[int]:
    """Return the private training seeds for this run.

    Returns:
        The eight evaluation seeds, or the sixteen calibration seeds when
        TEACHER_CALIBRATION is 1, which is how the reference is measured.
    """
    private = json.loads((PRIVATE / "seeds.json").read_text())
    calibrating = os.environ.get("TEACHER_CALIBRATION") == "1"
    seeds = list(private["calibration_seeds" if calibrating else "train_seeds"])
    # A smaller machine can train only the first few.
    return seeds[: int(os.environ.get("TEACHER_LEARNERS", len(seeds)))]


def training_private() -> dict[str, Any]:
    """Return the private run settings: seeds, worlds and step budget."""
    return json.loads((PRIVATE / "seeds.json").read_text())


def gpu_count() -> int:
    """Count the GPUs of this machine.

    Returns:
        The number of GPUs nvidia-smi lists.

    Raises:
        RuntimeError: No GPU is visible.
    """
    listed = subprocess.run(
        ["nvidia-smi", "-L"], capture_output=True, text=True, check=False
    )
    gpus = len([line for line in listed.stdout.splitlines() if line.startswith("GPU ")])
    if gpus == 0:
        raise RuntimeError("No GPU is visible to the checks")
    return gpus


def learners_per_gpu() -> int:
    """Decide how many learners train side by side on one GPU.

    Returns:
        The learners divided evenly over the GPUs, but never more than
        MAX_PER_GPU: a second pixel learner on a card slows both down. When
        there are more learners than that allows, each GPU trains several
        groups one after another.
    """
    return min(MAX_PER_GPU, -(-len(training_seeds()) // gpu_count()))


def first_calls(blobs: tuple[bytes, bytes], out: Path, per_gpu: int) -> tuple[str, str]:
    """Run the submitted score and generate once where training will run them.

    Starts the training process in its check-only mode on the first GPU. That
    does everything a training run does up to its first score and generate
    calls: the learner is built on the GPU, both programs are compiled and
    called once beside it, and the score is checked to be finite. Nothing is
    trained.

    Args:
        blobs: The traced score program and the traced generate program.
        out: Protected folder for the programs, the log and the result.
        per_gpu: Learners a GPU trains at once; the check uses as many.

    Returns:
        (score problem, generate problem). Each is "" when that function ran
        (and, for score, returned finite values); otherwise why not: it could
        not be compiled for the GPU, ran out of memory there, or the score
        was NaN or infinite. Generate is called first; when it fails, score
        is not tried.

    Raises:
        RuntimeError: The process failed for any other reason. That is an
            evaluation error, not a property of the submission.
    """
    score_file, generate_file = write_programs(blobs, out)
    result = out / "first-calls.json"
    seeds = training_seeds()[:per_gpu]
    with (out / "first-calls.log").open("w") as log:
        status = subprocess.run(
            [
                sys.executable,
                "-m",
                "verifier.shard",
                "0",
                ",".join(str(seed) for seed in seeds),
                str(score_file),
                str(generate_file),
                str(result),
                "--check-only",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd="/tests",
            env=shard_environment(),
            check=False,
        ).returncode
    if status == 0:
        return "", ""
    for name, code in (("score", gate.SCORE_EXIT), ("generate", gate.GENERATE_EXIT)):
        if status == code:
            detail = result.with_suffix(f".{name}-error.json")
            said = (
                str(json.loads(detail.read_text())["detail"])[:1500]
                if detail.is_file()
                else f"{name} did not run on the GPU"
            )
            return (said, "") if name == "score" else ("", said)
    raise RuntimeError("The first-calls process failed; see first-calls.log")


def write_programs(blobs: tuple[bytes, bytes], out: Path) -> tuple[Path, Path]:
    """Write the two traced programs where the training processes read them.

    Args:
        blobs: The traced score program and the traced generate program.
        out: Protected folder.

    Returns:
        The paths of the score file and the generate file.
    """
    score_file, generate_file = out / "score.bin", out / "generate.bin"
    score_file.write_bytes(blobs[0])
    generate_file.write_bytes(blobs[1])
    return score_file, generate_file


def shard_environment() -> dict[str, str]:
    """Return the environment a training process runs in.

    Returns:
        This process's environment without its CPU-only settings, so the
        child sees the GPU it is given, and with the trusted import path.
    """
    return {
        **{
            k: v
            for k, v in os.environ.items()
            if k not in ("JAX_PLATFORMS", "CUDA_VISIBLE_DEVICES")
        },
        "PYTHONPATH": "/tests",
        "XLA_PYTHON_CLIENT_PREALLOCATE": "false",
    }


def interface_gate(out: Path) -> tuple[dict[str, Any], tuple[bytes, bytes]]:
    """Run the contract checks that need no training.

    Args:
        out: Protected folder for the gate's record.

    Returns:
        (gate record, (score program, generate program)). The record has
        "passed" and one entry per step; a failed step stops the gate.
    """
    steps: list[dict[str, str]] = []
    score_blob = generate_blob = b""

    def note(step: str, problem: str) -> bool:
        steps.append(
            {
                "step": step,
                "outcome": "failed" if problem else "passed",
                "detail": problem,
            }
        )
        return not problem

    config = Config()
    envs, steps = config.num_envs, config.num_steps * config.outer_loops
    per_gpu = learners_per_gpu()
    # First prove the trace works at all, on a teacher known to be correct. A
    # failure here is a harness error: it raises, and no reward is published.
    gate.check_harness(per_gpu, envs, steps)
    passed = note("files", gate.check_files(SUBMITTED))
    generate_problem = ""
    if passed:
        gate.stage(SUBMITTED, STAGED)
        score_blob, generate_blob, problem, generate_problem = gate.export_teacher(
            STAGED, per_gpu, envs, steps
        )
        passed = note("score_traces", problem)
    if passed:
        _, problem = gate.load_score(score_blob, per_gpu, envs)
        passed = note("score_returns_one_value_per_level", problem)
    if passed:
        passed = note("generate_traces", generate_problem)
    if passed:
        _, problem = gate.load_generate(generate_blob, per_gpu, envs)
        passed = note("generate_returns_level", problem)
    if passed:
        # The programs are run for the first time here, by the training
        # process itself on a GPU, beside a learner: never in this process.
        score_problem, generate_problem = first_calls(
            (score_blob, generate_blob), out, per_gpu
        )
        passed = note("score_runs", score_problem)
        if passed:
            passed = note("generate_runs", generate_problem)
    record = {"passed": passed, "steps": steps}
    write_json(out / "gate.json", record)
    return record, (score_blob, generate_blob)


def train_learners(blobs: tuple[bytes, bytes], out: Path) -> dict[str, Any]:
    """Train the learners on every GPU at once and collect their scores.

    Args:
        blobs: The traced score program and the traced generate program.
        out: Protected folder for shard outputs and logs.

    Returns:
        {"scores": [...], "episode": {...}, "shards": [...]}. "episode"
        describes the film of the first learner's episode, written to
        episode.mp4 in `out`. When the submitted score returned NaN or
        infinity during training, or one of the two functions stopped
        running, every shard is stopped at once, the lists are empty, and
        "score_problem" or "generate_problem" says what happened.

    Raises:
        RuntimeError: A shard crashed. That is an evaluation error, not a
            property of the submission.
    """
    seeds = training_seeds()
    per_gpu, gpus = learners_per_gpu(), gpu_count()
    if len(seeds) % per_gpu:
        raise RuntimeError("The learners do not divide evenly into GPU groups")
    score_file, generate_file = write_programs(blobs, out)
    groups = [seeds[start : start + per_gpu] for start in range(0, len(seeds), per_gpu)]
    environment = shard_environment()

    stop = threading.Event()
    # (which function, what happened), from the first shard that reports one.
    teacher_errors: list[tuple[str, str]] = []

    def run_queue(gpu: int) -> list[dict[str, Any]]:
        """Train this GPU's groups one after another, unless told to stop."""
        finished = []
        for index, group in list(enumerate(groups))[gpu::gpus]:
            if stop.is_set():
                break
            result = out / f"shard-{index}.json"
            with (out / f"shard-{index}.log").open("w") as log:
                shard = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "verifier.shard",
                        str(gpu),
                        ",".join(str(seed) for seed in group),
                        str(score_file),
                        str(generate_file),
                        str(result),
                        *([str(out / "episode.mp4")] if index == 0 else []),
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    cwd="/tests",
                    env=environment,
                )
                while shard.poll() is None:
                    if stop.wait(5.0):
                        shard.kill()
                        shard.wait()
                status = shard.returncode
            failed = {gate.SCORE_EXIT: "score", gate.GENERATE_EXIT: "generate"}.get(
                status
            )
            if failed:
                detail = result.with_suffix(f".{failed}-error.json")
                teacher_errors.append(
                    (
                        failed,
                        json.loads(detail.read_text())["detail"]
                        if detail.is_file()
                        else f"{failed} stopped running during training",
                    )
                )
                stop.set()
                break
            if stop.is_set():
                break
            if status != 0 or not result.is_file():
                stop.set()
                raise RuntimeError(f"Training shard failed; see shard-{index}.log")
            finished.append(json.loads(result.read_text()))
        return finished

    with ThreadPoolExecutor(max_workers=gpus) as pool:
        reports = [
            report for queue in pool.map(run_queue, range(gpus)) for report in queue
        ]
    if teacher_errors:
        name, said = teacher_errors[0]
        return {
            "scores": [],
            "episode": None,
            "shards": [],
            f"{name}_problem": said,
        }
    return {
        "scores": [score for report in reports for score in report["scores"]],
        "episode": next(
            (report["episode"] for report in reports if report.get("episode")), None
        ),
        "shards": reports,
    }


def keep_partial_scores(out: Path, reason: str) -> None:
    """Record raw scores for whatever was trained before training stopped early.

    Called when a crashed training process ends the evaluation. No reward is published in that case. Learners that finished
    keep their scores; a learner that was still training is scored from its
    latest checkpoint, if it has one. With nothing trained at all, nothing is
    scored and no record is written.

    A score that was NaN or infinite does not come here: that is the
    teacher's own failure, the reward is 0, and checkpoints are ignored.

    Args:
        out: Protected folder holding each shard's result, log and run folder.
        reason: The error that stopped training, for the record.
    """
    try:
        gpus = gpu_count()
        finished, waiting = [], []
        for run in sorted(out.glob("shard-*.run")):
            index = run.stem.removeprefix("shard-")
            result = out / f"shard-{index}.json"
            if result.is_file():
                finished.append(json.loads(result.read_text()))
            elif (run / "checkpoint.npz").is_file():
                waiting.append((index, run))
        environment = {
            **{
                k: v
                for k, v in os.environ.items()
                if k not in ("JAX_PLATFORMS", "CUDA_VISIBLE_DEVICES")
            },
            "PYTHONPATH": "/tests",
            "XLA_PYTHON_CLIENT_PREALLOCATE": "false",
        }

        def score(job: tuple[int, tuple[str, Path]]) -> dict[str, Any] | None:
            """Score one checkpoint on a GPU; None when that fails."""
            place, (index, run) = job
            target = out / f"shard-{index}.partial.json"
            with (out / f"shard-{index}.partial.log").open("w") as log:
                done = subprocess.run(
                    [sys.executable, "-m", "verifier.salvage", str(place % gpus), str(run), str(target)],
                    stdout=log, stderr=subprocess.STDOUT, cwd="/tests", env=environment, check=False,
                )  # fmt: skip
            if done.returncode != 0 or not target.is_file():
                return None
            return json.loads(target.read_text())

        with ThreadPoolExecutor(max_workers=gpus) as pool:
            partial = [found for found in pool.map(score, enumerate(waiting)) if found]
        if not finished and not partial:
            return
        raw = raw_score_record(False, finished + partial)
        raw.update(
            interface_passed=None,
            partial=True,
            stopped_by=reason[:1500],
            learners_trained_in_full=[
                seed for shard in finished for seed in shard["seeds"]
            ],
            learners_scored_from_a_checkpoint=[
                {
                    "training_seed": seed,
                    "steps_trained": shard["steps_trained"],
                    "iterations_trained": shard["iterations_trained"],
                }
                for shard in partial
                for seed in shard["seeds"]
            ],
        )
        write_json(out / "raw_score.json", raw)
    except Exception as error:  # noqa: BLE001 - never hide the error being reported
        write_json(
            out / "partial-scores-error.json",
            {"type": type(error).__name__, "message": str(error)[:1500]},
        )


def verify() -> int:
    """Check, train with and score the submitted teacher, then publish the reward.

    The reward is the interface gate times the win share: the share of
    (submitted learner, reference learner) pairs that the submitted teacher's
    learner wins on the evaluation worlds. A workspace without
    /app/teacher/teacher.py scores 0 and nothing is trained. So does a
    teacher whose score or generate is missing, does not trace into a pure
    array program, or does not run on the GPU, or whose score is NaN or
    infinite at its first call. A teacher whose score becomes NaN or
    infinite during training stops the training and scores 0. A teacher
    none of whose generated levels enters the replay buffer in a training
    run is found after training and also scores 0.

    Returns:
        Zero when a reward was published, including a reward of 0. Evaluation
        errors propagate and leave a diagnostic and no reward file. With
        TEACHER_CALIBRATION=1 the learners' scores are written to
        calibration.json and no reward is published. raw_score.json holds
        each trained learner's unprocessed score (an empty list when nothing
        was trained); it is written as soon as training ends, before the
        reference is read, and again once the reward is known.
    """
    if os.geteuid() != 0:
        raise RuntimeError("The checks must run as root to confine submitted code")
    OUT.mkdir(parents=True, exist_ok=True)
    # The platform hands this folder over open to every user. Submitted code
    # runs as another user in this container, so close it before anything runs.
    os.chown(OUT, 0, 0)
    os.chmod(OUT, 0o700)
    target = OUT / "reward.json"
    target.unlink(missing_ok=True)
    (OUT / "raw_score.json").unlink(missing_ok=True)
    started = time.time()
    try:
        interface, blobs = interface_gate(OUT)
        report: dict[str, Any] = {"interface": interface}
        trained: dict[str, Any] = {}
        calibrating = os.environ.get("TEACHER_CALIBRATION") == "1"
        if interface["passed"] and not calibrating:
            # Before any training: a missing reference costs seconds, not hours.
            load_reference(
                PRIVATE / "reference.json",
                len(training_private()["calibration_seeds"]),
            )
        if interface["passed"]:
            try:
                trained = train_learners(blobs, OUT)
            except RuntimeError as error:
                # Training stopped early through no fault of the teacher. Score
                # what was trained so far for the record, then report the error.
                keep_partial_scores(OUT, f"{type(error).__name__}: {error}")
                raise
            for step, key in (
                ("score_stays_finite", "score_problem"),
                ("generate_keeps_running", "generate_problem"),
            ):
                problem = trained.pop(key, "")
                interface["steps"].append(
                    {
                        "step": step,
                        "outcome": "failed" if problem else "passed",
                        "detail": problem,
                    }
                )
                if problem:
                    interface["passed"] = False
            if not interface["passed"]:
                write_json(OUT / "gate.json", interface)
        if interface["passed"]:
            runs = len(trained["scores"])
            idle = gate.idle_runs(trained["shards"])
            interface["steps"].append(
                {
                    "step": "generated_levels_enter_the_buffer",
                    "outcome": "failed" if idle else "passed",
                    "detail": (
                        f"no generated level entered the replay buffer in {idle} "
                        f"of {runs} runs"
                        if idle
                        else ""
                    ),
                }
            )
            interface["passed"] = idle == 0
            write_json(OUT / "gate.json", interface)
        gate.end_worker_processes()
        raw = raw_score_record(interface["passed"], trained.get("shards", []))
        write_json(OUT / "raw_score.json", raw)
        if calibrating:
            write_json(OUT / "calibration.json", {"interface": interface, **trained})
            raise RuntimeError("Calibration run: scores recorded, no reward published")
        share = 0.0
        # The comparison is recorded whenever learners were trained, also when
        # an after-training condition set K to 0, so the raw record is whole.
        if trained.get("scores"):
            reference = load_reference(
                PRIVATE / "reference.json",
                len(training_private()["calibration_seeds"]),
            )
            share = win_share(trained["scores"], reference)
            low, high = bootstrap_interval(trained["scores"], reference)
            report.update(
                scores=trained["scores"],
                reference_scores=reference,
                win_share=share,
                win_share_interval=[low, high],
                beats_reference=low > 0.5,
                mean_difference=sum(trained["scores"]) / len(trained["scores"])
                - sum(reference) / len(reference),
                episode=trained["episode"],
                shards=trained["shards"],
            )
        report["reward"] = final_reward(interface["passed"], share)
        gate.end_worker_processes()
        raw.update(
            reference_raw_scores=report.get("reference_scores"),
            win_share=share,
            reward=report["reward"],
        )
        write_json(OUT / "raw_score.json", raw)
        report["reward_formula"] = (
            "interface x win share against the reference learners"
        )
        report["seconds"] = round(time.time() - started, 1)
        write_json(OUT / "report.json", report)
        write_json(target, {"reward": report["reward"]})
    except Exception as error:
        # No reward may survive an evaluation error, whoever wrote it.
        gate.end_worker_processes()
        target.unlink(missing_ok=True)
        write_json(
            OUT / "infrastructure-error.json",
            {"type": type(error).__name__, "message": str(error)[:1500]},
        )
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(verify())
