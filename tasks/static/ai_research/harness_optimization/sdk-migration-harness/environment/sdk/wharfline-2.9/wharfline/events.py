"""Publishing events.

publish() returns once the broker has accepted the event, and raises PublishError if it refuses.
Envelope: {"v": 2, "type": topic, "id": ..., "key": ..., "at": epoch milliseconds, "data": {...}},
with payload keys in camelCase.
"""

from . import _context
from .errors import PublishError
from .http import to_wire


def publish(topic, data, key=None):
    fake = _context.platform
    if fake is None:
        raise PublishError("no broker connection configured")
    from .testing._platform import PublishNack

    envelope = {
        "v": 2,
        "type": topic,
        "id": _context.new_event_id(),
        "key": key,
        "at": int(_context.utcnow().timestamp() * 1000),
        "data": to_wire(data),
    }
    try:
        fake.publish(topic, envelope)
    except PublishNack:
        raise PublishError("broker refused " + topic) from None
