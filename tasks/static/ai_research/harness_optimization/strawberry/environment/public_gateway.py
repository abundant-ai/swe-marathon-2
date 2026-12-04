"""Credential-owning, Terra-only public development relay."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

KEY = os.environ["STRAWBERRY_TERRA_KEY"]
# Largest output cap a session run requests, used by the assistant at high effort.
MAX_OUTPUT_TOKENS = 32768
# Longest wait a session run allows for one request, used by the assistant.
REQUEST_TIMEOUT_SEC = 900


class PublicCalls(BaseHTTPRequestHandler):
    """Accept only the fixed public assistant model's Responses calls."""

    def do_POST(self) -> None:
        """Check the requested model, forward one allowed call and return its body."""
        size = int(self.headers.get("Content-Length", "0"))
        if self.path != "/v1/responses" or not 0 < size <= 8_000_000:
            self.send_error(400)
            return
        try:
            payload = json.loads(self.rfile.read(size))
            if payload.get("model") != "gpt-6.1-terra" or any(
                t.get("type") != "function" for t in payload.get("tools", [])
            ):
                self.send_error(403)
                return
            fields = {
                "model",
                "input",
                "instructions",
                "store",
                "reasoning",
                "include",
                "max_output_tokens",
                "tools",
                "parallel_tool_calls",
            }
            payload = {k: v for k, v in payload.items() if k in fields}
            requested = payload.get("max_output_tokens")
            if type(requested) is not int or not 0 < requested <= MAX_OUTPUT_TOKENS:
                requested = MAX_OUTPUT_TOKENS
            payload.update(store=False, max_output_tokens=requested)
            endpoint = (
                os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip(
                    "/"
                )
                + "/responses"
            )
            req = Request(
                endpoint,
                data=json.dumps(payload).encode(),
                headers={
                    "Authorization": "Bearer " + KEY,
                    "Content-Type": "application/json",
                },
            )
            try:
                with urlopen(req, timeout=REQUEST_TIMEOUT_SEC) as r:
                    status, data = r.status, r.read()
            except HTTPError as err:
                status, data = err.code, err.read()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)
        except (ValueError, TimeoutError, OSError):
            self.send_error(502, "Public model service unavailable")

    def log_message(self, format: str, *args: object) -> None:
        """Keep request bodies and credentials out of shared development logs."""


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8088), PublicCalls).serve_forever()
