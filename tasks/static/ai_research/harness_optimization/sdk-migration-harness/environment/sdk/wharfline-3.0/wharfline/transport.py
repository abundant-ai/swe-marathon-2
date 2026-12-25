"""The platform client.

    client = transport.Client("dock-billing")
    shipment = client.get("/shipments/sh_0001")

Requests are JSON. Bodies go out with snake_case keys unless the client was built with
``wire_case="camel"``; ``None`` values are sent as JSON null unless ``omit_none=True``. Replies come
back as dicts with snake_case keys.

Retries follow the client's :class:`Retry` policy, or the one passed to a single call. A request is
retried on a 5xx reply or a timeout. Reads are retried by the policy; a write is retried only when
it carries an ``idempotency_key``, and it sends the same key on every attempt, so the platform
applies it once.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import _context, audit
from .errors import ServerError, TransportTimeout, from_status

_WRITES = ("POST", "PATCH", "PUT", "DELETE")


class Retry:
    """How many attempts a request gets, and for which methods."""

    def __init__(
        self, attempts: int = 4, methods: tuple[str, ...] = ("GET",) + _WRITES
    ):
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        self.attempts = attempts
        self.methods = tuple(m.upper() for m in methods)

    @classmethod
    def never(cls) -> Retry:
        return cls(attempts=1)

    def attempts_for(self, method: str) -> int:
        return self.attempts if method.upper() in self.methods else 1

    def __repr__(self) -> str:
        return f"Retry(attempts={self.attempts}, methods={self.methods!r})"


def _snake_key(key: str) -> str:
    out = []
    for ch in key:
        if ch.isupper():
            out.append("_" + ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def _camel_key(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def _keys(value, fn):
    if isinstance(value, dict):
        return {fn(k): _keys(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [_keys(v, fn) for v in value]
    return value


def _without_none(value):
    if isinstance(value, dict):
        return {k: _without_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_none(v) for v in value]
    return value


def _jsonable(value):
    if hasattr(value, "__wire__"):
        return value.__wire__()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


class Client:
    def __init__(
        self,
        service: str,
        *,
        timeout: float = 10.0,
        retry: Retry | None = None,
        wire_case: str = "snake",
        omit_none: bool = False,
        base_url: str | None = None,
    ):
        if wire_case not in ("snake", "camel"):
            raise ValueError("wire_case is 'snake' or 'camel'")
        self.service = service
        self.timeout = timeout
        self.retry = retry or Retry()
        self.wire_case = wire_case
        self.omit_none = omit_none
        self.base_url = base_url or os.environ.get(
            "WHARFLINE_PLATFORM_URL", "http://platform.internal"
        )

    def get(
        self, path: str, *, params: dict | None = None, retry: Retry | None = None
    ) -> dict:
        return self._send("GET", path, None, params, None, retry)

    def post(
        self,
        path: str,
        body: dict | None = None,
        *,
        idempotency_key: str | None = None,
        retry: Retry | None = None,
        reason: str | None = None,
    ) -> dict:
        return self._send(
            "POST", path, self._with_reason(body, reason), None, idempotency_key, retry
        )

    def patch(
        self,
        path: str,
        body: dict | None = None,
        *,
        idempotency_key: str | None = None,
        retry: Retry | None = None,
        reason: str | None = None,
    ) -> dict:
        return self._send(
            "PATCH", path, self._with_reason(body, reason), None, idempotency_key, retry
        )

    @staticmethod
    def _with_reason(body: dict | None, reason: str | None) -> dict | None:
        if reason is None:
            return body
        audit.check(reason)
        return {**(body or {}), "reason": reason}

    def _wire(self, body):
        if body is None:
            return None
        body = _jsonable(body)
        if self.omit_none:
            body = _without_none(body)
        return _keys(body, _camel_key if self.wire_case == "camel" else _snake_key)

    def _send(self, method, path, body, params, key, retry):
        policy = retry or self.retry
        attempts = (
            policy.attempts_for(method) if method == "GET" or key is not None else 1
        )
        wire = self._wire(body)
        for attempt in range(1, attempts + 1):
            try:
                status, reply = self._exchange(method, path, wire, params, key)
            except TransportTimeout:
                if attempt < attempts:
                    continue
                raise
            if status >= 500 and attempt < attempts:
                continue
            if status >= 400:
                raise from_status(status, reply)
            return _keys(reply, _snake_key)
        raise ServerError("no attempts left")

    def _exchange(self, method, path, wire, params, key):
        fake = _context.platform
        if fake is not None:
            from .testing._platform import PlatformTimeout

            try:
                return fake.request(method, path, wire, params, key)
            except PlatformTimeout as exc:
                raise TransportTimeout(str(exc)) from None
        url = self.base_url.rstrip("/") + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None if wire is None else json.dumps(wire).encode()
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        request.add_header("X-Wharfline-Service", self.service)
        if key is not None:
            request.add_header("Idempotency-Key", key)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                return reply.status, json.loads(reply.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")
        except TimeoutError as exc:
            raise TransportTimeout(str(exc)) from None
