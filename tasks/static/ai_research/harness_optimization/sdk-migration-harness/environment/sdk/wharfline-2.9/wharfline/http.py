"""The platform client.

    client = http.Client("dock-billing")
    shipment = client.get("/shipments/sh_0001")

Bodies are sent as JSON with camelCase keys; keys whose value is None are left out. Replies are
returned as the platform sends them (camelCase). GET requests are retried twice on a 5xx reply or a
timeout; writes are sent once.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import _context
from .errors import ServerError, TransportTimeout, from_status

GET_ATTEMPTS = 3


def camelize(key):
    head, *rest = key.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def to_wire(value):
    if isinstance(value, dict):
        return {camelize(k): to_wire(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [to_wire(v) for v in value]
    return value


class Client:
    def __init__(self, service, timeout=10.0, base_url=None):
        self.service = service
        self.timeout = timeout
        self.base_url = base_url or os.environ.get(
            "WHARFLINE_PLATFORM_URL", "http://platform.internal"
        )

    def get(self, path, params=None):
        return self._send("GET", path, None, params)

    def post(self, path, body=None):
        return self._send("POST", path, body, None)

    def patch(self, path, body=None):
        return self._send("PATCH", path, body, None)

    def _send(self, method, path, body, params):
        attempts = GET_ATTEMPTS if method == "GET" else 1
        wire = None if body is None else to_wire(body)
        for attempt in range(1, attempts + 1):
            try:
                status, reply = self._exchange(method, path, wire, params)
            except TransportTimeout:
                if attempt < attempts:
                    continue
                raise
            if status >= 500 and attempt < attempts:
                continue
            if status >= 400:
                raise from_status(status, reply)
            return reply
        raise ServerError("no attempts left")

    def _exchange(self, method, path, wire, params):
        fake = _context.platform
        if fake is not None:
            from .testing._platform import PlatformTimeout

            try:
                return fake.request(method, path, wire, params, None)
            except PlatformTimeout as exc:
                raise TransportTimeout(str(exc)) from None
        url = self.base_url.rstrip("/") + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None if wire is None else json.dumps(wire).encode()
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        request.add_header("X-Wharfline-Service", self.service)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                return reply.status, json.loads(reply.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")
        except TimeoutError as exc:
            raise TransportTimeout(str(exc)) from None
