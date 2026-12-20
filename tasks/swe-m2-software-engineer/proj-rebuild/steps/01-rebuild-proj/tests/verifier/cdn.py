"""A local stand-in for PROJ's grid CDN (cdn.proj.org): serves the files of one folder over HTTP
with HEAD, GET and byte ranges, and fixed Last-Modified and ETag headers so that recording and
replay see the same responses. Used for the network-grid tests (step 5)."""
from __future__ import annotations

import hashlib
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST, PORT = "127.0.0.1", 47613
ENDPOINT = f"http://{HOST}:{PORT}"
LAST_MODIFIED = "Wed, 01 Jan 2025 00:00:00 GMT"
RANGE = re.compile(r"bytes=(\d*)-(\d*)$")


def _handler(root: str):
    etags: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _file(self):
            name = self.path.split("?", 1)[0].lstrip("/")
            path = os.path.realpath(os.path.join(root, name))
            if not name or not path.startswith(os.path.realpath(root) + os.sep) or not os.path.isfile(path):
                return None
            return path

        def _etag(self, path):
            if path not in etags:
                with open(path, "rb") as f:
                    etags[path] = '"' + hashlib.sha256(f.read()).hexdigest()[:16] + '"'
            return etags[path]

        def _respond(self, body: bool):
            path = self._file()
            if path is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            size = os.path.getsize(path)
            start, end, status = 0, size - 1, 200
            m = RANGE.match(self.headers.get("Range", ""))
            if m and size:
                a, b = m.groups()
                if a:
                    start, end = int(a), min(int(b), size - 1) if b else size - 1
                elif b:
                    start, end = max(size - int(b), 0), size - 1
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Last-Modified", LAST_MODIFIED)
            self.send_header("ETag", self._etag(path))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(end - start + 1 if size else 0))
            self.end_headers()
            if body and size:
                with open(path, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(end - start + 1))

        def do_HEAD(self):
            self._respond(False)

        def do_GET(self):
            self._respond(True)

    return Handler


class Server:
    """Serves `root` at ENDPOINT while open."""

    def __init__(self, root: str):
        self.httpd = ThreadingHTTPServer((HOST, PORT), _handler(root))
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
