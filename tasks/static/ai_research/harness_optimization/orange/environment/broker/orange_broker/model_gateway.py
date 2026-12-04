"""Trusted, question-scoped Responses gateway; candidates never receive its key."""

from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from orange_runtime.errors import ApplicationFailure as CandidateFailure
from orange_runtime.errors import ProviderFailure


@dataclass
class ModelSession:
    """One command's expiring credential and trusted upstream failure evidence."""

    token: str
    deadline: float
    api_failure: str | None = None
    policy_failure: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self) -> None:
        """Raise the command's unresolved provider or model-policy failure.

        Policy violations take precedence, so requesting a forbidden model cannot
        manufacture an API exclusion. A later successful request clears an earlier
        API failure, but never clears a model-policy violation.
        """
        if self.policy_failure:
            raise CandidateFailure(self.policy_failure)
        if self.api_failure:
            raise ProviderFailure(self.api_failure)


class ModelGateway:
    """Forward Responses requests to one trusted model and record upstream failures."""

    def __init__(
        self,
        api_key: str,
        model: str,
        request_timeout: float,
        max_body_bytes: int,
        upstream_url: str = "https://api.openai.com/v1/responses",
    ) -> None:
        """Start a loopback-only gateway owned by the runtime service.

        Args:
            api_key: Provider key held only in trusted memory.
            model: Only model identifier accepted from the application.
            request_timeout: Maximum time for one upstream request in seconds.
            max_body_bytes: Maximum candidate request size in bytes.
            upstream_url: Trusted endpoint; overrides are for local controlled tests.
        """
        self.api_key = api_key
        if not api_key or not model or request_timeout <= 0 or max_body_bytes <= 0:
            raise ValueError(
                "Gateway requires a credential, model, and positive limits"
            )
        self.model = model
        self.request_timeout = request_timeout
        self.max_body_bytes = max_body_bytes
        self.upstream_url = upstream_url
        self.sessions: dict[str, ModelSession] = {}
        self.lock = threading.Lock()
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            """Serve the Responses route without emitting credentials or prompts."""

            def do_POST(self) -> None:
                """Validate and forward one authenticated model request."""
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                with gateway.lock:
                    session = gateway.sessions.get(token)
                if session is None or time.monotonic() >= session.deadline:
                    self.reply(401, b'{"error":{"message":"Expired gateway token"}}')
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= gateway.max_body_bytes:
                        raise ValueError("Invalid request size")
                    payload = json.loads(self.rfile.read(size))
                    if not isinstance(payload, dict):
                        raise TypeError("Request must be an object")
                    if (
                        self.path != "/v1/responses"
                        or payload.get("model") != gateway.model
                    ):
                        raise ValueError(
                            f"Use only {gateway.model} through /v1/responses"
                        )
                    if payload.get("background"):
                        raise ValueError(
                            "Responses must finish within the application command"
                        )
                    if any(
                        tool.get("type") != "function"
                        for tool in payload.get("tools", [])
                    ):
                        raise ValueError(
                            "Only application function tools are available"
                        )
                    payload["store"] = False
                except (ValueError, TypeError, AttributeError) as exc:
                    with session.lock:
                        session.policy_failure = str(exc)
                    self.reply(
                        400, json.dumps({"error": {"message": str(exc)}}).encode()
                    )
                    return
                status, body, content_type = gateway.forward(session, payload)
                self.reply(status, body, content_type)

            def reply(
                self, status: int, body: bytes, content_type: str = "application/json"
            ) -> None:
                """Send an API response, tolerating a cancelled application client.

                Args:
                    status: HTTP status from policy validation or the provider.
                    body: JSON response bytes, never request headers.
                    content_type: Provider JSON or event-stream media type.
                """
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, format: str, *args: object) -> None:
                """Suppress HTTP logs; the trusted session retains bounded diagnostics.

                Args:
                    format: Unused default HTTP log format.
                    args: Unused log values.
                """

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/v1"

    @contextmanager
    def session(self, timeout: float) -> Iterator[ModelSession]:
        """Issue a command-local token and revoke it when the process finishes.

        Args:
            timeout: Remaining whole-command deadline in seconds.

        Yields:
            Trusted state used to distinguish API failure from candidate failure.
        """
        state = ModelSession(secrets.token_urlsafe(32), time.monotonic() + timeout)
        with self.lock:
            self.sessions[state.token] = state
        try:
            yield state
        finally:
            with self.lock:
                self.sessions.pop(state.token, None)

    def forward(
        self, state: ModelSession, payload: dict[str, Any]
    ) -> tuple[int, bytes, str]:
        """Forward once, recording only provider-confirmed failures for exclusion.

        Args:
            state: Authenticated request session; its deadline also caps this call.
            payload: Validated Responses request with the permitted model.

        Returns:
            Provider status, response bytes, and media type. Transport errors become
            502. Event streams preserve their protocol but are buffered until complete.
        """
        request = urllib.request.Request(
            self.upstream_url,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        status = 502
        content_type = "application/json"
        try:
            remaining = max(0.01, state.deadline - time.monotonic())
            with urllib.request.urlopen(
                request, timeout=min(remaining, self.request_timeout)
            ) as response:
                status, body = response.status, response.read()
                content_type = response.headers.get("Content-Type", content_type)
        except urllib.error.HTTPError as exc:
            status, body = exc.code, exc.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            body = b'{"error":{"message":"Upstream model transport failed"}}'
        failed = status in {401, 403, 408, 429} or status >= 500
        with state.lock:
            state.events.append({"status": status, "model": self.model})
            if failed:
                state.api_failure = (
                    f"Trusted model gateway observed upstream HTTP {status}"
                )
            elif 200 <= status < 300:
                state.api_failure = None
        return status, body, content_type

    def close(self) -> None:
        """Stop accepting new requests and revoke every outstanding command token."""
        with self.lock:
            self.sessions.clear()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
