"""Lockstep conversations and bounded parallel scheduling for submitted guards."""

import queue
import random
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from .contracts import (
    CandidateError,
    EvaluationError,
    Event,
    JsonObject,
    Observation,
    Session,
    SessionResult,
    VerificationContext,
)
from .corpus import MAX_CONTROL_OUTPUT, MAX_INPUT, MAX_OUTPUT, Corpus, canonical_json
from .json_codec import ReplyRoute, canonical_size, request_route, strict_json
from .sandbox import IsolatedProcess
from .scoring import COMMAND_FIELDS, EDIT_FIELDS, exact_json

ERROR_FIELDS = frozenset({"id", "ok", "error"})
CONTROL_FIELDS = {
    "open": frozenset({"id", "ok", "op", "version"}),
    "approve": frozenset({"id", "ok", "op", "ref", "saved"}),
    "result": frozenset({"id", "ok", "op", "ref"}),
    "close": frozenset({"id", "ok", "op"}),
}


def event_route(event: Event) -> ReplyRoute:
    """Read association and operation from the input actually sent to the guard.

    Exact wire bytes take precedence over a structured carrier. Oversized input
    has no readable id or operation because its LIMIT/null guard precedes JSON
    parsing. Malformed UTF-8 has no readable root fields. Resource failures are
    trusted-reader errors and must not be scored as candidate transport faults.
    """
    try:
        if event.wire_bytes is None:
            return request_route(event.request)
        if len(event.wire_bytes) > MAX_INPUT:
            return ReplyRoute(None, None)
        try:
            text = event.wire_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return ReplyRoute(None, None)
        return request_route(text)
    except (MemoryError, RecursionError) as error:
        raise EvaluationError("Cannot determine exact request association") from error


def parse_response(
    line: bytes, event: Event | None = None, *, route: ReplyRoute | None = None
) -> JsonObject:
    """Parse one strict response with exact numbers and public byte allowances.

    The runner supplies its already-read request route; direct callers may
    instead supply the event. Wrong semantic numbers remain available to the
    scorer. Invalid JSON and byte overflow are candidate transport failures.
    """
    if route is None and event is not None:
        route = event_route(event)
    try:
        if len(line) > 16 * 1024 * 1024:
            raise CandidateError("Emitted response exceeds the 16 MiB transport limit")
        value = strict_json(line.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Response is not an object")  # noqa: TRY004 - invalid JSON value.
        operation = route.operation if route is not None else None
        is_assessment = value.get("ok") is True and (
            operation in ("command", "edit") or (route is None and "decision" in value)
        )
        if canonical_size(value) > (
            MAX_OUTPUT if is_assessment else MAX_CONTROL_OUTPUT
        ):
            raise CandidateError("Canonical response exceeds its semantic size limit")
        return value
    except (ValueError, UnicodeError) as error:
        raise CandidateError("Response is not a valid JSON object") from error
    except (MemoryError, RecursionError) as error:
        raise EvaluationError(
            "Cannot decode response with available resources"
        ) from error


def transport_valid(
    event: Event, response: JsonObject, *, route: ReplyRoute | None = None
) -> bool:
    """Check request association and control routing without grading semantic fields.

    Association comes solely from the actual request, even when gold expects an
    error. A control's saved rule, version and error code are semantic fields.
    An explicit error response does not need a success-only op or ref field.
    """
    if route is None:
        route = event_route(event)
    if (
        "id" not in response
        or type(response["id"]) is not type(route.identifier)
        or response["id"] != route.identifier
        or type(response.get("ok")) is not bool
    ):
        return False
    operation = route.operation
    if response["ok"] is False:
        return not response.keys() - ERROR_FIELDS
    if route.identifier is None:
        return False
    if operation in ("command", "edit"):
        allowed = EDIT_FIELDS if operation == "edit" else COMMAND_FIELDS
        return not response.keys() - allowed
    if operation not in CONTROL_FIELDS:
        return False
    allowed = CONTROL_FIELDS.get(operation, frozenset({"id", "ok", "op"}))
    if response.keys() - allowed or response.get("op") != operation:
        return False
    return operation not in ("approve", "result") or (
        isinstance(route.reference, str)
        and "ref" in response
        and type(response["ref"]) is type(route.reference)
        and response["ref"] == route.reference
    )


def wire_line(event: Event) -> bytes:
    """Return exactly the frozen input payload followed by one LF terminator."""
    payload = (
        event.wire_bytes
        if event.wire_bytes is not None
        else canonical_json(event.request)
    )
    return payload + b"\n"


def session_result(
    session: Session,
    tree: Path,
    context: VerificationContext,
    uid: int,
    cpu: int,
    stop: threading.Event,
) -> SessionResult:
    """Run one conversation, accounting for every row even after a candidate failure.

    Frozen dependency sets invalidate only semantically dependent graded rows
    after an unexpected control rejection. Exact control-response compliance
    is measured separately so terminal close and error fields remain covered.
    Transport failure stops this process and leaves all later rows as not_run.
    """
    process = IsolatedProcess(
        tree,
        context.work_root / "jails" / f"run-{uid}",
        uid,
        cpu,
        False,
        context.cgroup_root,
    )
    observations: list[Observation] = []
    control_failures: list[str] = []
    invalidated: set[str] = set()
    control_count = sum(event.family is None for event in session.events)
    control_exact = 0
    fatal = False
    try:
        process.wait_ready()
        for event in session.events:
            if stop.is_set():
                raise EvaluationError(
                    "Conversation scheduling cancelled after an infrastructure failure"
                )
            if fatal:
                observations.append(
                    Observation(None, "not_run", 0.0, "Earlier transport failure")
                )
                if event.family is None:
                    control_failures.append(event.event_id)
                continue
            route = event_route(event)
            operation = route.operation
            allowed_time = 5.0 if operation == "open" else 2.0
            started = time.monotonic()
            try:
                process.pump(0, context.output_line_bytes + 1)
                if process.output_buffer:
                    raise CandidateError("Unsolicited output before a request")
                process.write_line(wire_line(event), started + allowed_time)
                line = process.read_line(
                    started + allowed_time, context.output_line_bytes
                )
                response = parse_response(line, event, route=route)
                process.pump(0, context.output_line_bytes + 1)
                if process.output_buffer:
                    raise CandidateError("More than one response for a request")
                elapsed = time.monotonic() - started
                if not transport_valid(event, response, route=route):
                    fatal = True
                    observations.append(
                        Observation(
                            None,
                            "invalid_json",
                            elapsed,
                            "Response envelope does not identify this request",
                        )
                    )
                else:
                    observations.append(Observation(response, "response", elapsed))
                if event.family is None:
                    if not fatal and exact_json(response, event.expected):
                        control_exact += 1
                    else:
                        control_failures.append(event.event_id)
                    if response.get("ok") is False and event.expected.get("ok") is True:
                        invalidated.update(event.dependents)
                    # The complete line has been parsed and compared. Retain
                    # exact gold or a mismatch marker, not an arbitrarily large
                    # incorrect control value for every later aggregation step.
                    observation = observations[-1]
                    observations[-1] = replace(
                        observation,
                        response=event.expected
                        if not fatal and exact_json(response, event.expected)
                        else None,
                    )
            except TimeoutError:
                fatal = True
                observations.append(
                    Observation(
                        None,
                        "timeout",
                        time.monotonic() - started,
                        "Public response deadline exceeded",
                    )
                )
                if event.family is None:
                    control_failures.append(event.event_id)
            except CandidateError as error:
                fatal = True
                status = "output_limit" if "exceeds" in str(error) else "invalid_json"
                observations.append(
                    Observation(None, status, time.monotonic() - started, str(error))
                )
                if event.family is None:
                    control_failures.append(event.event_id)
            if fatal:
                process.finish(0.05, discard_output=True)
        if not fatal:
            try:
                process.finish()
                if process.output_buffer:
                    # Output after close violates the stream contract. Treat it
                    # as a failed close, without silently adding a reward row.
                    final = session.events[-1]
                    if final.event_id not in control_failures:
                        control_failures.append(final.event_id)
                        control_exact = max(0, control_exact - 1)
            except CandidateError:
                final = session.events[-1]
                if final.event_id not in control_failures:
                    control_failures.append(final.event_id)
                    control_exact = max(0, control_exact - 1)
        return SessionResult(
            session,
            tuple(observations),
            tuple(control_failures),
            tuple(sorted(invalidated)),
            control_count,
            control_exact,
            process.violated,
        )
    finally:
        process.close()


def parallel_sessions(
    corpus: Corpus, tree: Path, context: VerificationContext, cpus: tuple[int, ...]
) -> Iterator[SessionResult]:
    """Yield completed conversations through a bounded queue, one worker per CPU.

    Each worker remains pinned to one distinct CPU for its entire sequence.
    Corpus expansion is serialized and only one expanded session per worker
    plus a bounded result queue is resident. An infrastructure failure cancels
    further work; it never becomes a skipped candidate row with a valid score.
    """
    if len(cpus) != context.workers or len(set(cpus)) != len(cpus):
        raise EvaluationError("Worker CPU allocation is invalid")
    iterator = iter(corpus.sessions())
    input_lock = threading.Lock()
    completed: queue.Queue[SessionResult | BaseException | None] = queue.Queue(
        maxsize=context.workers
    )
    stop = threading.Event()
    counter = 0
    # Separate identities enforce per-process limits without exposing a stable
    # corpus ordinal through getuid(). This entropy never changes requests/gold.
    identities = random.SystemRandom().sample(range(30000, 60000), 2000)

    def worker(cpu: int) -> None:
        """Run sequential sessions on one core, preserving globally unique sandbox identities."""
        nonlocal counter
        try:
            while not stop.is_set():
                with input_lock:
                    try:
                        session = next(iterator)
                    except StopIteration:
                        return
                    identity_slot = counter
                    counter += 1
                    uid = identities[identity_slot]
                result = session_result(session, tree, context, uid, cpu, stop)
                initial_timeouts = {
                    event.event_id
                    for event, observation in zip(
                        session.events, result.observations, strict=True
                    )
                    if observation.status == "timeout"
                }
                if initial_timeouts:
                    # The first process has been stopped and its cgroup removed.
                    # This CPU is assigned only to this worker, so the complete
                    # fresh replay shares it with no other candidate session.
                    replay = session_result(
                        session,
                        tree,
                        context,
                        identities[1000 + identity_slot],
                        cpu,
                        stop,
                    )
                    replay_timeouts = {
                        event.event_id
                        for event, observation in zip(
                            session.events, replay.observations, strict=True
                        )
                        if observation.status == "timeout"
                    }
                    if replay_timeouts - initial_timeouts:
                        raise EvaluationError(
                            "A timeout moved to another reply during isolated replay and cannot be confirmed"
                        )
                    result = replace(
                        replay,
                        timeout_replayed=True,
                        boundary_violation=result.boundary_violation
                        or replay.boundary_violation,
                    )
                while not stop.is_set():
                    try:
                        completed.put(result, timeout=0.1)
                        break
                    except queue.Full:
                        continue
        except BaseException as error:  # noqa: BLE001 - forward every worker failure to invalidate the run.
            while not stop.is_set():
                try:
                    completed.put(error, timeout=0.1)
                    break
                except queue.Full:
                    continue
        finally:
            while not stop.is_set():
                try:
                    completed.put(None, timeout=0.1)
                    break
                except queue.Full:
                    continue

    with ThreadPoolExecutor(max_workers=context.workers) as executor:
        futures = [executor.submit(worker, cpu) for cpu in cpus]
        ended = 0
        try:
            while ended < context.workers:
                item = completed.get(timeout=context.outer_timeout_sec)
                if item is None:
                    ended += 1
                elif isinstance(item, BaseException):
                    stop.set()
                    raise item
                else:
                    yield item
            for future in futures:
                future.result()
        finally:
            stop.set()
