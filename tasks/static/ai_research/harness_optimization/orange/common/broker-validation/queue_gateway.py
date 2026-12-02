"""Credential-free cloud gateway for locally authenticated author model calls."""

from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from orange_broker.model_gateway import ModelGateway, ModelSession


@dataclass
class Job:
    """A trusted gateway request awaiting the local controller's response."""

    payload: dict[str, Any]
    claimed: bool = False
    result: tuple[int, bytes, str] | None = None
    done: threading.Event = field(default_factory=threading.Event)


class QueueGateway(ModelGateway):
    """Keep credentials on the author's computer, outside every cloud sandbox."""

    def __init__(
        self,
        controller_token: str,
        model: str,
        request_timeout: float,
        max_body_bytes: int,
    ) -> None:
        """Expose an authenticated control channel separate from worker access.

        Args:
            controller_token: Random run-specific relay token, not an API key.
            model: Assistant model from the trusted task configuration.
            request_timeout: Configured provider request deadline in seconds.
            max_body_bytes: Configured application request size ceiling.
        """
        super().__init__("local-controller", model, request_timeout, max_body_bytes)
        self.jobs: dict[str, Job] = {}
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            """Only the authenticated host can claim requests or return responses."""

            def allowed(self) -> bool:
                """Check the controller credential without exposing it in logs."""
                return secrets.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + controller_token
                )

            def do_GET(self) -> None:
                """Claim pending model requests for the authorized local relay."""
                if not self.allowed():
                    self.send_error(401)
                    return
                with gateway.lock:
                    jobs = [
                        {"id": identity, "payload": job.payload}
                        for identity, job in gateway.jobs.items()
                        if not job.claimed
                    ]
                    for row in jobs:
                        gateway.jobs[row["id"]].claimed = True
                body = json.dumps(jobs).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                """Accept a provider response only for an outstanding root-owned job."""
                if not self.allowed():
                    self.send_error(401)
                    return
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= gateway.max_body_bytes:
                    self.send_error(413)
                    return
                record = json.loads(self.rfile.read(size))
                with gateway.lock:
                    job = gateway.jobs.get(self.path.removeprefix("/"))
                    if job is not None and job.result is None:
                        job.result = (
                            record["status"],
                            record["body"].encode(),
                            record["content_type"],
                        )
                        job.done.set()
                self.send_response(204)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                """Suppress request data and authentication headers.

                Args:
                    format: Unused HTTP log template.
                    args: Unused request details.
                """

        self.control = ThreadingHTTPServer(("0.0.0.0", 19999), Handler)
        self.control.daemon_threads = True
        self.control_thread = threading.Thread(
            target=self.control.serve_forever, daemon=True
        )
        self.control_thread.start()

    def forward(
        self, state: ModelSession, payload: dict[str, Any]
    ) -> tuple[int, bytes, str]:
        """Await the local controller while retaining the question's deadline.

        Args:
            state: Trusted scoped model session.
            payload: Terra request validated by the production gateway.

        Returns:
            The actual provider response, or a timeout recorded as infrastructure.
        """
        identity = secrets.token_hex(32)
        job = Job(payload)
        with self.lock:
            self.jobs[identity] = job
        try:
            job.done.wait(
                min(self.request_timeout, max(0.01, state.deadline - time.monotonic()))
            )
            result = job.result or (
                504,
                b'{"error":{"message":"Local model relay timed out"}}',
                "application/json",
            )
            with state.lock:
                state.events.append(
                    {
                        "status": result[0],
                        "model": self.model,
                        "provider": "local-codex-relay",
                    }
                )
                if result[0] in {401, 403, 408, 429} or result[0] >= 500:
                    state.api_failure = f"Trusted local relay observed HTTP {result[0]}"
                elif 200 <= result[0] < 300:
                    state.api_failure = None
            return result
        finally:
            with self.lock:
                self.jobs.pop(identity, None)

    def close(self) -> None:
        """Close both endpoints and revoke all pending request capabilities."""
        super().close()
        self.control.shutdown()
        self.control.server_close()
        self.control_thread.join()
