"""Run the evaluation seeds across the configured devices.

One worker thread per device takes seeds from a shared queue. For each seed it
prepares a scratch directory for the learner user, starts a trusted seed
process (``seed_process.py``) with a JSON job, keeps the tail of its standard
error, enforces a backstop behind the session's own clocks, and cleans up
everything the learner user left behind.

Three clocks, from tightest to loosest. The time limit bounds the sum of the
seconds recorded per increment, which is the clock the task publishes. The
session's wall-clock deadline (1.15 times the limit plus a grace) also covers
start-up and measurement and catches a learner process that stops answering.
The supervisor's backstop, later still, stops a seed process that has not
returned. Every outcome names the clock that ended it.

Scratch directories and result files for all seeds are created before any
learner process starts, the result files at their full size, so that a learner
filling the disk cannot keep the trusted side from recording its own seed or a
later one. Two cases are left. On a filesystem that never overwrites a block
in place (copy-on-write), the rewrite of a result can still fail; the seed
process then exits without a result, which is an evaluation error. And the
base-learner self-check that opens each device slot runs while seeds on other
slots may already be training, so a disk filled in those first minutes can
fail that self-check, again as an evaluation error. Neither can raise a
reward: an evaluation error publishes none.
"""

from __future__ import annotations

import json
import math
import os
import queue
import select
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from verifier import isolation
from verifier.contracts import (
    CLOCK_INCREMENTS,
    CLOCK_SESSION,
    CLOCK_SUPERVISOR,
    EvaluationError,
    GradingConfig,
    IncrementMeasurement,
    Problem,
    SeedOutcome,
    VerificationContext,
)

SEED_PROCESS = Path(__file__).resolve().with_name("seed_process.py")
LOG_TAIL_BYTES = 64_000
PREFLIGHT_TIME_LIMIT = 900.0
ABANDONED = "the evaluation failed on another seed, so this seed was not finished"
NO_SLOT_LEFT = (
    "not run: on every device the learner had left processes that could not be "
    "stopped, so no device was left to run this seed on"
)
# Size at which every result file is created before the learner starts. A
# result holds at most a reason of a few thousand characters, the class order
# and one short record per increment.
RESULT_RESERVED_BYTES = 256 * 1024
CLOCKS = ("", CLOCK_INCREMENTS, CLOCK_SESSION)


@dataclass(frozen=True)
class SeedFiles:
    """What one seed needs on disk, made before any learner process starts.

    Attributes:
        scratch: The learner process's working, home and temporary
            directory; root-owned until the seed starts.
        result_path: The reserved result file, in a root-only directory.
    """

    scratch: Path
    result_path: Path


@dataclass(frozen=True)
class DeviceSlot:
    """One device and the user its learner processes run as.

    Attributes:
        index: Position of the device in the configuration.
        device: Configured device string.
        uid: Uid of the slot's learner user, or ``None`` when privileges are
            not dropped.
        visible_devices: Value of ``CUDA_VISIBLE_DEVICES`` for both
            processes of a seed; ``None`` leaves it unset.
        local_device: Device name used inside the processes.
        command_prefix: Arguments placed before the learner's Python command.
    """

    index: int
    device: str
    uid: int | None
    visible_devices: str | None
    local_device: str
    command_prefix: tuple[str, ...]


def plan_slots(
    devices: Sequence[str],
    drop_privileges: bool,
    base_uid: int,
    namespaces: Sequence[str] = (),
    process_limit: int | None = None,
) -> tuple[DeviceSlot, ...]:
    """Assign a learner user and a command prefix to every configured device.

    Each slot gets its own uid so that the sweep after one seed cannot stop a
    learner process of a seed still running on another device.

    Args:
        devices: Device strings from the configuration.
        drop_privileges: Whether learner processes change user.
        base_uid: Uid of the first slot; slot ``i`` uses ``base_uid + i``.
        namespaces: Namespaces every learner process gets, from
            ``isolation.available_namespaces``.
        process_limit: Most processes a learner user may have, or ``None``.

    Returns:
        One slot per device, in order.

    Raises:
        EvaluationError: A device string is not supported.
    """
    slots: list[DeviceSlot] = []
    for index, device in enumerate(devices):
        visible, local = isolation.device_binding(device)
        uid = base_uid + index if drop_privileges else None
        prefix = isolation.learner_command_prefix(uid, namespaces, process_limit)
        slots.append(DeviceSlot(index, device, uid, visible, local, prefix))
    return tuple(slots)


def parse_seed_result(
    record: Mapping[str, Any], seed: int, device: str, problem: Problem
) -> SeedOutcome:
    """Turn a seed process's result file into an outcome.

    Args:
        record: Decoded result written by ``seed_process.py``.
        seed: The evaluation seed of the job.
        device: Configured device the job ran on.
        problem: The evaluated problem, for the expected increment count.

    Returns:
        A ``completed`` or ``learner_failed`` outcome without the
        supervisor's timing or the log; the caller adds those.

    Raises:
        EvaluationError: The trusted side reported an error, or the result
            is malformed.
    """
    status = record.get("status")
    if status == "evaluation_error":
        raise EvaluationError(f"seed process failed: {record.get('reason', '')}")
    if status not in ("completed", "learner_failed"):
        raise EvaluationError(f"seed process returned an unknown status {status!r}")
    try:
        increments = tuple(
            IncrementMeasurement(
                index=int(item["index"]),
                num_classes=int(item["num_classes"]),
                test_accuracy=float(item["test_accuracy"]),
                validation_accuracy=float(item["validation_accuracy"]),
                seconds=float(item["seconds"]),
            )
            for item in record["increments"]
        )
        order = tuple(int(c) for c in record["class_order"])
    except (KeyError, TypeError, ValueError) as error:
        raise EvaluationError(f"seed process result is malformed: {error}") from error
    if not all(
        math.isfinite(item.test_accuracy) and 0.0 <= item.test_accuracy <= 1.0
        for item in increments
    ):
        raise EvaluationError("seed process result holds an impossible accuracy")
    if [item.index for item in increments] != list(range(len(increments))):
        raise EvaluationError("seed process result lists increments out of order")
    if status == "completed" and len(increments) != problem.num_increments:
        raise EvaluationError("seed process reported an incomplete run as completed")
    clock = record.get("time_clock", "")
    if clock not in CLOCKS or (status == "completed" and clock):
        raise EvaluationError(f"seed process reported an unusable clock {clock!r}")
    session_wall = record.get("session_wall_seconds")
    if session_wall is not None and (
        isinstance(session_wall, bool)
        or not isinstance(session_wall, (int, float))
        or not math.isfinite(session_wall)
    ):
        raise EvaluationError("seed process result holds an unusable session time")
    return SeedOutcome(
        seed=seed,
        device=device,
        status=status,
        reason=str(record.get("reason", "")),
        class_order=order,
        increments=increments,
        time_clock=clock,
        session_wall_seconds=session_wall,
    )


def prepare_seed_files(
    seeds: Sequence[int], run_root: Path, results_dir: Path
) -> dict[int, SeedFiles]:
    """Create every seed's scratch directory and reserved result file.

    Called once, before any learner process exists. Nothing the trusted side
    needs for a later seed is left to be created while submitted code can
    use up the disk.

    Args:
        seeds: The evaluation seeds.
        run_root: The evaluation's root-owned run directory.
        results_dir: Root-only directory for the result files.

    Returns:
        Per seed, a scratch directory (mode 0700, still owned by the caller)
        and a result file of ``RESULT_RESERVED_BYTES`` spaces whose blocks
        are on disk.

    Raises:
        EvaluationError: A directory or file cannot be created.
    """
    files: dict[int, SeedFiles] = {}
    for position, seed in enumerate(seeds):
        scratch = run_root / f"run{position}-{os.urandom(4).hex()}"
        result_path = results_dir / f"seed{position}-{os.urandom(4).hex()}.json"
        try:
            scratch.mkdir(mode=0o700)
            descriptor = os.open(
                result_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            try:
                os.write(descriptor, b" " * RESULT_RESERVED_BYTES)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError as error:
            raise EvaluationError(
                f"cannot prepare the files of seed {seed}: {error}"
            ) from error
        files[seed] = SeedFiles(scratch, result_path)
    return files


def _read_result(path: Path) -> dict[str, Any] | None:
    """Read a reserved result file.

    Args:
        path: The file the seed process rewrites in place.

    Returns:
        The decoded object, or ``None`` when the file still holds only its
        reservation, is half written or cannot be read.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _supervise(
    process: subprocess.Popen[bytes], deadline: float, stop: threading.Event
) -> tuple[bytes, str]:
    """Wait for a seed process while keeping the tail of its standard error.

    The learner process shares that standard error, so the amount kept is
    bounded and reading never depends on the pipe reaching end-of-file: a
    stray process holding it open cannot stall the grader.

    Args:
        process: The seed process, started with ``stderr=PIPE``.
        deadline: ``time.monotonic()`` value after which it is stopped.
        stop: Set when the trusted side failed on another seed and this one
            should end.

    Returns:
        The last ``LOG_TAIL_BYTES`` of standard error and how the wait ended:
        ``exited``, ``backstop`` or ``abandoned``.
    """
    descriptor = process.stderr.fileno()
    os.set_blocking(descriptor, False)
    tail = bytearray()
    ending = "exited"

    def drain() -> bool:
        try:
            chunk = os.read(descriptor, 1 << 16)
        except BlockingIOError:
            return False
        except OSError:
            return False
        tail.extend(chunk)
        del tail[:-LOG_TAIL_BYTES]
        return bool(chunk)

    while process.poll() is None:
        if stop.is_set() or time.monotonic() > deadline:
            ending = "abandoned" if stop.is_set() else "backstop"
            process.terminate()  # lets the session stop its learner process
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
            process.wait()
            break
        if select.select([descriptor], [], [], 0.5)[0]:
            drain()
    for _ in range(64):
        if not drain():
            break
    return bytes(tail), ending


def run_seed(
    context: VerificationContext,
    config: GradingConfig,
    problem: Problem,
    slot: DeviceSlot,
    seed: int,
    source_dir: Path,
    files: SeedFiles,
    preflight: bool,
    stop: threading.Event,
) -> SeedOutcome:
    """Run the submitted learner for one seed on one device slot.

    Args:
        context: Supplies the interpreter, harness and private directories,
            and the reference run whose class order the seed must reproduce.
        config: Supplies the limits and the data expectations.
        problem: The evaluated problem.
        slot: Device and learner user for this seed.
        seed: The evaluation seed.
        source_dir: Directory holding the staged ``learner`` package.
        files: The seed's scratch directory and reserved result file, from
            :func:`prepare_seed_files`.
        preflight: Run the base-learner self-check first.
        stop: Set by another worker when the trusted side failed there.

    Returns:
        The seed's outcome with timing, log tail and, when a clock ended the
        run, which one.

    Raises:
        EvaluationError: The trusted side failed or the result is unusable,
            including a seed process that had to be stopped before its
            session started, when no submitted code had run.
    """
    scratch, result_path = files.scratch, files.result_path
    if slot.uid is not None:
        try:
            os.chown(scratch, slot.uid, slot.uid)
        except OSError as error:
            raise EvaluationError(f"cannot prepare {scratch}: {error}") from error
    environment = {
        **isolation.learner_environment(
            scratch, slot.visible_devices, os.environ, context.python
        ),
        **context.extra_environment,
    }
    reference = context.references.get(seed)
    job = {
        "harness_dir": str(context.harness_dir),
        "data_dir": str(context.private_dir / "data" / "cifar-100-python"),
        "spec": dict(config.spec_overrides),
        "seed": seed,
        "device": slot.local_device,
        "source_dir": str(source_dir),
        "command_prefix": list(slot.command_prefix),
        "environment": environment,
        "cwd": str(scratch),
        "time_limit": config.time_limit_seconds,
        "session_deadline": config.session_deadline_seconds,
        "test_per_class": config.test_per_class,
        "preflight": preflight,
        "preflight_time_limit": PREFLIGHT_TIME_LIMIT,
        "result_path": str(result_path),
        "result_reserved_bytes": RESULT_RESERVED_BYTES,
        "reference_class_order": (
            list(reference.class_order) if reference is not None else None
        ),
    }
    started = time.monotonic()
    budget = config.session_deadline_seconds + config.backstop_grace_seconds
    if preflight:
        budget += PREFLIGHT_TIME_LIMIT
    try:
        process = subprocess.Popen(
            [str(context.python), "-I", "-B", str(SEED_PROCESS)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env={
                **isolation.trusted_environment(slot.visible_devices, os.environ),
                **context.extra_environment,
            },
            cwd="/",
            start_new_session=True,
        )
    except OSError as error:
        raise EvaluationError(f"cannot start the seed process: {error}") from error
    try:
        try:
            process.stdin.write(json.dumps(job).encode("utf-8"))
            process.stdin.close()
        except OSError:
            pass
        tail, ending = _supervise(process, started + budget, stop)
        stopped_at = time.monotonic()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stderr.close()
        unswept = ""
        try:
            isolation.clean_after_learner(slot.uid, scratch, context.python)
        except EvaluationError as error:
            # Only code the learner started can still be running under its
            # user, so processes that resist the sweep are its failure.
            unswept = str(error)
    wall = time.monotonic() - started
    log_tail = tail.decode("utf-8", "replace")
    record = _read_result(result_path)
    result_path.unlink(missing_ok=True)
    if unswept:
        return SeedOutcome(
            seed,
            slot.device,
            "learner_failed",
            f"the learner left processes that could not be stopped: {unswept}",
            wall_seconds=wall,
            log_tail=log_tail,
            slot_unusable=True,
        )
    if ending == "abandoned":
        return SeedOutcome(
            seed,
            slot.device,
            "not_run",
            ABANDONED,
            wall_seconds=wall,
            log_tail=log_tail,
        )
    finished = record is not None and record.get("status") != "running"
    if ending == "backstop" and not finished:
        return _backstop_outcome(
            config, seed, slot.device, record, budget, stopped_at, wall, log_tail
        )
    if not finished:
        raise EvaluationError(
            f"seed process exited with status {process.returncode} and no result: "
            f"{log_tail[-2000:]}"
        )
    outcome = parse_seed_result(record, seed, slot.device, problem)
    return replace(outcome, wall_seconds=wall, log_tail=log_tail)


def _backstop_outcome(
    config: GradingConfig,
    seed: int,
    device: str,
    record: Mapping[str, Any] | None,
    budget: float,
    stopped_at: float,
    wall: float,
    log_tail: str,
) -> SeedOutcome:
    """Classify a seed process that the supervisor had to stop.

    Args:
        config: Supplies the session's wall-clock deadline.
        seed: The evaluation seed.
        device: Configured device the job ran on.
        record: What the result file held when the process was stopped:
            nothing, or the note that the session had started. A process
            that had already written its result is not passed here; its
            result is used.
        budget: Seconds the supervisor allowed.
        stopped_at: ``time.monotonic()`` value when the process was stopped.
        wall: Seconds the seed process took.
        log_tail: Tail of its standard error.

    Returns:
        A ``learner_failed`` outcome on the supervisor's clock. It records
        whether the session's own deadline had already passed: if it had,
        the session should have ended the run itself and did not.

    Raises:
        EvaluationError: The session had not started, so only trusted code
            and the supplied base learner had run.
    """
    moment = record.get("session_started") if record is not None else None
    if isinstance(moment, bool) or not isinstance(moment, (int, float)):
        raise EvaluationError(
            f"the seed process did not end within {budget:.0f} seconds and was "
            "stopped before the learner's session started, so no submitted "
            f"code had run: {log_tail[-2000:]}"
        )
    session_wall = stopped_at - float(moment)
    fired = session_wall >= config.session_deadline_seconds
    return SeedOutcome(
        seed,
        device,
        "learner_failed",
        (
            f"the run did not end within {budget:.0f} seconds and the seed "
            f"process was stopped by the supervisor's backstop, "
            f"{session_wall:.0f} seconds into the session; the session's own "
            f"wall-clock deadline of {config.session_deadline_seconds:.0f} "
            f"seconds had {'already passed' if fired else 'not passed yet'}"
        ),
        wall_seconds=wall,
        log_tail=log_tail,
        time_clock=CLOCK_SUPERVISOR,
        session_wall_seconds=session_wall,
        session_deadline_fired=fired,
    )


def run_seeds(
    context: VerificationContext,
    config: GradingConfig,
    problem: Problem,
    slots: Sequence[DeviceSlot],
    source_dir: Path,
    run_root: Path,
    results_dir: Path,
) -> tuple[SeedOutcome, ...]:
    """Run every evaluation seed, one learner process per device at a time.

    Called by the ``learner_runs`` check. A seed that fails through the
    learner's fault costs only that seed: the remaining seeds still run, and
    the failed one counts as zero in the late accuracy. Only a trusted-side
    failure stops the other workers.

    One case takes a device out of use. When the learner leaves processes
    under its user that cannot be stopped, a later seed on that device would
    share the user and the GPU with them, so the worker takes no further
    seed. The other devices finish the queue; seeds that no device is left
    for are recorded as failed by the learner.

    Args:
        context: Supplies paths and whether the preflight runs.
        config: Supplies seeds and limits.
        problem: The evaluated problem.
        slots: Device slots from :func:`plan_slots`.
        source_dir: Directory holding the staged ``learner`` package.
        run_root: Root-owned directory for scratch directories.
        results_dir: Root-only directory for result files.

    Returns:
        One outcome per seed, in configured order, each ``completed`` or
        ``learner_failed``.

    Raises:
        EvaluationError: Any seed hit a trusted-side failure, or the seeds'
            files could not be prepared.
    """
    files = prepare_seed_files(config.seeds, run_root, results_dir)
    pending: queue.SimpleQueue[int] = queue.SimpleQueue()
    for seed in config.seeds:
        pending.put(seed)
    outcomes: dict[int, SeedOutcome] = {}
    errors: list[BaseException] = []
    stop = threading.Event()
    lock = threading.Lock()

    def work(slot: DeviceSlot) -> None:
        first = True
        while not stop.is_set():
            try:
                seed = pending.get_nowait()
            except queue.Empty:
                return
            try:
                outcome = run_seed(
                    context,
                    config,
                    problem,
                    slot,
                    seed,
                    source_dir,
                    files[seed],
                    context.preflight and first,
                    stop,
                )
            except BaseException as error:  # noqa: BLE001 - re-raised by the caller after all workers stop
                with lock:
                    errors.append(error)
                stop.set()
                return
            first = False
            with lock:
                outcomes[seed] = outcome
            if outcome.slot_unusable:
                return

    workers = [
        threading.Thread(target=work, args=(slot,), daemon=True) for slot in slots
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    if errors:
        first_error = errors[0]
        if isinstance(first_error, EvaluationError):
            raise first_error
        raise EvaluationError(f"seed worker failed: {first_error!r}") from first_error
    return tuple(
        outcomes.get(seed, SeedOutcome(seed, "", "learner_failed", NO_SLOT_LEFT))
        for seed in config.seeds
    )
