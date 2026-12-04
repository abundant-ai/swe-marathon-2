"""Play recorded exchanges against your service and say which ones it reproduces.

Usage: python3 replay.py [NAME ...]        (default: every *.json next to this file)

For each exchange this copies /app/server to a new folder, makes the copy read-only, and starts it the way it will
be run in production: `sh start.sh` with that copy as the working directory, only PATH, HOME, LANG, PORT and
MH_DATA_DIR in the environment, and an empty MH_DATA_DIR outside the copy. It then creates an organisation, moves the
clock to the exchange's start, registers a local receiver as a webhook endpoint when the exchange records deliveries,
plays the steps and stops the service. An exchange matches when every answer has the recorded status and body and the
deliveries arrive with the recorded bodies, in order. A recorded "<id>" stands for any non-empty string (identifiers
are any unique strings), and a path written {invoice_id:INV-000001} stands for the id of that invoice.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = Path("/app/server")


def same(a, b) -> bool:
    """Equal JSON values; "<id>" in the recorded value `a` stands for any non-empty string."""
    if a == "<id>":
        return isinstance(b, str) and b != ""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Receiver:
    def __init__(self):
        self.bodies: list = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    owner.bodies.append(json.loads(raw))
                except ValueError:
                    owner.bodies.append(None)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", free_port()), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/hooks"


def read_only_copy() -> Path:
    """A copy of /app/server that nobody can write to, as the service is run in production."""
    root = Path(tempfile.mkdtemp(prefix="replay-server-")) / "server"
    shutil.copytree(SERVER, root, symlinks=True)
    for folder, folders, files in os.walk(root):
        for name in folders + files:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                os.chmod(
                    path,
                    os.stat(path).st_mode
                    & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH),
                )
    os.chmod(
        root, os.stat(root).st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    )
    return root


def remove(root: Path) -> None:
    for folder, folders, _ in os.walk(root):
        for name in folders:
            os.chmod(os.path.join(folder, name), 0o700)
    os.chmod(root, 0o700)
    shutil.rmtree(root.parent, ignore_errors=True)


class Service:
    def __init__(self):
        self.port = free_port()
        self.data = tempfile.mkdtemp(prefix="replay-data-")
        self.root = read_only_copy()
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": self.data,
            "LANG": "C.UTF-8",
            "PORT": str(self.port),
            "MH_DATA_DIR": self.data,
        }
        self.proc = subprocess.Popen(
            ["/bin/sh", "start.sh"],
            cwd=self.root,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        give_up_at = time.monotonic() + 120
        while time.monotonic() < give_up_at:
            try:
                if self.call("GET", "/_ops/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        self.stop()
        raise RuntimeError(
            "the service did not answer GET /_ops/health within 120 seconds"
        )

    def call(self, method, path, body=None, raw=None, key=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        data = (
            raw.encode()
            if raw is not None
            else (json.dumps(body).encode() if body is not None else None)
        )
        try:
            conn.request(method, path, body=data, headers=headers)
            answer = conn.getresponse()
            payload = answer.read()
        finally:
            conn.close()
        try:
            return answer.status, json.loads(payload)
        except ValueError:
            return answer.status, None

    def stop(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        self.proc.wait()
        remove(self.root)


def play(path: Path) -> str | None:
    """None when the exchange matches, else where it first differs."""
    doc = json.loads(path.read_text())
    svc = Service()
    try:
        status, body = svc.call("POST", "/_ops/organizations", {"name": "examples"})
        key = body["organization"]["api_key"]
        svc.call("PUT", "/_ops/clock", {"now": doc["start"]})
        receiver = None
        if doc["webhooks"]:
            receiver = Receiver()
            svc.call(
                "POST",
                "/api/v2/webhook_endpoints",
                {"webhook_endpoint": {"url": receiver.url}},
                key=key,
            )
        for n, step in enumerate(doc["steps"]):
            if "clock" in step:
                status, body = svc.call("PUT", "/_ops/clock", {"now": step["clock"]})
            else:
                req = step["request"]
                target = req["path"]
                if "{invoice_id:" in target:
                    number = target.split("{invoice_id:")[1].split("}")[0]
                    listed = (
                        svc.call("GET", "/api/v2/invoices?per_page=100", key=key)[1]
                        or {}
                    )
                    found = next(
                        (
                            i.get("id")
                            for i in listed.get("invoices", [])
                            if i.get("number") == number
                        ),
                        "",
                    )
                    target = target.replace("{invoice_id:" + number + "}", str(found))
                status, body = svc.call(
                    req["method"],
                    target,
                    req.get("body"),
                    req.get("raw_body"),
                    None if req.get("auth") is False else key,
                )
            want = step["response"]
            if status != want["status"] or not same(want["body"], body):
                return f"step {n}"
        if receiver is not None:
            time.sleep(5.5)
            if not same([d["body"] for d in doc["deliveries"]], receiver.bodies):
                return "webhook deliveries"
        return None
    finally:
        svc.stop()


def main() -> int:
    names = sys.argv[1:]
    paths = (
        [HERE / f"{n.removesuffix('.json')}.json" for n in names]
        if names
        else sorted(HERE.glob("*.json"))
    )
    failed = 0
    for path in paths:
        try:
            where = play(path)
        except Exception as exc:  # noqa: BLE001 - report and go on with the next exchange
            where = f"error: {exc}"
        print(
            f"{'MATCH' if where is None else 'DIFFERS'}  {path.stem}"
            + ("" if where is None else f"  ({where})"),
            flush=True,
        )
        failed += where is not None
    print(f"{len(paths) - failed} of {len(paths)} match")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
