"""Test the trusted model boundary using a local fake provider and synthetic keys."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from verifier.application.client import ApplicationClient
from verifier.application.model_gateway import ModelGateway
from verifier.application.process import CommandResult
from verifier.contracts import CandidateFailure, ProviderFailure


@pytest.fixture
def gateway() -> Iterator[tuple[ModelGateway, list[dict[str, Any]], dict[str, int]]]:
    """Provide a fake Responses provider and the production gateway without real keys.

    Yields:
        Gateway, observed upstream requests, and mutable provider status.
    """
    observed: list[dict[str, Any]] = []
    status = {"code": 200}

    class Provider(BaseHTTPRequestHandler):
        """Capture the trusted upstream credential and return a controlled response."""

        def do_POST(self) -> None:
            """Record a synthetic request and emit JSON or a buffered event stream."""
            assert self.headers["Authorization"] == "Bearer provider-secret-fixture"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            observed.append(payload)
            self.send_response(status["code"])
            self.send_header(
                "Content-Type",
                "text/event-stream" if payload.get("stream") else "application/json",
            )
            self.end_headers()
            self.wfile.write(
                b'data: {"type":"response.completed"}\n\n'
                if payload.get("stream")
                else b'{"id":"response-fixture"}'
            )

        def log_message(self, format: str, *args: object) -> None:
            """Silence synthetic request logs.

            Args:
                format: Unused log format.
                args: Unused request fields.
            """

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    instance = ModelGateway(
        "provider-secret-fixture",
        "gpt-6.1-terra",
        5,
        30000,
        f"http://127.0.0.1:{server.server_port}/v1/responses",
    )
    try:
        yield instance, observed, status
    finally:
        instance.close()
        server.shutdown()
        server.server_close()
        thread.join()


def request(gateway: ModelGateway, token: str, **values: Any) -> tuple[int, bytes, str]:
    """Issue one application-style request without access to the provider credential.

    Args:
        gateway: Actual trusted local proxy.
        token: Application credential, valid or deliberately revoked.
        values: Payload changes used to test the model policy.

    Returns:
        HTTP status, body, and media type, including expected error responses.
    """
    outgoing = urllib.request.Request(
        gateway.base_url + "/responses",
        json.dumps({"model": "gpt-6.1-terra", "input": "Hello", **values}).encode(),
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        response = urllib.request.urlopen(outgoing, timeout=5)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, response.read(), response.headers["Content-Type"]


@pytest.mark.parametrize("stream", [False, True])
def test_gateway_permits_only_scoped_terra_calls(gateway: Any, stream: bool) -> None:
    """Accept Terra and revoke the application token when its command ends.

    Args:
        gateway: Local proxy and fake provider fixture.
        stream: Whether the application asks for the Responses event protocol.
    """
    service, observed, _ = gateway
    with service.session(5) as session:
        status, body, media_type = request(service, session.token, stream=stream)
        assert status == 200 and body
        assert ("event-stream" in media_type) == stream
        assert observed[0]["store"] is False
        session.check()
    assert request(service, session.token)[0] == 401
    assert len(observed) == 1


@pytest.mark.parametrize("model", ["gpt-6.1-sol", "other", None])
def test_gateway_rejects_model_override_before_forwarding(
    gateway: Any, model: str | None
) -> None:
    """Reject forbidden models as submission failures, never as API exclusions.

    Args:
        gateway: Local proxy fixture with an upstream request recorder.
        model: Forbidden or missing model identifier.
    """
    service, observed, _ = gateway
    with service.session(5) as session:
        assert request(service, session.token, model=model)[0] == 400
        assert not observed
        with pytest.raises(CandidateFailure, match="Use only"):
            session.check()


@pytest.mark.parametrize("status", [401, 403, 408, 429, 500, 503])
def test_confirmed_provider_failure_and_recovery(gateway: Any, status: int) -> None:
    """Recognize authentic upstream errors and clear them after a successful call.

    Args:
        gateway: Proxy and controlled upstream response status.
        status: Authentication, rate-limit, timeout, or provider-outage status.
    """
    service, _, provider = gateway
    with service.session(5) as session:
        provider["code"] = status
        assert request(service, session.token)[0] == status
        with pytest.raises(ProviderFailure):
            session.check()
        provider["code"] = 200
        assert request(service, session.token)[0] == 200
        session.check()


def test_provider_bad_request_is_not_excluded(gateway: Any) -> None:
    """Keep a malformed application request outside the API-outage classification.

    Args:
        gateway: Proxy and fake provider returning a candidate-caused HTTP 400.
    """
    service, _, provider = gateway
    provider["code"] = 400
    with service.session(5) as session:
        assert request(service, session.token)[0] == 400
        session.check()


def test_application_receives_only_scoped_credential(
    gateway: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect the actual subprocess environment and its trusted error propagation.

    Args:
        gateway: Real proxy using a synthetic provider credential.
        tmp_path: Fresh application directory.
        monkeypatch: Capture process inputs without running a shell.
    """
    service, _, provider = gateway
    observed: dict[str, str] = {}

    def process(*args: Any, **kwargs: Any) -> CommandResult:
        """Capture credentials and simulate a swallowed API failure.

        Args:
            args: Application command.
            kwargs: Explicit subprocess environment and execution options.

        Returns:
            Success despite a failed model request, as a buggy candidate might.
        """
        observed.update(kwargs["environment"])
        provider["code"] = 503
        request(service, observed["OPENAI_API_KEY"])
        return CommandResult(0, "[]", "")

    monkeypatch.setattr("verifier.application.client.run_process", process)
    app = ApplicationClient(tmp_path, model_gateway=service)
    with pytest.raises(ProviderFailure):
        app.cli("answer")
    assert "provider-secret-fixture" not in observed.values()
    assert "ORANGE_JUDGE_API_KEY" not in observed
    assert observed["OPENAI_BASE_URL"] == service.base_url
    assert request(service, observed["OPENAI_API_KEY"])[0] == 401
