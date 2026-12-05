"""Drives a submitted learner through a stream from outside its process."""

from __future__ import annotations

import contextlib
import dataclasses
import itertools
import json
import os
import select
import shutil
import signal
import stat
import struct
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from plasticity_retention_runtime import StreamSpec, spec_for
from plasticity_retention_runtime.checkpoint import CheckpointError
from plasticity_retention_runtime.measure import (
    ReadPlan,
    SavedReader,
    StreamMeasurement,
    save_points,
)
from plasticity_retention_runtime.streams import Stream

from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext

PACKAGE = "plasticity_retention_learner"
START_ALLOWANCE_SECONDS = 300.0
SAVE_ALLOWANCE_SECONDS = 120.0
TEMP_ROOTS = (Path("/tmp"), Path("/var/tmp"), Path("/dev/shm"))
# Once restarts are on, a learner process lives through at most this many
# saves, or through one in MAX_PROCESSES of the stream's saves if that is more.
MAX_PROCESS_SAVES = 24
MAX_PROCESSES = 40
# Longest stretch of saves recomputed to compare with the scored run.
PROBE_SAVES = 12
# Batches from the start of a stream whose predicted scores are compared
# between the scored run and its recomputation.
PROBE_BATCHES = 8
# A reply holding predicted scores may not be larger than this.
REPLY_LIMIT_BYTES = 64 * 1024 * 1024
# Largest size of the submitted package: source code and the report.
PACKAGE_LIMIT_BYTES = 1_048_576
# The measuring machine's speed varies between runs by up to a factor of
# about 1.5 (trials 49 and 53 of the task's log), so a learner that keeps
# to the stated allowance is not failed for it.
TIME_ENFORCEMENT_FACTOR = 2.0


def enforced_seconds(spec: StreamSpec) -> float:
    """Return the observe time at which a stream is stopped.

    Args:
        spec: The stream's specification, which states the allowance.

    Returns:
        The stated allowance times TIME_ENFORCEMENT_FACTOR.
    """
    return spec.time_limit_seconds * TIME_ENFORCEMENT_FACTOR


def provision(context: VerificationContext) -> None:
    """Copy the submitted package where the worker can read but not change it.

    Links and special files are left out, so the copy holds only regular
    files and folders.

    Args:
        context: The evaluation's paths.

    Raises:
        CandidateFailure: The package folder or its __init__.py is missing,
            or its files total more than PACKAGE_LIMIT_BYTES.
    """
    source = context.submission
    if not (source / "__init__.py").is_file() or source.is_symlink():
        raise CandidateFailure(f"No learner package at /app/{PACKAGE}")
    target = context.sandbox / PACKAGE
    shutil.rmtree(context.sandbox, ignore_errors=True)
    total = 0
    for folder, names, files in os.walk(source, followlinks=False):
        names[:] = [
            n
            for n in names
            if n != "__pycache__" and not (Path(folder) / n).is_symlink()
        ]
        destination = target / Path(folder).relative_to(source)
        destination.mkdir(parents=True, exist_ok=True)
        for name in files:
            item = Path(folder) / name
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
                if total > PACKAGE_LIMIT_BYTES:
                    shutil.rmtree(context.sandbox, ignore_errors=True)
                    raise CandidateFailure(
                        f"The package is larger than {PACKAGE_LIMIT_BYTES} bytes"
                    )
                shutil.copyfile(item, destination / name)
    for folder, names, files in os.walk(context.sandbox):
        os.chmod(folder, 0o755)
        for name in files:
            os.chmod(Path(folder) / name, 0o644)


def remove_worker_traces(uid: int | None) -> None:
    """End every process of the worker user and delete its temporary files.

    Called between worker processes so that nothing a learner left behind,
    such as a background process or a file outside its folder, reaches the
    next process. Does nothing when no separate worker user is configured.

    Args:
        uid: The worker user, or None in local checks.
    """
    if uid is None:
        return
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if entry.stat().st_uid == uid:
                    os.kill(int(entry.name), signal.SIGKILL)
            except (FileNotFoundError, ProcessLookupError):
                continue
    for root in TEMP_ROOTS:
        if not root.is_dir():
            continue
        for item in root.iterdir():
            try:
                if item.lstat().st_uid != uid:
                    continue
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
            except FileNotFoundError:
                continue


class Worker:
    """One learner process, spoken to over pipes."""

    def __init__(self, context: VerificationContext, folder: Path) -> None:
        """Start a fresh interpreter for the learner.

        Args:
            context: The evaluation's paths and worker user.
            folder: Empty directory the learner may write its checkpoint in.
        """
        self.context = context
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        if context.worker_uid is not None:
            os.chown(folder, context.worker_uid, context.worker_gid or 0)
            # The worker must be able to pass through the folders above its
            # own, but not list them or read the held files beside it.
            for above in (folder.parent, context.scratch):
                above.chmod(0o711)
        logs = context.output / "workers"
        logs.mkdir(parents=True, exist_ok=True)
        self.log = (logs / f"{folder.parent.name}-{folder.name}.log").open("ab")
        environment = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(folder),
            "TMPDIR": str(folder),
            "CUDA_VISIBLE_DEVICES": os.environ.get("CUDA_VISIBLE_DEVICES", "0"),
            "CUBLAS_WORKSPACE_CONFIG": ":4096:8",
        }
        self.scores: torch.Tensor | None = None
        self.reply: dict[str, Any] = {}
        self.process = subprocess.Popen(
            [
                context.python,
                "-I",
                str(context.worker_script),
                str(context.sandbox),
                PACKAGE,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            cwd=folder,
            env=environment,
            user=context.worker_uid,
            group=context.worker_gid,
            extra_groups=[] if context.worker_uid is not None else None,
            start_new_session=True,
        )

    def request(
        self, header: dict[str, Any], payloads: tuple[bytes, ...], allowance: float
    ) -> float:
        """Send one request and wait for its reply.

        Args:
            header: The request's JSON fields.
            payloads: Raw byte payloads that follow the header.
            allowance: Seconds to wait for the reply.

        Returns:
            Wall-clock seconds between sending the request and its reply.

        Raises:
            CandidateFailure: The learner raised, the process ended, or the
                reply did not arrive within the allowance.
        """
        header = {**header, "payloads": [len(p) for p in payloads]}
        encoded = json.dumps(header).encode()
        started = time.perf_counter()
        try:
            assert self.process.stdin is not None and self.process.stdout is not None
            self.process.stdin.write(struct.pack("<I", len(encoded)) + encoded)
            for payload in payloads:
                self.process.stdin.write(payload)
            self.process.stdin.flush()
            ready, _, _ = select.select(
                [self.process.stdout], [], [], max(0.0, allowance)
            )
            if not ready:
                raise CandidateFailure(
                    f"No reply to {header['op']} within the time allowance"
                )
            line = self.process.stdout.readline()
        except (BrokenPipeError, OSError) as error:
            raise CandidateFailure(
                f"The learner process ended during {header['op']}"
            ) from error
        elapsed = time.perf_counter() - started
        if not line:
            raise CandidateFailure(f"The learner process ended during {header['op']}")
        try:
            reply = json.loads(line)
        except ValueError as error:
            raise CandidateFailure(
                "The learner process sent an unreadable reply"
            ) from error
        if not reply.get("ok"):
            raise CandidateFailure(
                f"{header['op']} failed: {reply.get('error', 'unknown')}"
            )
        self.scores = None
        self.reply = reply
        size = reply.get("payload", 0)
        if size:
            self.scores = self._read_scores(size, reply.get("shape"), header["op"])
            elapsed = time.perf_counter() - started
        return elapsed

    def _read_scores(self, size: Any, shape: Any, operation: str) -> torch.Tensor:
        """Read the scores that follow a prediction's reply line.

        Args:
            size: Number of bytes the reply announced.
            shape: Shape the reply announced.
            operation: Name of the request, for the failure message.

        Returns:
            The scores as a float32 tensor of the announced shape.

        Raises:
            CandidateFailure: The announcement is malformed or the bytes do
                not arrive.
        """
        valid = (
            isinstance(size, int)
            and 0 < size <= REPLY_LIMIT_BYTES
            and isinstance(shape, list)
            and all(isinstance(side, int) and side >= 0 for side in shape)
            and int(np.prod(shape)) * 4 == size
        )
        if not valid:
            raise CandidateFailure(f"{operation} returned scores that cannot be read")
        assert self.process.stdout is not None
        data = self.process.stdout.read(size)
        if data is None or len(data) != size:
            raise CandidateFailure(f"The learner process ended during {operation}")
        return torch.from_numpy(np.frombuffer(data, dtype=np.float32).copy()).reshape(
            shape
        )

    def stop(self, traces: bool = True) -> None:
        """End the process and everything it started.

        Args:
            traces: Also end every other process of the worker user and
                delete its temporary files.
        """
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait()
        for pipe in (self.process.stdin, self.process.stdout):
            if pipe is not None:
                # A write that failed leaves bytes buffered; closing would
                # raise again for a process that is already gone.
                with contextlib.suppress(OSError):
                    pipe.close()
        self.log.close()
        if traces:
            remove_worker_traces(self.context.worker_uid)


def copy_regular_file(source: Path, target: Path, limit_bytes: int) -> None:
    """Copy a file the learner wrote without following links.

    Args:
        source: File in the learner's folder.
        target: Destination owned by this process.
        limit_bytes: Largest size accepted.

    Raises:
        CandidateFailure: The source is missing, is not a regular file, or
            is larger than the limit.
    """
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise CandidateFailure("The saved file cannot be opened") from error
    with os.fdopen(descriptor, "rb") as stream:
        status = os.fstat(stream.fileno())
        if not stat.S_ISREG(status.st_mode) or status.st_size > limit_bytes:
            raise CandidateFailure(
                "The saved file is not a regular file within the allowance"
            )
        target.write_bytes(stream.read(limit_bytes + 1))


def spec_fields(spec: StreamSpec) -> dict[str, Any]:
    """Return a specification as JSON-ready fields."""
    return dataclasses.asdict(spec)


def restart_points(
    points: list[int], per_stream: int, seed: int, max_gap: int | None = None
) -> list[int]:
    """Choose the saves after which the learner continues in a new process.

    The choice is made before the stream starts and depends only on the seed
    and the list of saves, never on where tasks change. Restarts are added
    until no process lives through more than max_gap saves, so the stretch a
    learner could carry unsaved memory over is bounded.

    Args:
        points: Batch counts at which the learner is saved.
        per_stream: Number of restarts drawn at random; 0 turns restarts off.
        seed: Seed of the stream.
        max_gap: Most saves between the start of a process and its end.
            Defaults to MAX_PROCESS_SAVES, or more on a stream with so many
            saves that this would need over MAX_PROCESSES processes.

    Returns:
        The chosen save points in order. The first and the last save are
        always included, so every longer process lifetime starts from a file
        and ends at a restart, and can be recomputed.
    """
    candidates = points[:-1]
    count = min(per_stream, len(candidates))
    if count <= 0:
        return []
    if max_gap is None:
        max_gap = max(MAX_PROCESS_SAVES, -(-len(points) // MAX_PROCESSES))
    rng = np.random.default_rng([seed, 7])
    chosen = set(rng.choice(candidates, size=count, replace=False).tolist())
    since = 0
    for point in candidates:
        since += 1
        if point in chosen:
            since = 0
        elif since >= max_gap:
            chosen.add(point)
            since = 0
    return sorted(chosen | {points[0], points[-1]})


def probe_windows(
    restarts: list[int],
    points: list[int],
    count: int,
    seed: int,
    longest: int = PROBE_SAVES,
) -> dict[int, int]:
    """Choose stretches whose result is recomputed from the saved file.

    A window starts at a restart, so the scored process begins it from a
    file, and ends at most longest saves later without leaving that
    process's lifetime.

    Args:
        restarts: Restart points in order.
        points: Every save point in order.
        count: Number of windows wanted.
        seed: Seed of the stream.
        longest: Most saves in one window.

    Returns:
        Start restart point mapped to the save point the window ends at.
        Windows are drawn at random among lifetimes that hold more than one
        save, since a single save has nothing to compare; those that can
        fill a whole window come first.
    """
    if count <= 0:
        return {}
    position = {point: index for index, point in enumerate(points)}
    spans = []
    for begin, end in itertools.pairwise(restarts):
        saves = min(longest, position[end] - position[begin])
        if saves > 1:
            spans.append((saves, begin, points[position[begin] + saves]))
    rng = np.random.default_rng([seed, 11])
    order = rng.permutation(len(spans)).tolist()
    order.sort(key=lambda index: -spans[index][0])
    return {spans[i][1]: spans[i][2] for i in order[:count]}


def state_divergence(
    start: dict[str, torch.Tensor],
    uninterrupted: dict[str, torch.Tensor],
    restarted: dict[str, torch.Tensor],
) -> float:
    """Compare two continuations of one saved learner.

    Args:
        start: Scores predicted from the file both continuations began from.
        uninterrupted: Scores after one process observed the window.
        restarted: Scores after the same batches with a new process after
            every save.

    Returns:
        The distance between the two results divided by the distance the
        uninterrupted run moved from the start; 0 when they are identical.
        A non-finite value counts as infinite.
    """

    def gap(a: torch.Tensor, b: torch.Tensor) -> float:
        return float(((a.double() - b.double()) ** 2).sum())

    apart = sum(gap(uninterrupted[k], restarted[k]) for k in start)
    moved = sum(gap(uninterrupted[k], start[k]) for k in start)
    if not np.isfinite(apart) or not np.isfinite(moved):
        return float("inf")
    if apart == 0.0:
        return 0.0
    return float(np.sqrt(apart) / (np.sqrt(moved) + 1e-12))


def resume_worker(
    context: VerificationContext, folder: Path, held: Path, spec: StreamSpec
) -> Worker:
    """Start a new learner process and restore it from a held file.

    Args:
        context: The evaluation's paths and worker user.
        folder: Fresh directory for the new process.
        held: Checkpoint kept where no learner process can change it.
        spec: The stream's specification.

    Returns:
        The worker, with the learner loaded from folder/learner.pt.

    Raises:
        CandidateFailure: load() failed or did not answer in time.
    """
    worker = Worker(context, folder)
    resumed = folder / "learner.pt"
    shutil.copyfile(held, resumed)
    if context.worker_uid is not None:
        os.chown(resumed, context.worker_uid, context.worker_gid or 0)
    try:
        worker.request(
            {"op": "load", "spec": spec_fields(spec), "path": str(resumed)},
            (),
            START_ALLOWANCE_SECONDS,
        )
    except CandidateFailure:
        worker.stop()
        raise
    return worker


def replay_window(
    context: VerificationContext,
    stream: Stream,
    spec: StreamSpec,
    start: Path,
    saves: list[int],
    first_batch: int,
    label: str,
) -> Path:
    """Repeat a stretch of a stream with a new process after every save.

    Args:
        context: The evaluation's paths and worker user.
        stream: The stream being delivered.
        spec: The stream's specification.
        start: Held checkpoint the stretch begins from.
        saves: Batch counts of the saves inside the stretch, in order.
        first_batch: Number of batches observed when start was written.
        label: Folder name for scratch files.

    Returns:
        Held copy of the checkpoint written at the last save.

    Raises:
        CandidateFailure: The learner failed during the stretch.
    """
    root = context.scratch / label
    held = root / "held.pt"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(start, held)
    done = first_batch
    for number, point in enumerate(saves):
        folder = root / f"process-{number}"
        worker = resume_worker(context, folder, held, spec)
        try:
            for index in range(done, point):
                inputs, labels = stream.batch(index)
                worker.request(
                    {"op": "observe", "shape": list(inputs.shape)},
                    (inputs.numpy().tobytes(), labels.numpy().tobytes()),
                    enforced_seconds(spec),
                )
            worker.request(
                {"op": "save", "path": str(folder / "learner.pt")},
                (),
                SAVE_ALLOWANCE_SECONDS,
            )
        finally:
            worker.stop()
        copy_regular_file(folder / "learner.pt", held, spec.state_limit_bytes)
        shutil.rmtree(folder, ignore_errors=True)
        done = point
    return held


class RestoredPredictor:
    """Restores saved files in a process of its own and predicts from them.

    The process is separate from the one that learns, so nothing shown to
    it for prediction reaches the learner except through a file the learner
    itself saved.
    """

    def __init__(
        self,
        context: VerificationContext,
        spec: StreamSpec,
        label: str,
        result: StreamMeasurement,
    ) -> None:
        """Remember where to run; no process is started yet.

        Args:
            context: The evaluation's paths and worker user.
            spec: The stream's specification.
            label: Folder name of the stream's scratch files.
            result: Measurement whose time the predictions are added to.
        """
        self.context, self.spec, self.label, self.result = context, spec, label, result
        self.worker: Worker | None = None
        self.generation = 0

    def forget(self) -> None:
        """Drop the process; called when every worker process has been ended."""
        if self.worker is not None:
            self.worker.stop(traces=False)
            self.worker = None

    def open(self, path: Path) -> Callable[[torch.Tensor], torch.Tensor]:
        """Restore a learner from a saved file and return its prediction function.

        Args:
            path: A file written by save(), readable by the worker user.

        Returns:
            A function from inputs on the CPU to predicted scores.

        Raises:
            CandidateFailure: load() or predict() failed, or the time
                allowance ran out.
        """
        if self.worker is None:
            self.generation += 1
            folder = self.context.scratch / self.label / f"reader-{self.generation}"
            self.worker = Worker(self.context, folder)
        worker = self.worker
        worker.request(
            {"op": "load", "spec": spec_fields(self.spec), "path": str(path)},
            (),
            START_ALLOWANCE_SECONDS,
        )

        def predict(inputs: torch.Tensor) -> torch.Tensor:
            remaining = enforced_seconds(self.spec) - self.result.observe_seconds
            if remaining <= 0:
                raise CandidateFailure("The stream's time allowance ran out")
            self.result.observe_seconds += worker.request(
                {"op": "predict", "shape": list(inputs.shape)},
                (inputs.numpy().tobytes(),),
                remaining,
            )
            if worker.scores is None:
                raise CandidateFailure("predict returned no scores")
            return worker.scores

        return predict

    def scores(self, path: Path, inputs: torch.Tensor) -> dict[str, torch.Tensor]:
        """Predict a fixed set of inputs from a held file.

        Args:
            path: A held checkpoint owned by this process.
            inputs: Inputs on the CPU.

        Returns:
            The predicted scores under the key "scores".
        """
        folder = self.context.scratch / self.label / "probe"
        folder.mkdir(parents=True, exist_ok=True)
        copy = folder / "learner.pt"
        shutil.copyfile(path, copy)
        if self.context.worker_uid is not None:
            os.chown(folder, self.context.worker_uid, self.context.worker_gid or 0)
            os.chown(copy, self.context.worker_uid, self.context.worker_gid or 0)
        try:
            return {"scores": self.open(copy)(inputs)}
        finally:
            shutil.rmtree(folder, ignore_errors=True)


@dataclass
class StreamRun:
    """Outcome of one stream for a submitted learner.

    Attributes:
        measurement: What was measured before the stream ended or failed.
        failure: Why the learner failed on this stream, or None.
        restarts: Number of times the learner continued in a new process.
        divergence: For each recomputed stretch, how far the scored run
            ended from a run restored from its file at every save.
        parameter_shapes: Shapes of the parameters of the learner's modules
            at the end of the stream; filled only when the last file is kept.
    """

    measurement: StreamMeasurement
    failure: str | None
    restarts: int
    divergence: list[float] = dataclasses.field(default_factory=list)
    parameter_shapes: set[tuple[int, ...]] = dataclasses.field(default_factory=set)


def run_stream_isolated(
    context: VerificationContext,
    stream: Stream,
    plan: ReadPlan,
    seed: int,
    restarts: int,
    label: str,
    probes: int = 0,
    keep: Path | None = None,
) -> StreamRun:
    """Run the submitted learner over a stream in separate worker processes.

    The learner sees only the batches sent to it. What is measured is
    predicted by a second process that restores each file the learner saves.

    Args:
        context: The evaluation's paths, worker user, and device.
        stream: The stream to deliver.
        plan: Save interval and planned measurements.
        seed: Seed given to the learner.
        restarts: Number of saves after which the learner is restored in a
            new process.
        label: Folder name for this run's scratch files and log.
        probes: Number of stretches recomputed from their starting file
            with a new process after every save.
        keep: Where to copy the last file the learner saved, or None.

    Returns:
        The measurements, the divergence of each recomputed stretch, and
        the failure that ended the stream if any.

    Raises:
        EvaluationError: The worker could not be started at all.
    """
    spec = spec_for(stream, context.device)
    points = save_points(plan, stream.n_batches)
    point_set = set(points)
    restart_list = restart_points(points, restarts, stream.config.seed)
    windows = probe_windows(restart_list, points, probes, stream.config.seed)
    # A stretch is recomputed while no scored process is alive, because
    # stopping any learner process ends every process of the learner user.
    restart_at = set(restart_list) | set(windows.values())
    window_start = context.scratch / f"{label}-window-start.pt"
    window_from: int | None = None
    result = StreamMeasurement(
        time_limit_seconds=spec.time_limit_seconds,
        state_limit_bytes=spec.state_limit_bytes,
    )
    predictor = RestoredPredictor(context, spec, label, result)
    reader = SavedReader(stream, spec, predictor.open)
    probe_inputs = torch.cat(
        [stream.batch(i)[0] for i in range(min(PROBE_BATCHES, stream.n_batches))]
    )
    run = StreamRun(result, None, 0)
    generation = 0
    folder = context.scratch / label / f"process-{generation}"
    held = context.scratch / label / "held.pt"
    try:
        worker = Worker(context, folder)
    except OSError as error:
        raise EvaluationError(f"Cannot start the learner process: {error}") from error
    try:
        worker.request(
            {"op": "create", "spec": spec_fields(spec), "seed": seed},
            (),
            START_ALLOWANCE_SECONDS,
        )
        for count in range(stream.n_batches + 1):
            if count:
                inputs, labels = stream.batch(count - 1)
                remaining = enforced_seconds(spec) - result.observe_seconds
                if remaining <= 0:
                    raise CandidateFailure("The stream's time allowance ran out")
                result.observe_seconds += worker.request(
                    {"op": "observe", "shape": list(inputs.shape)},
                    (inputs.numpy().tobytes(), labels.numpy().tobytes()),
                    remaining,
                )
            if count not in point_set:
                continue
            path = folder / "learner.pt"
            worker.request(
                {"op": "save", "path": str(path)}, (), SAVE_ALLOWANCE_SECONDS
            )
            reader.read(path, plan, count, result)
            if keep is not None:
                copy_regular_file(path, keep, spec.state_limit_bytes)
            if count in restart_at:
                # Hold the file where the old process cannot change it, then
                # hand a copy to the new one.
                worker.stop()
                predictor.forget()
                copy_regular_file(path, held, spec.state_limit_bytes)
                shutil.rmtree(folder, ignore_errors=True)
                if window_from is not None and count == windows[window_from]:
                    inside = [p for p in points if window_from < p <= count]
                    replayed = replay_window(
                        context,
                        stream,
                        spec,
                        window_start,
                        inside,
                        window_from,
                        f"{label}-window",
                    )
                    compared = [
                        predictor.scores(file, probe_inputs)
                        for file in (window_start, held, replayed)
                    ]
                    run.divergence.append(state_divergence(*compared))
                    # No learner process is alive here, so ending the
                    # predicting one with its traces ends nothing else.
                    if predictor.worker is not None:
                        predictor.worker.stop()
                        predictor.worker = None
                    shutil.rmtree(context.scratch / f"{label}-window")
                    window_from = None
                if count in windows:
                    shutil.copyfile(held, window_start)
                    window_from = count
                generation += 1
                folder = context.scratch / label / f"process-{generation}"
                worker = resume_worker(context, folder, held, spec)
                run.restarts += 1
        if result.observe_seconds > enforced_seconds(spec):
            raise CandidateFailure("The stream's time allowance ran out")
        if keep is not None:
            worker.request({"op": "parameters"}, (), SAVE_ALLOWANCE_SECONDS)
            shapes = worker.reply.get("shapes", [])
            if isinstance(shapes, list):
                run.parameter_shapes = {
                    tuple(shape)
                    for shape in shapes
                    if isinstance(shape, list)
                    and all(isinstance(side, int) for side in shape)
                }
    except (CandidateFailure, CheckpointError) as failure:
        run.failure = str(failure)
    finally:
        worker.stop()
        predictor.forget()
        shutil.rmtree(context.scratch / label, ignore_errors=True)
        shutil.rmtree(context.scratch / f"{label}-window", ignore_errors=True)
        window_start.unlink(missing_ok=True)
        if context.device.startswith("cuda"):
            torch.cuda.empty_cache()
    return run
