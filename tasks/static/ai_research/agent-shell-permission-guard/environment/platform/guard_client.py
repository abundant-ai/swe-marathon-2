"""Client adapter for the platform's newline-delimited permission service."""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import time
from pathlib import Path
from typing import Any, Self


class GuardTransportError(RuntimeError):
    """The permission service failed to produce a usable response."""


class GuardClient:
    """Own one permission-service process and serialize its request stream."""

    def __init__(self, executable: Path, cwd: Path | None = None) -> None:
        """Start the service used by the platform or the example conversation tool.

        Args:
            executable: Path to the built guard entry point accepting `serve`.
            cwd: Optional service working directory; workspace facts stay inline.

        Raises:
            OSError: The service cannot be started.
        """
        self.process = subprocess.Popen(
            [str(executable), "serve"],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
            start_new_session=True,
        )
        if self.process.stdout is None or self.process.stdin is None:
            raise GuardTransportError("The service has no protocol pipes")
        self.buffer = bytearray()
        os.set_blocking(self.process.stdin.fileno(), False)
        os.set_blocking(self.process.stdout.fileno(), False)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def request(
        self, value: dict[str, Any] | str, timeout: float | None = None
    ) -> dict[str, Any]:
        """Send one request and await one bounded JSON response.

        Args:
            value: Public request object, or one raw UTF-8 input line without LF.
                Raw strings let examples demonstrate malformed JSON. The client
                appends exactly one newline in either case.
            timeout: Seconds to wait; defaults to five for open, two otherwise.

        Returns:
            The service response object, without interpreting its policy fields.

        Raises:
            GuardTransportError: Timeout, closed pipe, invalid JSON or oversize
                response. The caller should close the failed service process.
        """
        if (
            not isinstance(value, (dict, str))
            or isinstance(value, str)
            and "\n" in value
        ):
            raise GuardTransportError(
                "Request must be an object or raw line without LF"
            )
        is_open = isinstance(value, dict) and value.get("op") == "open"
        budget = timeout if timeout is not None else 5.0 if is_open else 2.0
        deadline = time.monotonic() + budget
        text = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        )
        encoded = text.encode("utf-8") + b"\n"
        if len(encoded) > 64 * 1024 * 1024 + 1:
            raise GuardTransportError("Request exceeds the stream size limit")
        sent = 0
        self.selector.register(self.process.stdin, selectors.EVENT_WRITE)
        try:
            while sent < len(encoded) or b"\n" not in self.buffer:
                remaining = deadline - time.monotonic()
                events = (
                    self.selector.select(max(0, remaining)) if remaining > 0 else []
                )
                if not events:
                    raise GuardTransportError("Service response timed out")
                for key, mask in events:
                    if (
                        key.fileobj is self.process.stdin
                        and mask & selectors.EVENT_WRITE
                    ):
                        try:
                            sent += os.write(
                                self.process.stdin.fileno(),
                                encoded[sent : sent + 65536],
                            )
                        except BlockingIOError:
                            continue
                        except (BrokenPipeError, OSError) as error:
                            raise GuardTransportError(
                                "Service closed its input"
                            ) from error
                        if sent == len(encoded):
                            self.selector.unregister(self.process.stdin)
                    elif mask & selectors.EVENT_READ:
                        try:
                            chunk = os.read(self.process.stdout.fileno(), 65536)
                        except BlockingIOError:
                            continue
                        if not chunk:
                            raise GuardTransportError("Service closed its output")
                        self.buffer.extend(chunk)
                        newline = self.buffer.find(b"\n")
                        line_size = newline if newline >= 0 else len(self.buffer)
                        if line_size > 16 * 1024 * 1024:
                            raise GuardTransportError(
                                "Service emitted response exceeds 16 MiB"
                            )
        finally:
            if sent < len(encoded):
                self.selector.unregister(self.process.stdin)
        line, _, rest = self.buffer.partition(b"\n")
        self.buffer = bytearray(rest)
        try:
            response = json.loads(
                line, parse_constant=reject_constant, object_pairs_hook=unique_object
            )
        except (UnicodeDecodeError, ValueError) as error:
            raise GuardTransportError("Service response is not UTF-8 JSON") from error
        if not isinstance(response, dict):
            raise GuardTransportError("Service response is not an object")
        try:
            canonical = json.dumps(
                response, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        except UnicodeEncodeError as error:
            raise GuardTransportError(
                "Service response contains an unpaired surrogate"
            ) from error
        assessment = response.get("ok") is True and "decision" in response
        maximum = 1024 * 1024 if assessment else 1024 * 1024 + 4096
        if len(canonical) > maximum:
            raise GuardTransportError(
                "Service response exceeds its canonical byte allowance"
            )
        return response

    def close(self) -> None:
        """Release the adapter's pipes and terminate its service process if needed.

        Called after a conversation or transport failure. This only acts on the
        child started by this client instance, never on another platform process.
        """
        self.selector.close()
        if self.process.stdin is not None:
            self.process.stdin.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=1)
        if self.process.stdout is not None:
            self.process.stdout.close()

    def __enter__(self) -> Self:
        """Return this already-started client for a bounded conversation scope."""
        return self

    def __exit__(self, error_type: object, error: object, traceback: object) -> None:
        """Close this service when a conversation context exits, including errors.

        Args:
            error_type: Exception class supplied by the context manager protocol.
            error: Exception instance, if the body failed.
            traceback: Context-manager traceback value; not inspected.
        """
        self.close()


def reject_constant(value: str) -> None:
    """Reject NaN/Infinity, which are not JSON response values."""
    raise ValueError(f"Non-JSON number: {value}")


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate decoded response keys instead of silently replacing one."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON response key")
        result[key] = value
    return result
