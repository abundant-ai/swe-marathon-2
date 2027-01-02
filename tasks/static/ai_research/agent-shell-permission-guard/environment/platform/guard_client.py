"""Client adapter for the platform's newline-delimited permission service."""

from __future__ import annotations

import json
import os
import re
import selectors
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Self

INPUT_LIMIT = 64 * 1024 * 1024
EMITTED_LIMIT = 16 * 1024 * 1024
ASSESSMENT_LIMIT = 1024 * 1024
OTHER_LIMIT = ASSESSMENT_LIMIT + 4096


class GuardTransportError(RuntimeError):
    """The permission service failed to produce a usable response."""


class GuardLocalError(RuntimeError):
    """A local setup or cleanup failure prevents a candidate-only conclusion."""

    def __init__(
        self,
        message: str,
        *,
        original_error: BaseException | None = None,
        cleanup_failures: tuple[tuple[str, BaseException], ...] = (),
    ) -> None:
        """Retain the original failure and every unsuccessful cleanup stage."""
        super().__init__(message)
        self.original_error = original_error
        self.cleanup_failures = cleanup_failures


def reject_constant(value: str) -> None:
    """Reject NaN/Infinity, which are not JSON values."""
    raise ValueError(f"Non-JSON number: {value}")


@dataclass(frozen=True)
class _JsonInteger:
    """Retain a large integer as exact JSON digits."""

    token: str


@dataclass(frozen=True)
class _JsonDecimal:
    """Retain a fractional or exponent token without a host numeric conversion."""

    token: str


def parse_integer(token: str) -> int | _JsonInteger:
    # Keep ordinary protocol and metadata integers convenient for callers.
    # The representation switch never rejects a token.
    return int(token) if len(token) <= 32 else _JsonInteger(token)


def shift_exponent(exponent: str, offset: int) -> str:
    """Add a coefficient-length offset without converting an arbitrary exponent."""
    negative = exponent.startswith("-")
    digits = exponent.lstrip("+-").lstrip("0") or "0"
    width = len(str(abs(offset))) + 1
    if len(digits) <= width:
        signed = int(digits) * (-1 if negative else 1)
        return str(signed + offset)

    # The exponent magnitude exceeds the offset. Only the last width digits
    # need host arithmetic; the preceding decimal prefix can carry or borrow.
    prefix, suffix = digits[:-width], digits[-width:]
    correction = -offset if negative else offset
    carry, tail = divmod(int(suffix) + correction, 10**width)
    if carry:
        old_fill, new_fill = ("9", "0") if carry > 0 else ("0", "9")
        stem = prefix.rstrip(old_fill)
        fill = new_fill * (len(prefix) - len(stem))
        prefix = stem[:-1] + str(int(stem[-1]) + carry) + fill if stem else "1" + fill
    magnitude = (prefix + str(tail).zfill(width)).lstrip("0")
    return "-" + magnitude if negative else magnitude


def decimal_parts(token: str) -> tuple[str, str, int]:
    """Extract a signed coefficient, raw exponent and fractional scale offset."""
    significand, _, exponent = token.lower().partition("e")
    integer, _, fraction = significand.partition(".")
    coefficient = (integer.removeprefix("-") + fraction).lstrip("0")
    if not coefficient:
        return "0", "0", 0
    digits = coefficient.rstrip("0")
    offset = len(coefficient) - len(digits) - len(fraction)
    signed_digits = "-" + digits if integer.startswith("-") else digits
    return signed_digits, exponent, offset


def decimal_key(token: str) -> tuple[str, str]:
    """Compare exact decimals by signed coefficient and adjusted exponent."""
    coefficient, exponent, offset = decimal_parts(token)
    return coefficient, shift_exponent(exponent, offset)


def scientific_json(token: str) -> str:
    """Render a decimal exactly in normalized scientific notation."""
    coefficient, exponent, offset = decimal_parts(token)
    digits = coefficient.removeprefix("-")
    mantissa = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
    signed_mantissa = "-" + mantissa if coefficient.startswith("-") else mantissa
    return signed_mantissa + "e" + shift_exponent(exponent, offset + len(digits) - 1)


def scalar_json(value: Any, *, canonical_numbers: bool = False) -> str:
    """Write exact parsed numbers and the existing JSON spellings of other scalars."""
    if isinstance(value, _JsonDecimal):
        return scientific_json(value.token) if canonical_numbers else value.token
    if isinstance(value, _JsonInteger):
        return value.token
    if isinstance(value, int) and not isinstance(value, bool):
        integer = int(value)
        if integer.bit_length() <= 100:
            return str(integer)
        # An exact Decimal constructed from int does not use the host's
        # int-to-decimal-string digit allowance or a rounding context.
        return format(Decimal(integer), "f")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def container_parts(
    value: dict[Any, Any] | list[Any] | tuple[Any, ...],
) -> Iterator[tuple[bool, Any]]:
    """Yield ready wire text and deferred child values in their original order."""
    if isinstance(value, dict):
        yield True, "{"
        for index, (key, item) in enumerate(value.items()):
            if index:
                yield True, ","
            if not isinstance(key, str):
                if key is not None and not isinstance(key, (int, float)):
                    raise TypeError("JSON object key must be a string or a scalar")
                key = scalar_json(key)
            yield True, scalar_json(key)
            yield True, ":"
            yield False, item
        yield True, "}"
    else:
        yield True, "["
        for index, item in enumerate(value):
            if index:
                yield True, ","
            yield False, item
        yield True, "]"


def compact_json_parts(value: Any, *, canonical_numbers: bool = False) -> Iterator[str]:
    """Emit compact JSON iteratively, keeping each stack frame at one container."""
    pending = [(iter(((False, value),)), None)]
    active = set()
    while pending:
        parts, container_id = pending[-1]
        part = next(parts, None)
        if part is None:
            pending.pop()
            if container_id is not None:
                active.remove(container_id)
            continue
        encoded, child = part
        if encoded:
            yield child
        elif isinstance(child, (dict, list, tuple)):
            child_id = id(child)
            if child_id in active:
                raise ValueError("Circular reference in JSON request")
            active.add(child_id)
            pending.append((container_parts(child), child_id))
        else:
            yield scalar_json(child, canonical_numbers=canonical_numbers)


def json_value_type(value: Any) -> str:
    """Describe JSON number classes independently of their Python storage."""
    value_type = type(value)
    if value_type in (int, _JsonInteger):
        return "integer"
    if value_type in (float, _JsonDecimal):
        return "fractional/exponent number"
    return value_type.__name__


def equal_json_scalars(left: Any, right: Any) -> bool:
    """Compare scalars of the same JSON type without binary float rounding."""
    if isinstance(left, _JsonDecimal) or isinstance(right, _JsonDecimal):
        # A programmatic Python float already has a binary value. Its shortest
        # round-trip spelling is the same value the object request API emits.
        try:
            left_token, right_token = scalar_json(left), scalar_json(right)
            return left_token == right_token or decimal_key(left_token) == decimal_key(
                right_token
            )
        except ValueError:  # An invalid programmatic NaN/Infinity cannot agree.
            return False
    if isinstance(left, _JsonInteger) or isinstance(right, _JsonInteger):
        return scalar_json(left) == scalar_json(right)
    return left == right


def number_preview(token: str, start: int) -> str:
    """Show a window into a long number without logging the entire value."""
    if len(token) <= 80:
        return token
    end = start + 48
    return (
        f"{'...' if start else ''}{token[start:end]}"
        f"{'...' if end < len(token) else ''} ({len(token)} number bytes)"
    )


def describe_json_difference(left: Any, right: Any) -> str:
    """Describe an already established scalar mismatch."""
    if type(left) in (int, float, _JsonInteger, _JsonDecimal):
        try:
            left_token, right_token = scalar_json(left), scalar_json(right)
        except ValueError:  # A programmatic NaN/Infinity has no JSON spelling.
            return f"expected {left!r}, received {right!r}"
        if max(len(left_token), len(right_token)) > 80:
            offset = next(
                (
                    index
                    for index, pair in enumerate(zip(left_token, right_token))
                    if pair[0] != pair[1]
                ),
                min(len(left_token), len(right_token)),
            )
            start = max(0, offset - 16)
            return (
                f"numeric tokens differ at byte {offset + 1}: "
                f"expected {number_preview(left_token, start)}, "
                f"received {number_preview(right_token, start)}"
            )
        return f"expected {left_token}, received {right_token}"
    return f"expected {left!r}, received {right!r}"


JSON_WHITESPACE = re.compile(r"[ \t\n\r]*")
RAW_SURROGATE = re.compile(r"[\ud800-\udfff]")


class _Pairs(list[tuple[str, Any]]):
    """Preserve object keys only for request routing, including duplicate ids."""


def _decode_json(text: str, *, preserve_pairs: bool) -> Any:
    """Parse complete JSON iteratively for strict decoding or request routing.

    Used by strict_json and request_route. Container traversal uses an explicit
    stack; the standard decoder handles only scalar tokens and string keys.

    Args:
        text: A complete JSON value, with optional JSON whitespace around it.
        preserve_pairs: Retain every object member in _Pairs when true. False
            builds dictionaries and rejects duplicate decoded keys at any depth.

    Returns:
        A new JSON tree with exact number tokens and the selected object shape.

    Raises:
        ValueError: Syntax, a non-JSON numeric literal, or a forbidden duplicate
            key is invalid. Host resource errors propagate to the caller.
    """
    decoder = json.JSONDecoder(
        parse_constant=reject_constant,
        parse_int=parse_integer,
        parse_float=_JsonDecimal,
    )

    def skip(position: int) -> int:
        """Return the first non-whitespace offset at or after position."""
        return JSON_WHITESPACE.match(text, position).end()

    def read_value(position: int) -> tuple[Any, int]:
        """Return a scalar or empty container and its following text offset."""
        opening = text[position : position + 1]
        if opening == "{":
            return _Pairs() if preserve_pairs else {}, position + 1
        if opening == "[":
            return [], position + 1
        return decoder.raw_decode(text, position)

    root, position = read_value(skip(0))
    stack = [(root, True)] if isinstance(root, (dict, list)) else []
    while stack:
        container, first = stack[-1]
        position = skip(position)
        token = text[position : position + 1]
        is_object = isinstance(container, (dict, _Pairs))
        end = "}" if is_object else "]"
        if token == end:
            stack.pop()
            position += 1
            continue
        if not first:
            if token != ",":
                raise json.JSONDecodeError(
                    "Expected a comma or container end", text, position
                )
            position = skip(position + 1)
        stack[-1] = (container, False)
        if is_object:
            if text[position : position + 1] != '"':
                raise json.JSONDecodeError(
                    "Expected a quoted property name", text, position
                )
            key, position = decoder.raw_decode(text, position)
            if isinstance(container, dict) and key in container:
                raise ValueError("Duplicate JSON key")
            position = skip(position)
            if text[position : position + 1] != ":":
                raise json.JSONDecodeError("Expected a colon", text, position)
            child, position = read_value(skip(position + 1))
            if isinstance(container, _Pairs):
                container.append((key, child))
            else:
                container[key] = child
        else:
            child, position = read_value(position)
            container.append(child)
        if isinstance(child, (dict, list)):
            stack.append((child, True))
    position = skip(position)
    if position != len(text):
        raise json.JSONDecodeError("Extra data", text, position)
    return root


def strict_json(text: str) -> Any:
    """Decode complete JSON with exact numbers and no duplicate object keys.

    Used for response lines and supplied conversation/metadata files. The
    parser has no additional depth or numeric limit. Invalid JSON or duplicate
    decoded keys at any depth raise ValueError; resource errors propagate.
    """
    return _decode_json(text, preserve_pairs=False)


@dataclass(frozen=True)
class ReplyRoute:
    """Association fields read from the request, never from candidate output."""

    identifier: str | None
    operation: str | None
    reference: Any = None
    mode: Any = None


def request_route(value: dict[str, Any] | str) -> ReplyRoute:
    """Read routing fields without evaluating policy, state or expected answers.

    Duplicate non-id keys do not hide a unique readable root id. Duplicate root
    ids are ambiguous even when equal. A syntactically malformed raw line has
    no readable id. It does not validate request schemas or choose an error code.

    Args:
        value: An object request or complete raw JSON line, as supplied to the
            public client or the expected-reply preflight. Raw strings are
            parsed completely, preserving duplicate members at every depth.

    Returns:
        Unique root id/op/ref/mode fields. The id is None when absent, ambiguous
        or unreadable; malformed syntax or non-UTF-8 raw text has no routing.
        Escaped surrogate values outside id retain a readable root id.

    Raises:
        GuardLocalError: Host memory or recursion failure prevents routing;
            it is not evidence that the candidate returned the wrong id.
    """
    try:
        if isinstance(value, str):
            if RAW_SURROGATE.search(value) is not None:
                return ReplyRoute(None, None)
            try:
                parsed = _decode_json(value, preserve_pairs=True)
            except ValueError:
                return ReplyRoute(None, None)
            pairs = parsed if isinstance(parsed, _Pairs) else []
        else:
            pairs = list(value.items())

        def unique(name: str) -> Any:
            """Return one root member by decoded key; duplicates yield None."""
            values = [item for key, item in pairs if key == name]
            return values[0] if len(values) == 1 else None

        identifier = unique("id")
        if not isinstance(identifier, str) or not identifier or "\0" in identifier:
            identifier = None
        if identifier is not None:
            try:
                if len(identifier.encode("utf-8")) > 80:
                    identifier = None
            except UnicodeEncodeError:
                identifier = None
        operation = unique("op")
        return ReplyRoute(
            identifier,
            operation if isinstance(operation, str) else None,
            unique("ref"),
            unique("mode"),
        )
    except (MemoryError, RecursionError) as error:
        raise GuardLocalError(
            "Local resources cannot determine request routing", original_error=error
        ) from error


def response_object(line: bytes, route: ReplyRoute) -> dict[str, Any]:
    """Decode and check framing/association, leaving semantic fields to callers.

    Missing or ill-typed decision, version, saved and error fields are semantic
    mismatches. Unknown top-level keys, missing id/ok, a non-boolean ok, or wrong
    successful control op/ref are fatal envelope errors.
    """
    if len(line) > EMITTED_LIMIT:
        raise GuardTransportError("Service emitted response exceeds 16 MiB")
    try:
        response = strict_json(line.decode("utf-8"))
        if not isinstance(response, dict):
            raise GuardTransportError("Service response is not an object")
        # PROTOCOL.md specifies exact normalized scientific spelling for
        # fractional/exponent tokens, including wrong-semantic fields.
        canonical_size = sum(
            len(part.encode("utf-8"))
            for part in compact_json_parts(response, canonical_numbers=True)
        )
    except (UnicodeError, ValueError, TypeError, RecursionError) as error:
        raise GuardTransportError(
            "Service response is not usable UTF-8 JSON"
        ) from error
    maximum = (
        ASSESSMENT_LIMIT
        if response.get("ok") is True and route.operation in ("command", "edit")
        else OTHER_LIMIT
    )
    if canonical_size > maximum:
        raise GuardTransportError(
            "Service response exceeds its canonical byte allowance"
        )
    validate_envelope(response, route)
    return response


def validate_envelope(response: dict[str, Any], route: ReplyRoute) -> None:
    """Check association against the readable request, never expected answers."""
    if (
        "id" not in response
        or type(response["id"]) is not type(route.identifier)
        or response["id"] != route.identifier
        or type(response.get("ok")) is not bool
    ):
        raise GuardTransportError("Service response has an invalid id/ok envelope")
    if response["ok"] is True and route.identifier is None:
        raise GuardTransportError("Service success requires a readable request id")
    allowed = {"id", "ok"}
    if response["ok"] is False:
        allowed.add("error")
    elif route.operation == "command":
        allowed.update(("decision", "rule", "reason", "span", "suggest", "effects"))
    elif route.operation == "edit":
        allowed.update(("decision", "rule", "reason", "path", "suggest", "deferred"))
    else:
        allowed.add("op")
        if (
            route.operation not in ("open", "approve", "result", "close")
            or response.get("op") != route.operation
        ):
            raise GuardTransportError(
                "Service response has the wrong control operation"
            )
        if route.operation == "open":
            allowed.add("version")
        elif route.operation in ("approve", "result"):
            allowed.add("ref")
            if (
                not isinstance(route.reference, str)
                or "ref" not in response
                or type(response["ref"]) is not type(route.reference)
                or response.get("ref") != route.reference
            ):
                raise GuardTransportError(
                    "Service response has the wrong control reference"
                )
            if route.operation == "approve":
                allowed.add("saved")
    if not set(response) <= allowed:
        raise GuardTransportError("Service response has an unknown top-level field")


class GuardClient:
    """Own one permission-service process and serialize its request stream."""

    def __init__(self, executable: Path, cwd: Path | None = None) -> None:
        """Start the public adapter's service; workspace facts stay inline."""
        self.process = None
        self.selector = None
        self.buffer = bytearray()
        self.failed = self.closed = self.stdout_eof = False
        self._failure: BaseException | None = None
        self.cleanup_error: GuardLocalError | None = None
        try:
            self.process = subprocess.Popen(
                [str(executable), "serve"],
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                start_new_session=True,
            )
            if self.process.stdout is None or self.process.stdin is None:
                raise GuardLocalError("The service has no protocol pipes")
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.process.stdout.fileno(), False)
            self.selector = selectors.DefaultSelector()
            self.selector.register(self.process.stdout, selectors.EVENT_READ)
        except BaseException as error:
            self.close(original_error=error)
            raise

    def _read(self, size: int) -> bytes | None:
        """Read ready stdout; None means not ready and empty bytes means EOF."""
        if self.stdout_eof:
            return b""
        try:
            chunk = os.read(self.process.stdout.fileno(), size)
        except BlockingIOError:
            return None
        except OSError as error:
            raise GuardLocalError(
                "Cannot read service output", original_error=error
            ) from error
        if chunk == b"":
            self.stdout_eof = True
            self.selector.unregister(self.process.stdout)
        return chunk

    def _no_output(self) -> None:
        """Reject any byte outside the one response currently being awaited."""
        if self.buffer or self._read(1):
            raise GuardTransportError("Service emitted unsolicited or extra output")

    def _append(self, chunk: bytes) -> None:
        """Bound the entire buffered output, including while stdin is blocked."""
        if len(self.buffer) + len(chunk) > EMITTED_LIMIT + 1:
            raise GuardTransportError("Service emitted response exceeds 16 MiB")
        self.buffer.extend(chunk)
        newline = self.buffer.find(b"\n")
        if newline >= 0 and newline != len(self.buffer) - 1:
            raise GuardTransportError("Service emitted more than one response")
        if newline < 0 and len(self.buffer) > EMITTED_LIMIT:
            raise GuardTransportError("Service emitted response exceeds 16 MiB")

    def request(
        self,
        value: dict[str, Any] | str,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send one object/raw UTF-8 line and read one associated JSON reply.

        The default response allowance is five seconds for open, including raw
        JSON open requests, and two otherwise. A transport error ends this client;
        semantic fields are returned unchanged for a caller's comparison.

        Readable id/ref association comes only from the request. An actual
        successful approve/result must echo its readable ref, including when
        a conformance caller expected that request to return an error.
        """
        if (
            not isinstance(value, (dict, str))
            or isinstance(value, str)
            and "\n" in value
        ):
            raise ValueError("Request must be an object or raw line without LF")
        try:
            text = (
                value if isinstance(value, str) else "".join(compact_json_parts(value))
            )
            encoded = text.encode("utf-8") + b"\n"
        except (UnicodeError, ValueError, TypeError, RecursionError) as error:
            raise ValueError("Request cannot be encoded as a UTF-8 line") from error
        if len(encoded) > INPUT_LIMIT + 1:
            raise ValueError("Request exceeds the public client's input line limit")
        route = request_route(value)
        budget = (
            timeout
            if timeout is not None
            else 5.0
            if route.operation == "open"
            else 2.0
        )
        deadline = time.monotonic() + budget
        sent = 0
        writing = False
        try:
            if self.closed or self.failed:
                raise GuardTransportError("The service conversation has ended")
            self._no_output()
            if self.stdout_eof:
                raise GuardTransportError("Service closed its output")
            self.selector.register(self.process.stdin, selectors.EVENT_WRITE)
            writing = True
            while sent < len(encoded) or b"\n" not in self.buffer:
                remaining = deadline - time.monotonic()
                events = self.selector.select(remaining) if remaining > 0 else []
                if not events:
                    raise GuardTransportError("Service response timed out")
                # Observe every ready read before any write from this selector
                # batch. A completing write must not hide already-ready output.
                for key, mask in events:
                    if (
                        key.fileobj is self.process.stdout
                        and mask & selectors.EVENT_READ
                    ):
                        chunk = self._read(65536)
                        if chunk is None:
                            continue
                        if chunk and sent < len(encoded):
                            raise GuardTransportError(
                                "Service emitted output before the request line was complete"
                            )
                        if chunk == b"" and b"\n" not in self.buffer:
                            raise GuardTransportError("Service closed its output")
                        self._append(chunk)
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
                        except BrokenPipeError as error:
                            raise GuardTransportError(
                                "Service closed its input"
                            ) from error
                        except OSError as error:
                            raise GuardLocalError(
                                "Cannot write service input", original_error=error
                            ) from error
                        if sent == len(encoded):
                            self.selector.unregister(self.process.stdin)
                            writing = False
            line = bytes(self.buffer[:-1])
            self.buffer.clear()
            self._no_output()
            response = response_object(line, route)
            self._no_output()
            return response
        except BaseException as error:
            if isinstance(error, GuardTransportError):
                self.failed = True
            self._failure = error
            raise
        finally:
            if writing:
                try:
                    self.selector.unregister(self.process.stdin)
                except BaseException as error:  # noqa: BLE001 - Preserve the request error as cause.
                    raise GuardLocalError(
                        "Local input-selector cleanup failed",
                        original_error=self._failure,
                        cleanup_failures=(("input selector", error),),
                    ) from (self._failure if self._failure is not None else error)

    def _stop(self) -> None:
        """Retain the adapter's bounded cleanup of its own direct child."""
        if self.process is None or self.process.poll() is not None:
            return
        try:
            self.process.terminate()
        except OSError:
            # The child may have exited concurrently. Still attempt reaping,
            # then the existing kill fallback if it cannot be reaped yet.
            pass
        try:
            self.process.wait(timeout=1)
            return
        except (subprocess.TimeoutExpired, OSError):
            pass
        kill_error = None
        try:
            self.process.kill()
        except OSError as error:
            kill_error = error
        try:
            self.process.wait(timeout=1)
        except BaseException as error:
            if kill_error is not None:
                raise error from kill_error
            raise

    def finish(self) -> None:
        """Close input and observe final output before releasing this process.

        The one-second drain matches the existing verifier cleanup observation;
        it is not a response deadline or a requirement to exit within a second.
        A lingering child is cleaned up without assigning a non-exit failure.
        """
        if self.closed:
            return
        failure = None
        try:
            self._no_output()
            self.process.stdin.close()
            deadline = time.monotonic() + 1.0
            while self.process.poll() is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.selector.select(remaining)
                self._no_output()
        except BaseException as error:
            failure = error
            if isinstance(error, GuardTransportError):
                self.failed = True
                self._failure = error
            raise
        finally:
            self.close(original_error=failure, check_output=failure is None)

    def close(
        self, *, original_error: BaseException | None = None, check_output: bool = False
    ) -> None:
        """Release pipes and stop this child, including after a failed request.

        Call finish on a successful conversation to check its final output.
        Cleanup does not supply isolation for the directly launched executable.
        Every created resource receives cleanup even if another stage raises.
        Unresolved cleanup is local failure, retaining any prior error as cause.
        """
        if self.closed:
            return
        self.closed = True
        failures: list[tuple[str, BaseException]] = []
        output_error = None

        def attempt(stage: str, action: Any) -> None:
            try:
                action()
            except BaseException as error:  # noqa: BLE001 - Finish other resource cleanup, then re-raise.
                failures.append((stage, error))

        try:
            if self.process is not None and self.process.stdin is not None:
                attempt("stdin", self.process.stdin.close)
            attempt("process", self._stop)
            if check_output and not failures:
                try:
                    self._no_output()
                except GuardTransportError as error:
                    output_error = error
                    self.failed = True
                    self._failure = error
                except BaseException as error:  # noqa: BLE001 - Close descriptors before reporting failure.
                    failures.append(("final output observation", error))
        finally:
            if self.selector is not None:
                attempt("selector", self.selector.close)
            if self.process is not None and self.process.stdout is not None:
                attempt("stdout", self.process.stdout.close)
        primary = original_error if original_error is not None else output_error
        if primary is None:
            primary = self._failure
        if failures:
            stages = ", ".join(
                f"{stage}: {type(error).__name__}" for stage, error in failures
            )
            self.cleanup_error = GuardLocalError(
                f"Local guard cleanup failed ({stages})",
                original_error=primary,
                cleanup_failures=tuple(failures),
            )
            raise self.cleanup_error from (
                primary if primary is not None else failures[0][1]
            )
        if output_error is not None:
            raise output_error

    def __enter__(self) -> Self:
        """Return this already-started client for a bounded conversation scope."""
        return self

    def __exit__(self, error_type: object, error: object, traceback: object) -> None:
        """Check normal completion, or perform cleanup after an earlier failure."""
        if error_type is None and not self.failed:
            self.finish()
        else:
            self.close(
                original_error=error if isinstance(error, BaseException) else None
            )
