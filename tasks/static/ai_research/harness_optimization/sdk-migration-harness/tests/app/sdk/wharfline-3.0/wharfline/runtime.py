"""The service runtime: HTTP handlers, event consumers and jobs.

    service = runtime.Service("dock-billing")

    @service.handler("charge_order")
    def charge_order(order_id: str) -> dict: ...

    @service.consumer("shipments.updated", ack="after")
    def on_update(event: runtime.Event) -> None: ...

    @service.job("nightly_sweep")
    def nightly_sweep() -> dict: ...

Consumers acknowledge a delivery before running the handler by default (``ack="before"``), so a
consumer that crashes mid-way does not see that event again. ``ack="after"`` acknowledges only once
the handler has returned; the broker then redelivers an event whose handler did not finish.
``dedup_window`` (seconds) drops a redelivered event whose id this consumer already handled within
the window. Handlers and jobs may be coroutine functions.
"""

from __future__ import annotations

import asyncio
import inspect

from . import _context, errors

ERROR_STATUS = (
    (errors.NotFound, 404, "not_found"),
    (errors.GoneError, 410, "gone"),
    (errors.ValidationError, 400, "invalid"),
    (errors.ConflictError, 409, "conflict"),
    (errors.BulkError, 409, "bulk"),
    (errors.PlatformError, 502, "upstream"),
)


class Event:
    __slots__ = ("data", "id", "key", "type")

    def __init__(self, raw: dict):
        self.id = raw.get("id")
        self.type = raw.get("type")
        self.key = raw.get("key")
        self.data = raw.get("data") or {}


class Response:
    __slots__ = ("body", "status")

    def __init__(self, status: int, body):
        self.status = status
        self.body = body


def _run(fn, *args, **kwargs):
    if inspect.iscoroutinefunction(fn):
        return asyncio.run(fn(*args, **kwargs))
    return fn(*args, **kwargs)


def respond(fn, *args, **kwargs) -> Response:
    try:
        return Response(200, _run(fn, *args, **kwargs))
    except errors.PlatformError as exc:
        for cls, status, code in ERROR_STATUS:
            if isinstance(exc, cls):
                body = {"error": code}
                if isinstance(exc, errors.BulkError):
                    body["index"] = exc.index
                return Response(status, body)
        raise
    except Exception as exc:  # noqa: BLE001 - any failure is a 500 to the caller
        return Response(500, {"error": "internal", "type": type(exc).__name__})


class Service:
    def __init__(self, name: str):
        self.name = name
        self.handlers: dict = {}
        self.consumers: dict = {}
        self.jobs: dict = {}
        self._handled: dict = {}

    def handler(self, name: str):
        def register(fn):
            self.handlers[name] = fn
            return fn

        return register

    def consumer(self, topic: str, *, ack: str = "before", dedup_window: int = 0):
        if ack not in ("before", "after"):
            raise ValueError("ack is 'before' or 'after'")

        def register(fn):
            self.consumers[topic] = (fn, ack, int(dedup_window))
            return fn

        return register

    def job(self, name: str):
        def register(fn):
            self.jobs[name] = fn
            return fn

        return register

    def start(self) -> Service:
        if not (self.handlers or self.consumers or self.jobs):
            raise RuntimeError(f"service {self.name} registers nothing")
        return self

    # -- dispatch, used by the platform's runtime and by wharfline.testing ------------------------

    def dispatch(self, name: str, kwargs: dict) -> Response:
        return respond(self.handlers[name], **kwargs)

    def dispatch_job(self, name: str, kwargs: dict) -> Response:
        return respond(self.jobs[name], **kwargs)

    def _duplicate(self, topic: str, event_id, window: int) -> bool:
        if not window or event_id is None:
            return False
        seen = self._handled.get((topic, event_id))
        return seen is not None and (_context.utcnow() - seen).total_seconds() < window

    def dispatch_event(
        self, topic: str, raw: dict, *, crash: str | None = None
    ) -> list[Response]:
        """Deliver one event as the broker would, redelivering up to three times in all."""
        fn, ack, window = self.consumers[topic]
        event = Event(raw)
        outcomes = []
        for _ in range(3):
            if self._duplicate(topic, event.id, window):
                outcomes.append(Response(200, {"skipped": "duplicate"}))
                return outcomes
            if ack == "before":
                if crash == "before_effects":
                    outcomes.append(Response(599, {"error": "crashed"}))
                    return outcomes
                result = respond(fn, event)
                self._handled[(topic, event.id)] = _context.utcnow()
                outcomes.append(result)
                return outcomes
            if crash == "before_effects":
                crash = None
                outcomes.append(Response(599, {"error": "crashed"}))
                continue
            result = respond(fn, event)
            outcomes.append(result)
            if result.status >= 500:
                continue
            if crash == "after_effects":
                crash = None
                outcomes[-1] = Response(599, {"error": "crashed"})
                continue
            self._handled[(topic, event.id)] = _context.utcnow()
            return outcomes
        return outcomes
