"""The meter in front of the model server.

Listens on 127.0.0.1:8000 with an OpenAI-compatible POST /v1/chat/completions. Each request
carries a key (Authorization: Bearer KEY). A key with a quota file in the keys directory is metered:
calls, prompt tokens and completion tokens are counted per key, and once any of them has reached
its limit further calls are refused with HTTP 429. A request's max_tokens is capped at the per-call
output limit and at what is left of the key's completion tokens. Calls made with one key are
served one at a time, in the order they arrive, so every call is admitted against the key's true
totals and only the call that crosses a token limit can go past it. Keys without a quota file are
served unmetered, unless the meter runs in strict mode.

Sampling is fixed: greedy decoding (temperature 0, top_k 1), seed 0, one choice, no streaming,
no prompt cache reuse. The request fields passed on are messages, tools, tool_choice, max_tokens,
stop, response_format, json_schema and grammar; everything else is dropped.

Every call is appended to the log as one JSON line: key, request, reply and usage.
"""

from __future__ import annotations

import http.server
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

UPSTREAMS = os.environ.get("WORKER_UPSTREAMS", "http://127.0.0.1:8001").split(",")
UPSTREAM_KEY_FILE = os.environ.get("WORKER_UPSTREAM_KEY_FILE", "")
KEYS_DIR = os.environ.get("WORKER_KEYS_DIR", "/tmp/worker/keys")
LOG = os.environ.get("WORKER_LOG", "/tmp/worker/calls.jsonl")
STRICT = os.environ.get("WORKER_STRICT") == "1"
PORT = int(os.environ.get("WORKER_PORT", "8000"))
ALLOWED = (
    "messages",
    "tools",
    "tool_choice",
    "max_tokens",
    "stop",
    "response_format",
    "json_schema",
    "grammar",
)
FIXED = {
    "temperature": 0.0,
    "top_k": 1,
    "top_p": 1.0,
    "min_p": 0.0,
    "seed": 0,
    "n": 1,
    "stream": False,
    "cache_prompt": False,
}
KEY = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
MAX_BODY = 4 << 20

_lock = threading.Lock()
_usage: dict[str, dict] = {}
_key_locks: dict[str, threading.Lock] = {}


def _key_lock(key: str) -> threading.Lock:
    with _lock:
        return _key_locks.setdefault(key, threading.Lock())


def _upstream_key() -> str:
    if not UPSTREAM_KEY_FILE:
        return ""
    with open(UPSTREAM_KEY_FILE, encoding="utf-8") as handle:
        return handle.read().strip()


def _quota(key: str) -> dict | None:
    path = os.path.join(KEYS_DIR, key + ".json")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _log(row: dict) -> None:
    with _lock, open(LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "worker-meter"

    def log_message(self, *args) -> None:
        return

    def _reply(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(200, {"ok": True})
        elif self.path == "/v1/models":
            self._reply(
                200, {"object": "list", "data": [{"id": "worker", "object": "model"}]}
            )
        else:
            self._reply(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._reply(404, {"error": {"message": "not found"}})
            return
        auth = self.headers.get("Authorization", "")
        key = auth[7:].strip() if auth.startswith("Bearer ") else ""
        quota = _quota(key) if KEY.match(key) else None
        if STRICT and quota is None:
            self._reply(401, {"error": {"message": "unknown key"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            self._reply(413, {"error": {"message": "request too large"}})
            return
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            self._reply(400, {"error": {"message": "bad request"}})
            return
        request = {k: body[k] for k in ALLOWED if k in body}
        request.update(FIXED)
        request["model"] = "worker"
        with _key_lock(key):
            self._serve(key, quota, request)

    def _serve(self, key: str, quota: dict | None, request: dict) -> None:
        with _lock:
            used = _usage.setdefault(
                key, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
            )
            if quota is not None:
                if (
                    used["calls"] >= quota["calls"]
                    or used["prompt_tokens"] >= quota["prompt_tokens"]
                    or used["completion_tokens"] >= quota["completion_tokens"]
                ):
                    refused = dict(used)
                else:
                    refused = None
                    left = quota["completion_tokens"] - used["completion_tokens"]
                    asked = request.get("max_tokens")
                    cap = min(quota["max_tokens"], left)
                    request["max_tokens"] = (
                        cap
                        if not isinstance(asked, int) or asked <= 0
                        else min(asked, cap)
                    )
                    used["calls"] += 1
            else:
                refused = None
                used["calls"] += 1
        if refused is not None:
            self._reply(
                429,
                {"error": {"message": "quota for this PR is spent", "usage": refused}},
            )
            return
        slot = int(quota.get("slot", 0)) if quota else 0
        upstream = UPSTREAMS[slot % len(UPSTREAMS)]
        call = urllib.request.Request(
            upstream + "/v1/chat/completions",
            data=json.dumps(request).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + _upstream_key(),
            },
        )
        started = time.time()
        try:
            with urllib.request.urlopen(call, timeout=1800) as reply:
                status, payload = reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                payload = json.loads(exc.read())
            except ValueError:
                payload = {"error": {"message": "model server error"}}
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            status, payload = 503, {"error": {"message": "model server unavailable"}}
        if not isinstance(payload, dict):
            payload = {"error": {"message": "model server error"}}
        usage = payload.get("usage") or {}
        with _lock:
            used["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
            used["completion_tokens"] += int(usage.get("completion_tokens") or 0)
            snapshot = dict(used)
        _log(
            {
                "key": key,
                "at": started,
                "seconds": round(time.time() - started, 3),
                "status": status,
                "request": request,
                "reply": payload,
                "usage": snapshot,
            }
        )
        self._reply(status, payload)


def main() -> None:
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
