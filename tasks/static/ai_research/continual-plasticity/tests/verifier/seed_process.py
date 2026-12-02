"""Trusted process that runs the harness session for one evaluation seed.

Started by ``verifier.evaluation`` as ``python -I -B seed_process.py`` with a
JSON job on standard input. It is the only grader code that imports PyTorch
and the trusted harness copy. It holds the private images, starts the learner
process through ``incremental_cifar.session.run``, and writes one JSON result
file. It never imports submitted code: the harness resolves the learner's
factory inside the learner process.

Result ``status`` values:

* ``running``: written when the session starts, with the ``time.monotonic()``
  value of that moment; only read when the supervisor had to stop this process.
* ``completed``: every increment was measured within the time limit.
* ``learner_failed``: the learner process crashed, ran out of time or memory,
  broke the protocol or returned unusable weights.
* ``evaluation_error``: something on the trusted side is wrong.

Two clocks bound a run. The time limit is on the clock the task publishes: the
sum of the seconds the session records per increment, from announcing an
increment to receiving its final weights. The session's own wall-clock
deadline is longer and also covers what that sum leaves out (starting the
learner process, ``setup``, moving data, measuring accuracy); it only catches
a learner process that stops answering. ``time_clock`` in the result names
the clock that ended a run.

The result file exists, at its full reserved size, before this process starts,
and is rewritten in place, so a learner that fills the disk cannot make the
write fail on a filesystem that overwrites blocks in place.
"""

from __future__ import annotations

import json
import math
import os
import signal
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Any

REASON_LIMIT = 8_000

# Names of the clocks, as in ``verifier.contracts``; this file runs on its own
# and imports nothing from the package.
CLOCK_INCREMENTS = "increment_seconds"
CLOCK_SESSION = "session_wall_deadline"

# Traces of a write the learner user is not allowed to make.
WRITE_REFUSED_MARKERS = (
    "permissionerror",
    "permission denied",
    "read-only file system",
    "cannot be opened",
)
WRITE_HINT = (
    "\nNote: the learner process may create files only inside the directory "
    "that tempfile.gettempdir() returns; every other location is read-only or "
    "out of reach."
)


class _TimeLimitExceeded(Exception):
    """The sum of the recorded increment seconds passed the time limit."""


def explain_learner_failure(reason: str) -> str:
    """Add a pointer to the private temporary directory to a refused write.

    Args:
        reason: The session's description of the learner's failure.

    Returns:
        The reason, followed by ``WRITE_HINT`` when it shows that the
        learner tried to write somewhere it may not; otherwise unchanged.
    """
    lowered = reason.lower()
    if any(marker in lowered for marker in WRITE_REFUSED_MARKERS):
        return reason[-(REASON_LIMIT - len(WRITE_HINT)) :] + WRITE_HINT
    return reason[-REASON_LIMIT:]

# Messages of device errors that mean an allocation failed. PyTorch raises
# most of them as OutOfMemoryError, but cuDNN, cuBLAS and asynchronous CUDA
# errors arrive as plain RuntimeError.
MEMORY_ERROR_MARKERS = (
    "out of memory",
    "cudnn_status_alloc_failed",
    "cublas_status_alloc_failed",
    "cuda_error_out_of_memory",
    "unable to find a valid cudnn algorithm",
)


def device_memory_exhausted(error: BaseException) -> bool:
    """Decide whether a trusted-side error is the device running out of memory.

    The preflight proved that the measurement fits on the device, so during
    a run only the learner process sharing the device can have exhausted it.
    Such an error is the learner's failure, never an evaluation error that a
    submission could provoke by filling the device.

    Args:
        error: The exception ``session.run`` raised.

    Returns:
        True for ``torch.OutOfMemoryError`` and for a ``RuntimeError`` whose
        message is one of the allocation failures in
        ``MEMORY_ERROR_MARKERS``.
    """
    if not isinstance(error, RuntimeError):
        return False
    if any(kind.__name__ == "OutOfMemoryError" for kind in type(error).__mro__):
        return True
    message = str(error).lower()
    return any(marker in message for marker in MEMORY_ERROR_MARKERS)


def _learner_process(
    session: Any, job: dict[str, Any], reference: str, paths: tuple[str, ...]
) -> Any:
    """Describe how the harness starts a learner process for this job.

    Args:
        session: The imported ``incremental_cifar.session`` module.
        job: The decoded job; supplies device, prefix, environment and cwd.
        reference: ``module:factory`` to resolve inside the learner process.
        paths: Directories put first on the learner process's import path.

    Returns:
        A ``session.LearnerProcess``.
    """
    return session.LearnerProcess(
        learner=reference,
        paths=paths,
        device=job["device"],
        command_prefix=tuple(job["command_prefix"]),
        env=dict(job["environment"]),
        cwd=Path(job["cwd"]),
    )


def _load_private_arrays(data: Any, spec: Any, job: dict[str, Any]) -> Any:
    """Load the private images and confirm they match the configuration.

    Args:
        data: The imported ``incremental_cifar.data`` module.
        spec: The evaluated ``ProblemSpec``.
        job: Supplies ``data_dir`` and ``test_per_class``.

    Returns:
        The image arrays: all training images and the private test half.

    Raises:
        RuntimeError: The test split does not hold exactly ``test_per_class``
            images of every class, or a class has too few training images.
    """
    import numpy as np

    arrays = data.load_cifar100(Path(job["data_dir"]), include_test=True)
    counts = np.bincount(arrays.test_labels, minlength=spec.num_classes)
    if (
        counts.shape[0] != spec.num_classes
        or not (counts == job["test_per_class"]).all()
    ):
        raise RuntimeError(
            f"private test split does not hold {job['test_per_class']} images of each class"
        )
    data.split_train_validation(arrays.train_labels, spec)
    return arrays


def _preflight(
    session: Any, data: Any, spec: Any, job: dict[str, Any], device: Any
) -> None:
    """Run the supplied base learner on a tiny problem under the job's isolation.

    Proves, before any submitted code runs, that a learner process can start
    as the learner user, import the harness, use the device and hand back
    weights. A failure here is the evaluation's fault, never the submission's.

    Args:
        session: The imported ``incremental_cifar.session`` module.
        data: The imported ``incremental_cifar.data`` module.
        spec: The evaluated spec; the tiny problem reuses its augmentation
            and normalisation.
        job: Supplies the isolation settings and ``preflight_time_limit``.
        device: Device for the trusted measurement.

    Raises:
        RuntimeError: The run failed or measured no test accuracy.
    """
    tiny = replace(
        spec,
        num_classes=4,
        initial_classes=2,
        classes_per_increment=2,
        epochs_per_increment=1,
        batch_size=8,
        eval_batch_size=8,
        train_per_class=8,
        validation_per_class=2,
    )
    arrays = data.synthetic_arrays(tiny, test_per_class=2, seed=0)
    learner = _learner_process(session, job, "incremental_cifar.baselines:base", ())
    try:
        result = session.run(
            learner, arrays, tiny, 0, device, 1, job["preflight_time_limit"]
        )
    except session.LearnerError as error:
        raise RuntimeError(
            f"preflight run of the base learner failed: {error}"
        ) from error
    if len(result.increments) != 1 or result.increments[0].test_accuracy is None:
        raise RuntimeError("preflight run of the base learner measured nothing")


def run_job(job: dict[str, Any], on_session_start: Any = None) -> dict[str, Any]:
    """Run one seed and classify the outcome.

    Args:
        job: Decoded job with ``harness_dir``, ``data_dir``, ``spec``
            (overrides), ``seed``, ``device``, ``source_dir``,
            ``command_prefix``, ``environment``, ``cwd``, ``time_limit``
            (most seconds for the sum of the increments' ``seconds``),
            ``session_deadline`` (wall-clock seconds the session may take),
            ``test_per_class``, ``preflight``, ``preflight_time_limit`` and,
            optionally, ``reference_class_order``.
        on_session_start: Called with the ``time.monotonic()`` value at
            which the learner's session starts, after every trusted
            preparation and before any submitted code can run.

    Returns:
        A JSON-serialisable result with ``status`` and, when a run started,
        ``class_order``, the measured ``increments``, a ``reason``,
        ``time_clock`` (the clock that ended the run, or empty) and
        ``session_wall_seconds``.
    """
    sys.path.insert(0, job["harness_dir"])
    try:
        import torch
        from incremental_cifar import data, session
        from incremental_cifar.spec import PAPER_SPEC

        overrides = {
            name: tuple(value) if isinstance(value, list) else value
            for name, value in job["spec"].items()
        }
        spec = replace(PAPER_SPEC, **overrides)
        arrays = _load_private_arrays(data, spec, job)
        device = torch.device(job["device"])
        if device.type == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(
                "the accelerator is not available to the trusted process"
            )
        torch.zeros(1, device=device).add_(1).item()
        if job["preflight"]:
            _preflight(session, data, spec, job, device)
    except Exception:  # noqa: BLE001 - every trusted-side fault becomes an evaluation error
        return {
            "status": "evaluation_error",
            "reason": traceback.format_exc()[-REASON_LIMIT:],
        }

    measured: list[dict[str, Any]] = []

    def record(item: Any, _state: Any) -> None:
        measured.append(
            {
                "index": item.index,
                "num_classes": item.num_classes,
                "test_accuracy": item.test_accuracy,
                "validation_accuracy": item.validation_accuracy,
                "seconds": item.seconds,
            }
        )
        spent = math.fsum(entry["seconds"] for entry in measured)
        if spent > job["time_limit"]:
            raise _TimeLimitExceeded(
                f"the increments took {spent:.1f} seconds in total after "
                f"increment index {item.index}; the time limit is "
                f"{job['time_limit']:.1f} seconds (sum of the seconds recorded "
                "per increment)"
            )

    order = [int(c) for c in data.class_order(job["seed"], spec.num_classes)]
    expected_order = job.get("reference_class_order")
    if expected_order is not None and order != [int(c) for c in expected_order]:
        # Found before the learner starts, so no compute is spent on a run
        # that could not be compared with its reference.
        return {
            "status": "evaluation_error",
            "reason": (
                f"seed {job['seed']}: class order differs from the reference "
                "run, which was made with another harness"
            ),
        }
    learner = _learner_process(
        session, job, "learner:make_learner", (job["source_dir"],)
    )
    outcome: dict[str, Any] = {"class_order": order, "increments": measured}
    session_started = time.monotonic()
    if on_session_start is not None:
        on_session_start(session_started)

    def finished(status: str, reason: str, clock: str = "") -> dict[str, Any]:
        return {
            **outcome,
            "status": status,
            "reason": reason,
            "time_clock": clock,
            "session_wall_seconds": time.monotonic() - session_started,
        }

    try:
        session.run(
            learner,
            arrays,
            spec,
            job["seed"],
            device,
            None,
            job["session_deadline"],
            record,
        )
    except _TimeLimitExceeded as error:
        return finished("learner_failed", str(error), CLOCK_INCREMENTS)
    except session.LearnerError as error:
        elapsed = time.monotonic() - session_started
        if elapsed >= job["session_deadline"]:
            spent = math.fsum(entry["seconds"] for entry in measured)
            return finished(
                "learner_failed",
                (
                    f"the session passed its wall-clock deadline of "
                    f"{job['session_deadline']:.0f} seconds, which backs up "
                    f"the time limit of {job['time_limit']:.1f} seconds on the "
                    f"sum of increment seconds ({spent:.1f} seconds recorded "
                    f"over {len(measured)} finished increments): "
                    f"{str(error)[-2000:]}"
                ),
                CLOCK_SESSION,
            )
        return finished("learner_failed", explain_learner_failure(str(error)))
    except Exception as error:  # noqa: BLE001 - classified below
        if device_memory_exhausted(error):
            return finished(
                "learner_failed",
                "accuracy measurement ran out of device memory while the "
                f"learner process held the device: {str(error)[-2000:]}",
            )
        # Every other fault is on the trusted side.
        return finished("evaluation_error", traceback.format_exc()[-REASON_LIMIT:])
    if len(measured) != spec.num_increments or any(
        item["test_accuracy"] is None for item in measured
    ):
        return finished(
            "evaluation_error", "the session returned incomplete measurements"
        )
    return finished("completed", "")


def encode_result(result: dict[str, Any], reserved: int) -> bytes:
    """Encode a result so that it fills the reserved file exactly.

    Args:
        result: The result to write.
        reserved: Size of the result file as the supervisor created it.

    Returns:
        The JSON text padded with spaces to ``reserved`` bytes. A reason too
        long to fit is shortened from the front until it does; a result that
        still does not fit is returned unpadded.
    """
    record = dict(result)
    data = json.dumps(record).encode("utf-8")
    while len(data) > reserved and len(str(record.get("reason", ""))) > 64:
        reason = str(record["reason"])
        record["reason"] = reason[len(reason) // 2 :]
        data = json.dumps(record).encode("utf-8")
    return data.ljust(reserved)


def write_result(path: Path, result: dict[str, Any], reserved: int) -> None:
    """Write a result over the reserved file without allocating new space.

    Args:
        path: The result file. The supervisor created it ``reserved`` bytes
            long; it is created here when missing.
        result: The result to write.
        reserved: Bytes the supervisor reserved.
    """
    data = encode_result(result, reserved)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        written = 0
        while written < len(data):
            written += os.pwrite(descriptor, data[written:], written)
        if len(data) < os.fstat(descriptor).st_size:
            os.ftruncate(descriptor, len(data))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def main() -> int:
    """Read the job, run it and write the result over the reserved file.

    Returns:
        Zero once a result file exists, whatever its status.
    """
    # A polite stop from the supervisor unwinds the session, which stops the
    # learner process, before this process exits.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    job = json.loads(sys.stdin.read())
    started = time.monotonic()
    target = Path(job["result_path"])
    reserved = int(job.get("result_reserved_bytes", 0))

    def session_started(moment: float) -> None:
        write_result(
            target, {"status": "running", "session_started": moment}, reserved
        )

    result = run_job(job, session_started)
    result["session_seconds"] = time.monotonic() - started
    write_result(target, result, reserved)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
