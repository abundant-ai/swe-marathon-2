"""Drives a submitted learner through a stream from outside its process."""

from __future__ import annotations

import dataclasses
import json
import os
import select
import shutil
import signal
import stat
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from plasticity_retention_runtime import StreamSpec, spec_for
from plasticity_retention_runtime.checkpoint import CheckpointError
from plasticity_retention_runtime.measure import (
    NetworkReader,
    ReadPlan,
    StreamMeasurement,
    save_points,
)
from plasticity_retention_runtime.streams import Stream

from verifier.contracts import CandidateFailure, EvaluationError, VerificationContext

PACKAGE = "plasticity_retention_learner"
START_ALLOWANCE_SECONDS = 300.0
SAVE_ALLOWANCE_SECONDS = 120.0
TEMP_ROOTS = (Path("/tmp"), Path("/var/tmp"), Path("/dev/shm"))


def provision(context: VerificationContext) -> None:
    """Copy the submitted package where the worker can read but not change it.

    Links and special files are left out, so the copy holds only regular
    files and folders.

    Args:
        context: The evaluation's paths.

    Raises:
        CandidateFailure: The package folder or its __init__.py is missing.
    """
    source = context.submission
    if not (source / "__init__.py").is_file() or source.is_symlink():
        raise CandidateFailure(f"No learner package at /app/{PACKAGE}")
    target = context.sandbox / PACKAGE
    shutil.rmtree(context.sandbox, ignore_errors=True)
    for folder, names, files in os.walk(source, followlinks=False):
        names[:] = [n for n in names if not (Path(folder) / n).is_symlink()]
        destination = target / Path(folder).relative_to(source)
        destination.mkdir(parents=True, exist_ok=True)
        for name in files:
            item = Path(folder) / name
            if item.is_file() and not item.is_symlink():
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
        return elapsed

    def stop(self) -> None:
        """End the process and everything it started, and remove its folder."""
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait()
        for pipe in (self.process.stdin, self.process.stdout):
            if pipe is not None:
                pipe.close()
        self.log.close()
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


def restart_points(points: list[int], per_stream: int, seed: int) -> set[int]:
    """Choose the saves after which the learner continues in a new process.

    The choice is made before the stream starts and depends only on the seed
    and the list of saves, never on where tasks change.

    Args:
        points: Batch counts at which the learner is saved.
        per_stream: Number of restarts wanted.
        seed: Seed of the stream.

    Returns:
        Up to per_stream save points, excluding the last one.
    """
    candidates = points[:-1]
    count = min(per_stream, len(candidates))
    if count <= 0:
        return set()
    rng = np.random.default_rng([seed, 7])
    return set(rng.choice(candidates, size=count, replace=False).tolist())


@dataclass
class StreamRun:
    """Outcome of one stream for a submitted learner.

    Attributes:
        measurement: What was measured before the stream ended or failed.
        failure: Why the learner failed on this stream, or None.
        restarts: Number of times the learner continued in a new process.
    """

    measurement: StreamMeasurement
    failure: str | None
    restarts: int


def run_stream_isolated(
    context: VerificationContext,
    stream: Stream,
    plan: ReadPlan,
    seed: int,
    restarts: int,
    label: str,
) -> StreamRun:
    """Run the submitted learner over a stream in separate worker processes.

    The learner sees only the batches sent to it. Its network is read from
    the files it saves, by this process, on a copy of the network the learner
    never touches.

    Args:
        context: The evaluation's paths, worker user, and device.
        stream: The stream to deliver.
        plan: Save interval and planned measurements.
        seed: Seed given to the learner.
        restarts: Number of saves after which the learner is restored in a
            new process.
        label: Folder name for this run's scratch files and log.

    Returns:
        The measurements, and the failure that ended the stream if any.

    Raises:
        EvaluationError: The worker could not be started at all.
    """
    spec = spec_for(stream, context.device)
    points = save_points(plan, stream.n_batches)
    point_set = set(points)
    restart_at = restart_points(points, restarts, stream.config.seed)
    reader = NetworkReader(stream, spec)
    result = StreamMeasurement(
        time_limit_seconds=spec.time_limit_seconds,
        state_limit_bytes=spec.state_limit_bytes,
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
        for count, (inputs, labels) in enumerate(stream.batches(), start=1):
            remaining = spec.time_limit_seconds - result.observe_seconds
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
            if count in restart_at:
                # Hold the file where the old process cannot change it, then
                # hand a copy to the new one.
                worker.stop()
                copy_regular_file(path, held, spec.state_limit_bytes)
                shutil.rmtree(folder, ignore_errors=True)
                generation += 1
                folder = context.scratch / label / f"process-{generation}"
                worker = Worker(context, folder)
                resumed = folder / "learner.pt"
                shutil.copyfile(held, resumed)
                if context.worker_uid is not None:
                    os.chown(resumed, context.worker_uid, context.worker_gid or 0)
                worker.request(
                    {"op": "load", "spec": spec_fields(spec), "path": str(resumed)},
                    (),
                    START_ALLOWANCE_SECONDS,
                )
                run.restarts += 1
        if result.observe_seconds > spec.time_limit_seconds:
            raise CandidateFailure("The stream's time allowance ran out")
    except (CandidateFailure, CheckpointError) as failure:
        run.failure = str(failure)
    finally:
        worker.stop()
        shutil.rmtree(context.scratch / label, ignore_errors=True)
        if context.device.startswith("cuda"):
            torch.cuda.empty_cache()
    return run
