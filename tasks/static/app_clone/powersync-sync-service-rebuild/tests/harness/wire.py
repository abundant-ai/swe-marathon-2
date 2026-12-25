"""HTTP and token helpers: HS256 tokens, JSON routes in the {"data": ...} envelope, NDJSON streams."""

import base64
import hashlib
import hmac
import http.client
import json
import time
import urllib.parse


def b64u(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64u_decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(secret_b64u, kid, audience, subject, claims, lifetime=3600, now=None):
    """An HS256 token for `subject` with extra `claims`; the key is the decoded secret."""
    issued = int(now if now is not None else time.time())
    header = {"alg": "HS256", "kid": kid, "typ": "JWT"}
    payload = dict(claims)
    payload.update(
        {"sub": subject, "aud": audience, "iat": issued, "exp": issued + lifetime}
    )
    signing = (
        b64u(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + b64u(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode(
                "utf-8"
            )
        )
    )
    sig = hmac.new(
        b64u_decode(secret_b64u), signing.encode("ascii"), hashlib.sha256
    ).digest()
    return signing + "." + b64u(sig)


class Endpoint:
    def __init__(self, port, admin_token, secret_b64u, kid, audience):
        self.host = "127.0.0.1"
        self.port = int(port)
        self.admin_token = admin_token
        self.secret = secret_b64u
        self.kid = kid
        self.audience = audience

    def token(self, subject, claims):
        return make_token(self.secret, self.kid, self.audience, subject, claims)

    def request(self, method, path, body=None, token=None, timeout=30.0):
        """(status, decoded JSON or None, raw text). Never raises for HTTP-level failures."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(8 << 20).decode("utf-8", "replace")
            status = resp.status
        except (OSError, http.client.HTTPException) as e:
            return 0, None, "transport: " + type(e).__name__
        finally:
            conn.close()
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            parsed = None
        return status, parsed, raw

    def alive(self, timeout=2.0):
        status, _, _ = self.request("GET", "/probes/liveness", timeout=timeout)
        return status == 200

    def validate(self, document, timeout=20.0):
        status, parsed, raw = self.request(
            "POST",
            "/api/admin/v1/validate",
            {"sync_rules": document},
            token=self.admin_token,
            timeout=timeout,
        )
        if (
            status != 200
            or not isinstance(parsed, dict)
            or not isinstance(parsed.get("data"), dict)
        ):
            return None, f"status {status}: {raw[:300]}"
        return parsed["data"], None

    def write_checkpoint(self, token, client_id, timeout=30.0):
        path = "/write-checkpoint2.json?" + urllib.parse.urlencode(
            {"client_id": client_id}
        )
        status, parsed, raw = self.request("GET", path, token=token, timeout=timeout)
        try:
            value = parsed["data"]["write_checkpoint"]
            return int(str(value)), None
        except (TypeError, KeyError, ValueError):
            return None, f"status {status}: {raw[:300]}"

    def checkpoint_request(self, token, client_id, request_id, timeout=30.0):
        body = {"client_id": client_id, "checkpoint_request_id": str(request_id)}
        status, parsed, raw = self.request(
            "POST", "/sync/checkpoint-request", body, token=token, timeout=timeout
        )
        try:
            value = parsed["data"]["checkpoint_request_id"]
            return int(str(value)), None
        except (TypeError, KeyError, ValueError):
            return None, f"status {status}: {raw[:300]}"

    def open_stream(self, token, body, timeout=120.0, read_timeout=None):
        """An open /sync/stream response, or (None, reason). `timeout` bounds the wait for the
        response's head; `read_timeout` (default: the same) each later read."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/x-ndjson",
            "Authorization": "Token " + token,
            "Accept-Encoding": "identity",
        }
        try:
            conn.request("POST", "/sync/stream", body=data, headers=headers)
            sock = conn.sock
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            return None, "transport: " + type(e).__name__
        if resp.status != 200:
            try:
                raw = resp.read(4096).decode("utf-8", "replace")
            except (OSError, http.client.HTTPException):
                raw = ""
            conn.close()
            return None, f"status {resp.status}: {raw[:300]}"
        if read_timeout is not None and sock is not None:
            try:
                sock.settimeout(read_timeout)
            except OSError:
                pass
        return (conn, resp, sock), None
