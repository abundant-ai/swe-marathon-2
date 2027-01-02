"""Echo backends: every backend of a world, served from one process on 127.0.0.1.

Each answer echoes what the backend received (method, path, host, headers) and carries a signature
made with a key that only the lab holds, so an answer can be told from a response produced by a proxy
alone. A request may steer the backend with headers:

    x-lab-rid: <id>          counts arrivals per request id and backend
    x-lab-status: <code>     answers with this status
    x-lab-fail: <code>x<k>   answers <code> to the first k arrivals of this request id, then 200
    x-lab-delay-ms: <ms>     waits before answering
    x-lab-grpc-status: <n>   (gRPC) ends the call with this status code

Run as `python3 -m portlab.echo`, with a JSON spec on standard input:
{"key": "<hex>", "control": "<unix socket path>", "backends": [...]}.
"""

import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import socket
import ssl
import sys
import tempfile
import threading

MAX_HEADER_BYTES = 65536
MAX_BODY_BYTES = 1 << 20


def signature(key, backend, method, path, host, headers):
    material = json.dumps(
        [backend, method, path, host, sorted(headers.items())],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hmac.new(key, material.encode("utf-8"), hashlib.sha256).hexdigest()


class Counts:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_rid = {}

    def arrive(self, rid, backend):
        with self.lock:
            per = self.by_rid.setdefault(rid, {})
            per[backend] = per.get(backend, 0) + 1
            return per[backend]

    def total_for(self, rid):
        with self.lock:
            return sum(self.by_rid.get(rid, {}).values())

    def dump(self):
        with self.lock:
            return json.loads(json.dumps(self.by_rid))


def _fail_rule(value):
    try:
        code, _, k = value.partition("x")
        return int(code), int(k)
    except ValueError:
        return None


async def _read_http_request(reader):
    head = await reader.readuntil(b"\r\n\r\n")
    if len(head) > MAX_HEADER_BYTES:
        raise ValueError("headers too large")
    lines = head.decode("latin-1").split("\r\n")
    method, target, _ = (lines[0].split(" ", 2) + ["", ""])[:3]
    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        name, _, value = line.partition(":")
        name = name.strip().lower()
        value = value.strip()
        headers[name] = value if name not in headers else headers[name] + "," + value
    body = b""
    if headers.get("transfer-encoding", "").lower() == "chunked":
        while True:
            size_line = await reader.readuntil(b"\r\n")
            size = int(size_line.split(b";")[0].strip() or b"0", 16)
            if size == 0:
                await reader.readuntil(b"\r\n")
                break
            chunk = await reader.readexactly(size + 2)
            body += chunk[:-2]
            if len(body) > MAX_BODY_BYTES:
                raise ValueError("body too large")
    elif headers.get("content-length"):
        n = int(headers["content-length"])
        if n > MAX_BODY_BYTES:
            raise ValueError("body too large")
        body = await reader.readexactly(n)
    return method, target, headers, body


class HttpBackend:
    def __init__(self, spec, key, counts):
        self.id = spec["id"]
        self.port = int(spec["port"])
        self.key = key
        self.counts = counts
        self.tls = None
        if spec["kind"] == "tls":
            self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            with tempfile.TemporaryDirectory() as d:
                cert = os.path.join(d, "c.pem")
                keyf = os.path.join(d, "k.pem")
                with open(cert, "w", encoding="utf-8") as h:
                    h.write(spec["cert"])
                with open(keyf, "w", encoding="utf-8") as h:
                    h.write(spec["key"])
                self.tls.load_cert_chain(cert, keyf)

    async def handle(self, reader, writer):
        try:
            while True:
                try:
                    method, target, headers, _ = await _read_http_request(reader)
                except (asyncio.IncompleteReadError, ConnectionError, ValueError):
                    break
                rid = headers.get("x-lab-rid", "")
                n = self.counts.arrive(rid, self.id)
                status = 200
                if headers.get("x-lab-status", "").isdigit():
                    status = int(headers["x-lab-status"])
                rule = _fail_rule(headers.get("x-lab-fail", ""))
                if rule is not None and n <= rule[1]:
                    status = rule[0]
                delay = headers.get("x-lab-delay-ms", "")
                if delay.isdigit():
                    await asyncio.sleep(min(int(delay), 30000) / 1000.0)
                host = headers.get("host", "")
                sig = signature(self.key, self.id, method, target, host, headers)
                body = json.dumps(
                    {
                        "backend": self.id,
                        "method": method,
                        "path": target,
                        "host": host,
                        "headers": headers,
                        "sig": sig,
                    },
                    sort_keys=True,
                ).encode("utf-8")
                reason = "OK" if status == 200 else "Lab"
                close = headers.get("connection", "").lower() == "close"
                writer.write(
                    (
                        f"HTTP/1.1 {status} {reason}\r\n"
                        "content-type: application/json\r\n"
                        f"content-length: {len(body)}\r\n"
                        + ("connection: close\r\n" if close else "")
                        + "\r\n"
                    ).encode("latin-1")
                    + body
                )
                await writer.drain()
                if close:
                    break
        finally:
            with contextlib.suppress(OSError, RuntimeError):
                writer.close()

    async def serve(self):
        return await asyncio.start_server(
            self.handle, "127.0.0.1", self.port, ssl=self.tls, reuse_address=True
        )


class TcpBackend:
    def __init__(self, spec, key, counts):
        self.id = spec["id"]
        self.port = int(spec["port"])
        self.key = key
        self.counts = counts

    async def handle(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=10)
            text = line.decode("utf-8", "replace").strip()
            rid = text.split(" ", 1)[1] if " " in text else ""
            self.counts.arrive(rid, self.id)
            sig = signature(self.key, self.id, "TCP", "", "", {"x-lab-rid": rid})
            writer.write(
                (
                    json.dumps(
                        {
                            "backend": self.id,
                            "method": "TCP",
                            "path": "",
                            "host": "",
                            "headers": {"x-lab-rid": rid},
                            "sig": sig,
                        },
                        sort_keys=True,
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()
        except (TimeoutError, ConnectionError):
            pass
        finally:
            with contextlib.suppress(OSError, RuntimeError):
                writer.close()

    async def serve(self):
        return await asyncio.start_server(
            self.handle, "127.0.0.1", self.port, reuse_address=True
        )


def start_grpc(specs, key, counts):
    from concurrent import futures

    import grpc

    class Handler(grpc.GenericRpcHandler):
        def __init__(self, backend_id):
            self.backend_id = backend_id

        def service(self, details):
            method = details.method
            meta = {}
            for k, v in details.invocation_metadata:
                if isinstance(v, bytes):
                    continue
                meta[k.lower()] = (
                    v if k.lower() not in meta else meta[k.lower()] + "," + v
                )
            backend_id = self.backend_id

            def unary(request, context):
                rid = meta.get("x-lab-rid", "")
                counts.arrive(rid, backend_id)
                code = meta.get("x-lab-grpc-status", "")
                if code.isdigit() and int(code) != 0:
                    context.abort(_grpc_code(int(code)), "lab")
                sig = signature(key, backend_id, "POST", method, "", meta)
                return json.dumps(
                    {
                        "backend": backend_id,
                        "method": "POST",
                        "path": method,
                        "host": "",
                        "headers": meta,
                        "sig": sig,
                    },
                    sort_keys=True,
                ).encode("utf-8")

            return grpc.unary_unary_rpc_method_handler(unary)

    servers = []
    for spec in specs:
        server = grpc.server(
            futures.ThreadPoolExecutor(max_workers=8),
            handlers=[Handler(spec["id"])],
            options=[("grpc.so_reuseport", 0)],
        )
        if server.add_insecure_port(f"127.0.0.1:{int(spec['port'])}") == 0:
            raise OSError("cannot bind gRPC backend port {}".format(spec["port"]))
        server.start()
        servers.append(server)
    return servers


def _grpc_code(n):
    import grpc

    for c in grpc.StatusCode:
        if c.value[0] == n:
            return c
    return grpc.StatusCode.UNKNOWN


def serve_control(path, counts, stop):
    try:
        os.unlink(path)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    os.chmod(path, 0o600)
    srv.listen(8)
    srv.settimeout(0.5)
    while not stop.is_set():
        try:
            conn, _ = srv.accept()
        except TimeoutError:
            continue
        with conn:
            data = conn.recv(64).decode("utf-8", "replace").strip()
            if data == "COUNTS":
                conn.sendall(json.dumps(counts.dump()).encode("utf-8"))
            elif data == "PING":
                conn.sendall(b"PONG")


def main():
    spec = json.loads(sys.stdin.read())
    key = bytes.fromhex(spec["key"])
    counts = Counts()
    stop = threading.Event()
    grpc_specs = [b for b in spec["backends"] if b["kind"] == "grpc"]
    servers = start_grpc(grpc_specs, key, counts) if grpc_specs else []

    async def run():
        started = []
        for b in spec["backends"]:
            if b["kind"] in ("http", "tls"):
                started.append(await HttpBackend(b, key, counts).serve())
            elif b["kind"] == "tcp":
                started.append(await TcpBackend(b, key, counts).serve())
        threading.Thread(
            target=serve_control, args=(spec["control"], counts, stop), daemon=True
        ).start()
        await asyncio.Event().wait()

    try:
        asyncio.run(run())
    finally:
        stop.set()
        for s in servers:
            s.stop(0)


if __name__ == "__main__":
    main()
