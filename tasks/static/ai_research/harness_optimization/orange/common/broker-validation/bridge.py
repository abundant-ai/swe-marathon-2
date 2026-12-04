"""Author smoke-test bridges; never included in candidate or verifier bundles."""

from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx


def bridge(port: int, endpoint: str, token: str) -> ThreadingHTTPServer:
    """Forward a loopback service to its authenticated Modal test sandbox.

    Args:
        port: Local Chroma or embedding port allowed to indexing workers.
        endpoint: Controller-selected HTTPS endpoint, never candidate supplied.
        token: Temporary service-only credential kept by the trusted bridge.

    Returns:
        Running HTTP server. The caller owns shutdown and server_close.
    """
    client = httpx.Client(
        base_url=endpoint,
        timeout=240,
        trust_env=False,
        headers={"Authorization": "Bearer " + token},
    )

    class Handler(BaseHTTPRequestHandler):
        """Preserve HTTP methods while replacing all caller authentication."""

        def handle_request(self) -> None:
            """Forward one bounded request to the fixed service origin."""
            size = int(self.headers.get("Content-Length", "0"))
            if (
                size < 0
                or size > 30000000
                or not self.path.startswith("/")
                or self.path.startswith("//")
            ):
                self.send_error(400)
                return
            try:
                response = client.request(
                    self.command,
                    self.path,
                    content=self.rfile.read(size),
                    headers={"Content-Type": "application/json"},
                )
                body = response.content
                self.send_response(response.status_code)
                self.send_header(
                    "Content-Type",
                    response.headers.get("Content-Type", "application/json"),
                )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (httpx.HTTPError, BrokenPipeError, ConnectionResetError) as exc:
                print(
                    f"service_bridge port={port} method={self.command} error={type(exc).__name__}",
                    file=sys.stderr,
                    flush=True,
                )
                self.close_connection = True

        do_GET = handle_request
        do_POST = handle_request
        do_PUT = handle_request
        do_DELETE = handle_request
        do_PATCH = handle_request

        def log_message(self, format: str, *args: object) -> None:
            """Suppress service credentials and request payloads in HTTP logs.

            Args:
                format: Unused default log template.
                args: Unused request details.
            """

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
