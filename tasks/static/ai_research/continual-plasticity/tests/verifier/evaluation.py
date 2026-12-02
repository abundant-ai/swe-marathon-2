"""Run the evaluation seeds across the configured devices.

One worker thread per device takes seeds from a shared queue. For each seed it
prepares a scratch directory for the learner user, starts a trusted seed
process (``seed_process.py``) with a JSON job, keeps the tail of its standard
error, enforces a backstop on top of the harness's own time limit, and cleans
up everything the learner user left behind.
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from verifier import isolation
from verifier.contracts import (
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
ABANDONED = "another seed failed first, so this seed was not finished"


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
        A ``completed`` or ``learner_failed`` outcome without timing or log;
        the caller adds those.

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
    return SeedOutcome(
        seed=seed,
        device=device,
        status=status,
        reason=str(record.get("reason", "")),
        class_order=order,
        increments=increments,
    )


def _prepare_scratch(run_root: Path, name: str, uid: int | None) -> Path:
    """Create the learner process's working directory.

    Args:
        run_root: The evaluation's root-owned run directory.
        name: Directory name, unique within the run.
        uid: Owner of the directory, or ``None`` to keep the caller's user.

    Returns:
        The new directory, mode 0700, owned by the learner user.

    Raises:
        EvaluationError: The directory cannot be created.
    """
    scratch = run_root / name
    try:
        scratch.mkdir(mode=0o700)
        if uid is not None:
            os.chown(scratch, uid, uid)
    except OSError as error:
        raise EvaluationError(f"cannot prepare {scratch}: {error}") from error
    return scratch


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
        stop: Set when another seed has failed and this one should end.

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
    run_root: Path,
    results_dir: Path,
    preflight: bool,
    stop: threading.Event,
) -> SeedOutcome:
    """Run the submitted learner for one seed on one device slot.

    Args:
        context: Supplies the interpreter, harness and private directories.
        config: Supplies the limits and the data expectations.
        problem: The evaluated problem.
        slot: Device and learner user for this seed.
        seed: The evaluation seed.
        source_dir: Directory holding the staged ``learner`` package.
        run_root: Root-owned directory in which the scratch directory is made.
        results_dir: Root-only directory for the seed process's result file.
        preflight: Run the base-learner self-check first.
        stop: Set by another worker when its seed failed.

    Returns:
        The seed's outcome with timing and log tail.

    Raises:
        EvaluationError: The trusted side failed or the result is unusable.
    """
    scratch = _prepare_scratch(
        run_root, f"run{slot.index}-{os.urandom(4).hex()}", slot.uid
    )
    result_path = results_dir / f"slot{slot.index}-{os.urandom(4).hex()}.json"
    environment = {
        **isolation.learner_environment(
            scratch, slot.visible_devices, os.environ, context.python
        ),
        **context.extra_environment,
    }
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
        "test_per_class": config.test_per_class,
        "preflight": preflight,
        "preflight_time_limit": PREFLIGHT_TIME_LIMIT,
        "result_path": str(result_path),
    }
    started = time.monotonic()
    budget = config.time_limit_seconds + config.backstop_grace_seconds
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
    if unswept:
        return SeedOutcome(
            seed,
            slot.device,
            "learner_failed",
            f"the learner left processes that could not be stopped: {unswept}",
            wall_seconds=wall,
            log_tail=log_tail,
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
    if ending == "backstop":
        return SeedOutcome(
            seed,
            slot.device,
            "learner_failed",
            f"the run did not end within {budget:.0f} seconds; the session was stopped",
            wall_seconds=wall,
            log_tail=log_tail,
        )
    try:
        record = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EvaluationError(
            f"seed process exited with status {process.returncode} and no result: {log_tail[-2000:]}"
        ) from error
    finally:
        result_path.unlink(missing_ok=True)
    outcome = parse_seed_result(record, seed, slot.device, problem)
    return SeedOutcome(
        seed=outcome.seed,
        device=outcome.device,
        status=outcome.status,
        reason=outcome.reason,
        class_order=outcome.class_order,
        increments=outcome.increments,
        wall_seconds=wall,
        log_tail=log_tail,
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

    Called by the ``learner_runs`` check. As soon as one seed fails through
    the learner's fault the remaining seeds are abandoned, because the gate
    is already lost and each further seed costs hours.

    Args:
        context: Supplies paths and whether the preflight runs.
        config: Supplies seeds and limits.
        problem: The evaluated problem.
        slots: Device slots from :func:`plan_slots`.
        source_dir: Directory holding the staged ``learner`` package.
        run_root: Root-owned directory for scratch directories.
        results_dir: Root-only directory for result files.

    Returns:
        One outcome per seed, in configured order.

    Raises:
        EvaluationError: Any seed hit a trusted-side failure.
    """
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
                    run_root,
                    results_dir,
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
            if outcome.status != "completed":
                stop.set()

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
        outcomes.get(seed, SeedOutcome(seed, "", "not_run", ABANDONED))
        for seed in config.seeds
    )
