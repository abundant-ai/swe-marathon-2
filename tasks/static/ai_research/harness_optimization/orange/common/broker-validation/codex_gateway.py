"""Direct Codex Responses transport for the explicitly authorized author runs."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from openai import APIError
from orange_broker.model_gateway import ModelGateway, ModelSession
from pydantic_ai.providers.openai_codex import (
    OpenAICodexProvider,
)


class CodexGateway(ModelGateway):
    """Keep the same Terra policy while using temporary Codex access credentials.

    The refresh credential is never uploaded. Codex requires streaming and does
    not support server-side output-token caps; this adapter buffers events for
    ordinary Responses clients and records that compatibility difference.
    """

    def __init__(self, model: str, request_timeout: float, max_body_bytes: int) -> None:
        """Create a private event loop and preserve the production policy layer.

        Reads the approved local Codex login through PydanticAI. This class is
        instantiated only by the local author controller, never in a sandbox.

        Args:
            model: Assistant model from the trusted task configuration.
            request_timeout: Configured provider request deadline in seconds.
            max_body_bytes: Configured application request size ceiling.
        """
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.loop_thread.start()
        self.provider = OpenAICodexProvider()
        super().__init__("author-transport", model, request_timeout, max_body_bytes)

    async def invoke(self, payload: dict[str, Any]) -> tuple[int, bytes, str]:
        """Send one direct Responses request, without a coding-agent harness.

        Args:
            payload: Request already checked by the production model gateway.

        Returns:
            Buffered SSE or final Responses JSON, matching the caller's mode.
        """
        parameters = dict(payload)
        streaming = bool(parameters.get("stream"))
        parameters.update({"stream": True, "store": False})
        for unsupported in ("max_output_tokens", "temperature", "top_p", "metadata"):
            parameters.pop(unsupported, None)
        parameters.setdefault("instructions", "You are a precise research assistant.")
        if isinstance(parameters.get("input"), str):
            parameters["input"] = [{"role": "user", "content": parameters["input"]}]
        parameters["input"] = [
            {**item, "role": "developer"} if item.get("role") == "system" else item
            for item in parameters.get("input", [])
        ]
        frames: list[bytes] = []
        result = None
        try:
            events = await self.provider.client.responses.create(**parameters)
            async for event in events:
                frames.append(
                    (
                        "event: "
                        + event.type
                        + "\ndata: "
                        + event.model_dump_json()
                        + "\n\n"
                    ).encode()
                )
                if event.type in {"response.completed", "response.incomplete"}:
                    result = event.response
            if result is None:
                return (
                    502,
                    b'{"error":{"message":"Codex returned no completed response"}}',
                    "application/json",
                )
            if streaming:
                return 200, b"".join(frames), "text/event-stream"
            return 200, result.model_dump_json().encode(), "application/json"
        except APIError as exc:
            detail = (
                exc.body.get("detail", str(exc))
                if isinstance(exc.body, dict)
                else str(exc)
            )
            body = {"error": {"message": str(detail)}}
            return (
                getattr(exc, "status_code", 502),
                json.dumps(body).encode(),
                "application/json",
            )

    def forward(
        self, state: ModelSession, payload: dict[str, Any]
    ) -> tuple[int, bytes, str]:
        """Run the direct call within the original question's remaining deadline.

        Args:
            state: Trusted expiring model session.
            payload: Validated Terra request.

        Returns:
            Provider response and the same trusted API-failure classification.
        """
        future = asyncio.run_coroutine_threadsafe(self.invoke(payload), self.loop)
        try:
            result = future.result(
                timeout=min(
                    self.request_timeout, max(0.01, state.deadline - time.monotonic())
                )
            )
        except TimeoutError:
            future.cancel()
            result = (
                504,
                b'{"error":{"message":"Codex request timed out"}}',
                "application/json",
            )
        status = result[0]
        with state.lock:
            state.events.append(
                {"status": status, "model": self.model, "provider": "openai-codex"}
            )
            if status in {401, 403, 408, 429} or status >= 500:
                state.api_failure = (
                    f"Trusted model gateway observed upstream HTTP {status}"
                )
            elif 200 <= status < 300:
                state.api_failure = None
        return result

    def close(self) -> None:
        """Revoke question credentials and close the event-loop-local client."""
        super().close()
        asyncio.run_coroutine_threadsafe(
            self.provider.client.close(), self.loop
        ).result()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.loop_thread.join()
