"""Fakes for service tests: an in-memory platform, a virtual clock, deterministic ids and faults.

    from wharfline import testing

    platform = testing.Platform(now="2026-03-07T12:00:00Z", data={"depots": [...]})
    with testing.installed(platform):
        response = testing.call(SERVICE, "charge_order", order_id="o-1")
    assert response.status == 200
    platform.calls      # every request, in order
    platform.events     # every published event, with its envelope

Faults are dicts: {"match": "POST /billing/charges", "kind": "timeout_after_commit", "nth": 1}.
Kinds: unavailable (503, not applied), timeout (not applied), timeout_after_commit (applied, then
the reply is lost), conflict (409), and nack for "PUBLISH <topic>".
"""

from __future__ import annotations

import contextlib
import datetime as _dt
from decimal import Decimal

from .. import _context
from ._platform import Platform, PlatformTimeout, PublishNack

__all__ = [
    "Platform",
    "PlatformTimeout",
    "PublishNack",
    "call",
    "deliver",
    "installed",
    "jsonable",
    "run_job",
]


@contextlib.contextmanager
def installed(platform: Platform):
    previous = _context.platform
    _context.platform = platform
    try:
        yield platform
    finally:
        _context.platform = previous


def jsonable(value):
    """The JSON form of a handler's result, as the runtime writes it to the caller."""
    if hasattr(value, "__wire__"):
        return jsonable(value.__wire__())
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, _dt.datetime):
        return value.isoformat()
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float):
        return float(repr(value))
    return value


def call(service, name: str, **kwargs):
    response = service.dispatch(name, kwargs)
    response.body = jsonable(response.body)
    return response


def run_job(service, name: str, **kwargs):
    response = service.dispatch_job(name, kwargs)
    response.body = jsonable(response.body)
    return response


def deliver(service, topic: str, event: dict, *, crash: str | None = None):
    outcomes = service.dispatch_event(topic, event, crash=crash)
    for response in outcomes:
        response.body = jsonable(response.body)
    return outcomes
