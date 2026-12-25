"""The service runtime: HTTP handlers, event consumers and jobs.

    service = runtime.Service("dock-billing")

    @service.handler("charge_order")
    def charge_order(order_id): ...

    @service.consumer("shipments.updated")
    def on_update(event): ...

    @service.job("nightly_sweep")
    def nightly_sweep(): ...

A consumer's delivery is acknowledged once its handler has returned; a delivery whose handler did
not finish is delivered again. A redelivered event whose id the consumer handled in the last ten
minutes is dropped. Handlers and jobs may be coroutine functions.
"""

import asyncio
import inspect

from . import _context, errors

DEDUP_WINDOW = 600


class Event:
    __slots__ = ("data", "id", "key", "type")

    def __init__(self, raw):
        self.id = raw.get("id")
        self.type = raw.get("type")
        self.key = raw.get("key")
        self.data = raw.get("data") or {}


class Response:
    __slots__ = ("body", "status")

    def __init__(self, status, body):
        self.status = status
        self.body = body


def _run(fn, *args, **kwargs):
    if inspect.iscoroutinefunction(fn):
        return asyncio.run(fn(*args, **kwargs))
    return fn(*args, **kwargs)


def respond(fn, *args, **kwargs):
    try:
        return Response(200, _run(fn, *args, **kwargs))
    except errors.NotFound:
        return Response(404, {"error": "not_found"})
    except errors.BulkError as exc:
        return Response(409, {"error": "bulk", "index": exc.index})
    except errors.ClientError as exc:
        if exc.status == 409:
            return Response(409, {"error": "conflict"})
        return Response(400, {"error": "invalid"})
    except errors.PlatformError:
        return Response(502, {"error": "upstream"})
    except Exception as exc:  # noqa: BLE001 - any failure is a 500 to the caller
        return Response(500, {"error": "internal", "type": type(exc).__name__})


class Service:
    def __init__(self, name):
        self.name = name
        self.handlers = {}
        self.consumers = {}
        self.jobs = {}
        self._handled = {}

    def handler(self, name):
        def register(fn):
            self.handlers[name] = fn
            return fn

        return register

    def consumer(self, topic):
        def register(fn):
            self.consumers[topic] = fn
            return fn

        return register

    def job(self, name):
        def register(fn):
            self.jobs[name] = fn
            return fn

        return register

    def start(self):
        if not (self.handlers or self.consumers or self.jobs):
            raise RuntimeError(f"service {self.name} registers nothing")
        return self

    def dispatch(self, name, kwargs):
        return respond(self.handlers[name], **kwargs)

    def dispatch_job(self, name, kwargs):
        return respond(self.jobs[name], **kwargs)

    def _duplicate(self, topic, event_id):
        seen = self._handled.get((topic, event_id))
        return (
            event_id is not None
            and seen is not None
            and (_context.utcnow() - seen).total_seconds() < DEDUP_WINDOW
        )

    def dispatch_event(self, topic, raw, crash=None):
        fn = self.consumers[topic]
        event = Event(raw)
        outcomes = []
        for _ in range(3):
            if self._duplicate(topic, event.id):
                outcomes.append(Response(200, {"skipped": "duplicate"}))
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
