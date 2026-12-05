"""Broker-owned capability, identity, and dispatch records."""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from orange_runtime.errors import ApplicationFailure


@dataclass
class Session:
    """An expiring command or generation capability bound to a kernel UID."""

    uid: int
    deadline: float
    role: str
    token: str = field(default_factory=lambda: secrets.token_hex(32))
    parent: Session | None = None
    active: bool = True
    seen: set[str] = field(default_factory=set)
    events: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock)
    in_flight: int = 0
    condition: threading.Condition = field(init=False)

    def __post_init__(self) -> None:
        """Bind the dispatch-drain condition variable to this session's lock."""
        self.condition = threading.Condition(self.lock)

    def root(self) -> Session:
        """Return the top-level CLI command session that owns this capability.

        Returns:
            The root session whose lifecycle governs dispatch draining.
        """
        owner = self
        while owner.parent is not None:
            owner = owner.parent
        return owner

    @contextmanager
    def dispatching(self) -> Iterator[None]:
        """Track an active broker dispatch so command teardown waits for it to unwind.

        Yields:
            Nothing while the dispatch is executing on a broker handler thread.
        """
        owner = self.root()
        with owner.condition:
            owner.in_flight += 1
        try:
            yield
        finally:
            with owner.condition:
                owner.in_flight -= 1
                if owner.in_flight == 0:
                    owner.condition.notify_all()

    def wait_for_dispatches(self, timeout: float = 30.0) -> bool:
        """Wait until every in-flight dispatch for this command has recorded its outcome.

        Called by ``Broker.command`` after setting ``active = False`` so callers
        inspecting ``session.events`` after context exit observe final provider
        or infrastructure failure events without racing handler threads.

        Args:
            timeout: Maximum seconds to wait for active dispatches to finish.

        Returns:
            True when all in-flight dispatches drained; False if the wait timed out.
        """
        owner = self.root()
        with owner.condition:
            return owner.condition.wait_for(
                lambda: owner.in_flight == 0, timeout=timeout
            )

    def alive(self) -> bool:
        """Report whether this capability and its parent can still own workers.

        Returns:
            False after command cancellation or either deadline expires.
        """
        return (
            self.active
            and time.monotonic() < self.deadline
            and (self.parent is None or self.parent.alive())
        )

    def authorize(self, uid: int, request_id: str, operation: str) -> None:
        """Authenticate peer identity, expiry, operation scope, and replay state.

        Args:
            uid: Kernel-reported Unix socket peer UID; never a request field.
            request_id: Client's random identifier, usable exactly once.
            operation: Requested operation, constrained by this session's role.

        Raises:
            ApplicationFailure: Authorization fails before a worker is launched.
        """
        with self.lock:
            if uid != self.uid or not self.active or time.monotonic() >= self.deadline:
                raise ApplicationFailure("Expired or wrong-worker capability")
            if self.parent is not None and not self.parent.active:
                raise ApplicationFailure("Parent command has ended")
            allowed = (
                {"retrieve"}
                if self.role == "generate"
                else {"ingest", "generate", "retrieve"}
            )
            if operation not in allowed or not request_id or request_id in self.seen:
                raise ApplicationFailure("Wrong operation or replayed runtime request")
            self.seen.add(request_id)

    def record(self, event: dict[str, Any]) -> None:
        """Append broker-created evidence to this session and its root command.

        Args:
            event: Dispatch or completion record constructed by trusted code.
        """
        if "time" not in event:
            event = {**event, "time": time.time()}
        with self.lock:
            self.events.append(event)
        if self.parent is not None:
            self.parent.record(event)


class IndexLock:
    """Keep refresh exclusive while concurrent generation sessions use one index."""

    def __init__(self) -> None:
        """Initialize a process-local condition and reader count."""
        self.condition = threading.Condition()
        self.readers = 0
        self.writing = False

    @contextmanager
    def access(self, *, write: bool) -> Iterator[None]:
        """Lease a stable index; nested retrievals use their generation's lease.

        Args:
            write: True for ingestion, false for generation or standalone search.

        Yields:
            Nothing while the requested index access is held.
        """
        with self.condition:
            self.condition.wait_for(
                lambda: not self.writing and (not write or not self.readers)
            )
            if write:
                self.writing = True
            else:
                self.readers += 1
        try:
            yield
        finally:
            with self.condition:
                if write:
                    self.writing = False
                else:
                    self.readers -= 1
                self.condition.notify_all()
