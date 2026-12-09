"""Publishing events.

publish() hands the event to the broker and returns. With ``wait=True`` it returns only once the
broker has accepted the event, and raises PublishError if the broker refuses it.

3.0 publishes to the platform namespace, ``wharf.<topic>``. Envelope 3:

    {"specversion": "3.0", "type": topic, "id": ..., "key": ..., "time": "...Z", "data": {...}}

``envelope=2`` sends the 2.x envelope instead ({"v": 2, "type", "id", "key", "at" (epoch ms),
"data"}, payload keys in camelCase, null fields left out). ``legacy_topic=True`` also publishes the same envelope to the
bare topic name.
"""

from __future__ import annotations

from . import _context
from .errors import PublishError
from .transport import _camel_key, _jsonable, _keys, _snake_key, _without_none

NAMESPACE = "wharf"


def _envelope(topic: str, data: dict, key, envelope: int, payload_case: str) -> dict:
    data = _jsonable(data)
    if envelope == 2:
        at = int(_context.utcnow().timestamp() * 1000)
        return {
            "v": 2,
            "type": topic,
            "id": _context.new_event_id(),
            "key": key,
            "at": at,
            "data": _keys(_without_none(data), _camel_key),
        }
    if envelope != 3:
        raise ValueError("envelope is 2 or 3")
    case = _camel_key if payload_case == "camel" else _snake_key
    return {
        "specversion": "3.0",
        "type": topic,
        "id": _context.new_event_id(),
        "key": key,
        "time": _context.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": _keys(data, case),
    }


def _send(topic: str, env: dict, wait: bool) -> None:
    fake = _context.platform
    if fake is None:
        raise PublishError("no broker connection configured")
    from .testing._platform import PublishNack

    try:
        fake.publish(topic, env)
    except PublishNack:
        if wait:
            raise PublishError(f"broker refused {topic}") from None
        _context.log.warning(
            "broker refused an event on %s after publish returned", topic
        )


def publish(
    topic: str,
    data: dict,
    *,
    key: str | None = None,
    envelope: int = 3,
    payload_case: str = "snake",
    wait: bool = False,
    legacy_topic: bool = False,
) -> None:
    env = _envelope(topic, data, key, envelope, payload_case)
    _send(f"{NAMESPACE}.{topic}", env, wait)
    if legacy_topic:
        _send(topic, env, wait)
