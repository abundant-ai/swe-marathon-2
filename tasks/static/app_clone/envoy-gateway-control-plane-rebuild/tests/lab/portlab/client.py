"""Sending a world's requests to the proxies and recording what came back.

HTTP/1.1 requests are written byte for byte, so a path such as `//a/%2Fb` reaches the proxy as
written. Every request carries `x-lab-rid`, and closes its connection when answered.
"""

import hashlib
import hmac
import json
import socket
import ssl
import time

from .echo import signature

READ_LIMIT = 1 << 20


def _tls_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _read_all(sock, deadline):
    chunks = []
    total = 0
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError()
        sock.settimeout(left)
        data = sock.recv(65536)
        if not data:
            break
        chunks.append(data)
        total += len(data)
        if total > READ_LIMIT:
            break
    return b"".join(chunks)


def _parse_http(raw):
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        return None
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        return None
    status = int(parts[1])
    headers = []
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers.append((name.strip().lower(), value.strip()))
    hmap = {}
    for k, v in headers:
        hmap.setdefault(k, []).append(v)
    if "chunked" in ",".join(hmap.get("transfer-encoding", [])).lower():
        out = b""
        rest = body
        while rest:
            size_line, _, rest = rest.partition(b"\r\n")
            try:
                size = int(size_line.split(b";")[0].strip() or b"0", 16)
            except ValueError:
                break
            if size == 0:
                break
            out += rest[:size]
            rest = rest[size + 2 :]
        body = out
    elif hmap.get("content-length"):
        try:
            body = body[: int(hmap["content-length"][0])]
        except ValueError:
            pass
    return status, headers, body


def _echo_of(key, body):
    try:
        doc = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(doc, dict) or "sig" not in doc or "backend" not in doc:
        return None
    try:
        expect = signature(
            key, doc["backend"], doc["method"], doc["path"], doc["host"], doc["headers"]
        )
    except (KeyError, TypeError, AttributeError):
        return None
    if not hmac.compare_digest(expect, str(doc["sig"])):
        return None
    return {
        "method": doc["method"],
        "path": doc["path"],
        "host": doc["host"],
        "headers": doc["headers"],
        "backend": doc["backend"],
    }


def _fingerprint(sock):
    try:
        der = sock.getpeercert(binary_form=True)
    except (ValueError, AttributeError):
        return None
    return hashlib.sha256(der).hexdigest()[:16] if der else None


def _http_request_bytes(req, rid):
    method = req.get("method", "GET")
    path = req.get("path", "/")
    lines = [f"{method} {path} HTTP/1.1", "host: {}".format(req.get("host", ""))]
    for k, v in req.get("headers", []):
        lines.append(f"{k}: {v}")
    lab = req.get("lab") or {}
    if "status" in lab:
        lines.append(f"x-lab-status: {int(lab['status'])}")
    if "fail" in lab:
        lines.append("x-lab-fail: {}".format(lab["fail"]))
    if "delay_ms" in lab:
        lines.append(f"x-lab-delay-ms: {int(lab['delay_ms'])}")
    lines.append(f"x-lab-rid: {rid}")
    body = req.get("body", "").encode("utf-8")
    if body or method in ("POST", "PUT", "PATCH"):
        lines.append(f"content-length: {len(body)}")
    lines.append("connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


def _outcome(rid, code, key, raw_http=None, cert=None):
    out = {
        "id": rid,
        "code": code,
        "backend": None,
        "seen": None,
        "resp": None,
        "body": None,
        "cert": cert,
    }
    if raw_http is None:
        return out
    parsed = _parse_http(raw_http)
    if parsed is None:
        out["code"] = "bad-response"
        return out
    status, headers, body = parsed
    out["code"] = status
    out["resp"] = headers
    echo = _echo_of(key, body)
    if echo is not None:
        out["backend"] = echo.pop("backend")
        out["seen"] = echo
    else:
        out["body"] = body[:4096].decode("utf-8", "replace")
    return out


def send_http(req, rid, key, timeout_s, tls=False):
    deadline = time.monotonic() + timeout_s
    try:
        sock = socket.create_connection(
            ("127.0.0.1", int(req["port"])), timeout=timeout_s
        )
    except ConnectionRefusedError:
        return _outcome(rid, "refused", key)
    except (TimeoutError, OSError):
        return _outcome(rid, "timeout", key)
    cert = None
    try:
        if tls:
            try:
                sock = _tls_context().wrap_socket(
                    sock, server_hostname=req.get("sni") or req.get("host") or None
                )
            except (ssl.SSLError, OSError):
                return _outcome(rid, "tls-failed", key)
            cert = _fingerprint(sock)
        sock.sendall(_http_request_bytes(req, rid))
        raw = _read_all(sock, deadline)
    except TimeoutError:
        return _outcome(rid, "timeout", key, cert=cert)
    except (ConnectionResetError, BrokenPipeError, ssl.SSLError, OSError):
        return _outcome(rid, "reset", key, cert=cert)
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if not raw:
        return _outcome(rid, "reset", key, cert=cert)
    return _outcome(rid, None, key, raw_http=raw, cert=cert)


def send_tcp(req, rid, key, timeout_s):
    deadline = time.monotonic() + timeout_s
    try:
        sock = socket.create_connection(
            ("127.0.0.1", int(req["port"])), timeout=timeout_s
        )
    except ConnectionRefusedError:
        return _outcome(rid, "refused", key)
    except (TimeoutError, OSError):
        return _outcome(rid, "timeout", key)
    try:
        sock.sendall((f"PING {rid}\n").encode())
        raw = _read_all(sock, deadline)
    except TimeoutError:
        return _outcome(rid, "timeout", key)
    except OSError:
        return _outcome(rid, "reset", key)
    finally:
        sock.close()
    out = _outcome(rid, "reset" if not raw else "ok", key)
    if raw:
        echo = _echo_of(key, raw.strip())
        if echo is not None:
            out["backend"] = echo.pop("backend")
            out["seen"] = echo
        else:
            out["body"] = raw[:4096].decode("utf-8", "replace")
    return out


def send_grpc(req, rid, key, timeout_s):
    import grpc

    opts = [("grpc.default_authority", req.get("host", "")), ("grpc.enable_retries", 0)]
    channel = grpc.insecure_channel(f"127.0.0.1:{int(req['port'])}", options=opts)
    meta = [(k.lower(), v) for k, v in req.get("headers", [])]
    lab = req.get("lab") or {}
    if "grpc_status" in lab:
        meta.append(("x-lab-grpc-status", str(int(lab["grpc_status"]))))
    meta.append(("x-lab-rid", rid))
    call = channel.unary_unary(
        req.get("path", "/lab.Echo/Call"),
        request_serializer=None,
        response_deserializer=None,
    )
    out = _outcome(rid, None, key)
    try:
        resp = call(b"lab", metadata=meta, timeout=timeout_s)
        out["code"] = "grpc:OK"
        echo = _echo_of(key, resp)
        if echo is not None:
            out["backend"] = echo.pop("backend")
            out["seen"] = echo
        else:
            out["body"] = resp[:4096].decode("utf-8", "replace")
    except grpc.RpcError as e:
        out["code"] = f"grpc:{e.code().name}"
    finally:
        channel.close()
    return out


def send(req, key, timeout_s=8.0, suffix="", deadline=None):
    """Send one request spec (possibly repeated) and return the list of outcomes. Past `deadline`,
    or after five timeouts in a row, the remaining repeats are recorded as timed out unsent."""
    proto = req.get("proto", "http")
    n = int(req.get("repeat", 1))
    outs = []
    streak = 0
    for i in range(n):
        rid = (req["id"] if n == 1 else f"{req['id']}.{i + 1}") + suffix
        t = float(req.get("timeout_s", timeout_s))
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0 or streak >= 5:
                outs.append(_outcome(rid, "timeout", key))
                continue
            t = max(0.1, min(t, left))
        elif streak >= 5:
            outs.append(_outcome(rid, "timeout", key))
            continue
        if proto == "http":
            outs.append(send_http(req, rid, key, t))
        elif proto in ("https", "tls"):
            outs.append(send_http(req, rid, key, t, tls=True))
        elif proto == "grpc":
            outs.append(send_grpc(req, rid, key, t))
        elif proto == "tcp":
            outs.append(send_tcp(req, rid, key, t))
        streak = streak + 1 if outs and outs[-1]["code"] == "timeout" else 0
        gap = req.get("gap_ms")
        if gap:
            time.sleep(int(gap) / 1000.0)
    return outs
