"""Execute one submitted handler using the fixed application interpreter."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from orange_runtime.errors import ApplicationFailure
from orange_runtime.wire import MAX_MESSAGE_BYTES
from orange_runtime.worker.process_rules import end_group

# Worker identities cannot read this package, so their bootstrap lives with the
# public runtime files. It contains no grading detail.
WORKER_BOOTSTRAP = "/opt/resources/orange_runtime/worker/handler.py"


def run_worker(
    root: Path,
    operation: str,
    payload: object,
    uid: int,
    scratch: Path,
    environment: Mapping[str, str],
    deadline: float,
    python: Path,
    alive: Callable[[], bool],
) -> Any:
    """Run a bounded worker without trusting its interpreter, hooks, or logs.

    Args:
        root: Application source directory, separate from trusted runtime code.
        operation: Public handler selected by the broker.
        payload: JSON arguments; only ingestion receives staged source data.
        uid: Unprivileged identity assigned by the broker.
        scratch: Private writable temporary directory owned by uid.
        environment: Allowlisted variables and this session's scoped capability.
        deadline: Absolute monotonic deadline including startup and all searches.
        python: Fixed, root-owned interpreter path.
        alive: Trusted cancellation predicate; never supplied by candidate code.

    Returns:
        Handler result. Successful dispatch is recorded by the caller, never by
        interpreting any claimed call history in the worker's output.

    Raises:
        ApplicationFailure: Deadline, malformed result, or handler failure.
    """
    # Names a worker must not read: the index (except for indexing roles, which
    # the worker re-allows), development artifacts, and verifier staging folders.
    hidden = sorted(
        child.name
        for child in root.iterdir()
        if child.name in {"state", "dev"} or child.name.startswith(".verification-")
    )
    with (
        tempfile.TemporaryFile() as result,
        tempfile.TemporaryFile() as logs,
        tempfile.TemporaryFile() as input_file,
    ):
        input_file.write(
            json.dumps(
                {
                    "root": str(root),
                    "scratch": str(scratch),
                    "operation": operation,
                    "payload": payload,
                    "hidden": hidden,
                }
            ).encode()
        )
        input_file.seek(0)
        child_environment = {
            **environment,
            "ORANGE_RESULT_FD": str(result.fileno()),
            "HOME": str(scratch),
            "TMPDIR": str(scratch),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        process = subprocess.Popen(
            [str(python), "-I", "-S", WORKER_BOOTSTRAP],
            stdin=input_file,
            stdout=logs,
            stderr=logs,
            cwd=root,
            env=child_environment,
            user=uid,
            group=uid,
            extra_groups=[],
            start_new_session=True,
            pass_fds=(result.fileno(),),
        )
        try:
            while process.poll() is None:
                if not alive():
                    raise ApplicationFailure("Owning runtime session ended")
                if time.monotonic() >= deadline:
                    raise ApplicationFailure("Question or operation deadline exceeded")
                if (
                    os.fstat(logs.fileno()).st_size + os.fstat(result.fileno()).st_size
                    > MAX_MESSAGE_BYTES
                ):
                    raise ApplicationFailure("Worker output exceeded 30 MB")
                time.sleep(0.02)
        finally:
            end_group(process.pid)
            process.wait()
        result.seek(0)
        try:
            response = json.loads(result.read(MAX_MESSAGE_BYTES + 1))
        except (ValueError, UnicodeError) as exc:
            logs.seek(max(0, os.fstat(logs.fileno()).st_size - 2000))
            raise ApplicationFailure(
                f"Worker produced no valid result: {logs.read(2000).decode(errors='replace')}"
            ) from exc
        if process.returncode or not response.get("ok"):
            raise ApplicationFailure(str(response.get("error", "Worker failed")))
        return response.get("value")
