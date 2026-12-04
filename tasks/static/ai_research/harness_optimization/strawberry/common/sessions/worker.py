"""Scoped, request/response transport for submitted memory code."""

from __future__ import annotations

import json
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from process_rules import end_group
from strawberry_sdk import (
    LIMITS,
    MEMORY_PARALLEL_REQUESTS,
    MemoryContext,
    ObservationBatch,
    RecallRequest,
    token_count,
)

from .errors import CandidateFailure, MemoryTimeout
from .memory_pool import MemoryPool

# Every memory process of the run counts toward this one total.
POOL = MemoryPool(LIMITS.memory_bytes)

# Bytes of the memory process's error output kept with a failed call.
ERROR_TAIL_BYTES = 4096


def _keep_tail(stream: Any, tail: bytearray) -> None:
    """Read a process's error output to the end, keeping only its last bytes.

    Args:
        stream: The process's stderr pipe.
        tail: Shared buffer, trimmed to ERROR_TAIL_BYTES as data arrives.
    """
    while chunk := stream.read1(65536):
        tail.extend(chunk)
        del tail[:-ERROR_TAIL_BYTES]


def _diagnosed(
    error: RuntimeError, proc: subprocess.Popen[bytes], tail: bytearray
) -> RuntimeError:
    """Add the memory process's exit status and last error output to a failure.

    Args:
        error: Failure raised while talking to the memory process.
        proc: The process, already stopped.
        tail: Its captured error output.
    Returns:
        A failure of the same type whose message ends with that evidence.
    """
    try:
        code = proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        code = None
    if code is None:
        status = "still running"
    elif code < 0:
        status = f"ended by signal {signal.Signals(-code).name}"
    else:
        status = f"exited with code {code}"
    output = tail.decode("utf-8", "replace").strip() or "none"
    return type(error)(f"{error}. Memory process {status}. Last error output: {output}")


class Worker:
    """One user's memory, run in a fresh process for every delivery."""

    def __init__(
        self,
        command: list[str],
        application: str,
        state: str,
        complete: Callable[[str], str],
        environment: dict[str, str] | None = None,
        prepare: Callable[[], None] | None = None,
    ) -> None:
        """Bind the process launcher and its private state path.

        Args:
            command: Protected launcher in verification, public Python launcher in development.
            application: Candidate package parent as visible within the worker.
            state: Persistent per-user directory as visible within the worker.
            complete: Trusted fixed model endpoint, safe to call from several
                threads. Provider failures propagate.
            environment: Explicit safe interpreter configuration without host credentials.
            prepare: Runs before each process starts and before its clock, to
                give it an empty temporary directory.
        """
        self.command = command
        self.application = application
        self.state = state
        self.complete = complete
        self.environment = environment or {}
        self.prepare = prepare

    def observe(self, batch: ObservationBatch) -> None:
        """Deliver one idempotent session-end batch to a new worker process."""
        self._call("observe", batch.model_dump(mode="json"))

    def recall(self, request: RecallRequest) -> MemoryContext:
        """Validate the returned model and enforce the request's token budget."""
        value = self._call("recall", request.model_dump(mode="json"))
        try:
            result = MemoryContext.model_validate(value)
        except ValueError as exc:
            raise CandidateFailure("Invalid recall response") from exc
        if token_count(result.text) > request.token_budget:
            raise CandidateFailure("Returned memory exceeds requested token allowance")
        return result

    def _call(self, operation: str, payload: dict[str, Any]) -> Any:
        """Execute one memory call and relay any model requests it makes.

        Args:
            operation: Public interface method to call.
            payload: Validated serialized SDK request.
        Returns:
            Worker JSON result. Invalid framing or handler failures lose the visit.
        Raises:
            MemoryTimeout: The call did not finish within its limit in LIMITS,
                counting any model requests it made. The clock runs in this
                trusted process and starts before the submission is imported.
            CandidateFailure: The call failed, or it was the largest in
                progress when all of them together passed LIMITS.memory_bytes.
        """
        if self.prepare is not None:
            self.prepare()
        limit = (
            LIMITS.recall_seconds if operation == "recall" else LIMITS.observe_seconds
        )
        deadline = time.monotonic() + limit
        expired = threading.Event()
        overrun = MemoryTimeout(f"{operation} exceeded its {limit}-second limit")
        request = {
            "operation": operation,
            "payload": payload,
            "application": self.application,
            "state": self.state,
        }
        with subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "TIKTOKEN_CACHE_DIR": "/opt/tokenizers",
                **self.environment,
            },
            start_new_session=True,
        ) as proc:
            assert proc.stdout and proc.stdin and proc.stderr
            # The submission's error output is kept only to explain a failure.
            tail = bytearray()
            reader = threading.Thread(
                target=_keep_tail, args=(proc.stderr, tail), daemon=True
            )
            reader.start()

            def stop() -> None:
                """Terminate the process group, including any surviving work."""
                try:
                    end_group(proc.pid)
                except PermissionError:
                    # macOS reports a group whose only process has already been
                    # killed this way. Confirm it is gone, or fail loudly.
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        raise PermissionError(
                            "Could not end the memory process"
                        ) from None

            def expire() -> None:
                """Record that the limit passed, then end the memory process."""
                expired.set()
                stop()

            timer = threading.Timer(limit, expire)
            timer.daemon = True
            timer.start()
            POOL.admit(proc.pid)
            try:
                return self._converse(
                    proc, request, deadline, expired, overrun, timer, stop
                )
            except RuntimeError as exc:
                # Includes CandidateFailure and MemoryTimeout; the process is stopped.
                reader.join(timeout=2)
                failure = exc
                held = POOL.stopped(proc.pid)
                # A process the pool ended is the submission's failure even
                # if it had not finished starting. A timeout keeps its own
                # type, and so does a provider failure, which ends the run.
                if held is not None and (
                    type(exc) is RuntimeError
                    or (
                        isinstance(exc, CandidateFailure)
                        and not isinstance(exc, MemoryTimeout)
                    )
                ):
                    failure = CandidateFailure(
                        f"{operation} was stopped holding {held} bytes: memory "
                        f"calls in progress passed {POOL.limit} bytes together"
                    )
                raise _diagnosed(failure, proc, tail) from exc
            finally:
                POOL.release(proc.pid)

    def _converse(
        self,
        proc: subprocess.Popen[bytes],
        request: dict[str, Any],
        deadline: float,
        expired: threading.Event,
        overrun: MemoryTimeout,
        timer: threading.Timer,
        stop: Callable[[], None],
    ) -> Any:
        """Exchange the request, model relays and result with a started process.

        Model requests are answered off this thread, MEMORY_PARALLEL_REQUESTS at
        a time, and each reply carries the number of the request it answers. A
        store that asks from several threads therefore gets its answers in
        parallel and never another thread's.

        Args:
            proc: Memory process that has not yet sent its ready line.
            request: Operation, payload and paths for the submission.
            deadline: Monotonic time at which the call expires.
            expired: Set by the kill timer when the limit passes.
            overrun: Failure to raise for a call past its limit.
            timer: Kill timer, cancelled when the exchange ends.
            stop: Ends the process group.
        Returns:
            Worker JSON result.
        Raises:
            CandidateFailure: The submission failed or sent invalid output.
            MemoryTimeout: The call ran past its limit, whether in its own work
                or waiting on a model request. An unanswered request is
                retried by the model client, but only recall and observe have
                a limit that fails the visit.
            RuntimeError: The sandbox did not start.
            Exception: A model request failed for a reason other than time.
                That is an infrastructure error, not the submission's.
        """
        assert proc.stdout and proc.stdin
        stdin = proc.stdin
        sending = threading.Lock()
        ended = threading.Event()
        failures: list[BaseException] = []
        relay = ThreadPoolExecutor(max_workers=MEMORY_PARALLEL_REQUESTS)

        def answer(number: Any, prompt: Any) -> None:
            """Serve one model request and send back its numbered reply."""
            reply: dict[str, Any]
            if not isinstance(prompt, str) or token_count(prompt) > 16384:
                reply = {
                    "id": number,
                    "error": "Prompt must be text of at most 16,384 tokens",
                }
            else:
                try:
                    reply = {"id": number, "text": self.complete(prompt)}
                except TimeoutError:
                    # The provider outlasted the whole memory call. The kill
                    # timer has already ended it as an overrun.
                    return
                except Exception as exc:  # noqa: BLE001 - handed to the reading thread
                    failures.append(exc)
                    stop()
                    return
            if ended.is_set():
                return
            try:
                with sending:
                    stdin.write(json.dumps(reply).encode() + b"\n")
                    stdin.flush()
            except (OSError, ValueError):
                # The process ended while its request was being answered.
                pass

        try:
            if proc.stdout.readline(128) != b'{"ready": true}\n':
                raise RuntimeError(
                    "Memory worker isolation or interpreter startup failed"
                )
            with sending:
                stdin.write(json.dumps(request).encode() + b"\n")
                stdin.flush()
            while True:
                line = proc.stdout.readline()
                if failures:
                    raise failures[0]
                if not line:
                    # Output closed: let the process finish exiting so its
                    # own exit status, not the cleanup kill, is reported.
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                    raise CandidateFailure("Memory method failed")
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError) as exc:
                    raise CandidateFailure("Invalid worker response") from exc
                if not isinstance(event, dict):
                    raise CandidateFailure("Invalid worker event")
                if "result" in event:
                    if expired.is_set() or time.monotonic() >= deadline:
                        raise overrun
                    return event["result"]
                # The number of requests is not limited; the call's time is.
                relay.submit(answer, event.get("id"), event.get("model"))
        except BrokenPipeError as exc:
            if expired.is_set():
                raise overrun from exc
            raise CandidateFailure("Memory process ended before responding") from exc
        except CandidateFailure as exc:
            # A process killed at the limit looks like a crash or a cut-off line.
            if expired.is_set():
                raise overrun from exc
            raise
        finally:
            ended.set()
            timer.cancel()
            stop()
            # Never block on requests that have already been given up on.
            relay.shutdown(wait=False, cancel_futures=True)
