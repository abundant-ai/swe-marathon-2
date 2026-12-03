"""Switchyard lab: the station side, the lab clock and a script player.

Python standard library only. Plays a lab script (JSON) against a running Switchyard service and prints
everything that crossed the wire. It records; it never judges.
"""

import base64
import hashlib
import http.client
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GUID = "258EAFA5-E914-47CA-95DC-C5AB0DC85B11"
ANSWER_WAIT = (
    5.0  # seconds of wall time a station waits for the answer to one of its calls
)
SETTLE = 0.03  # seconds of quiet after a tick before the lab looks for more frames
QUIET_ROUNDS = 2  # consecutive frame-free tick rounds that end a settle

DEFAULT_ANSWERS = {
    "ChangeConfiguration": {"status": "Accepted"},
    "RemoteStartTransaction": {"status": "Accepted"},
    "RemoteStopTransaction": {"status": "Accepted"},
    "ChangeAvailability": {"status": "Accepted"},
    "RequestStartTransaction": {"status": "Accepted"},
    "RequestStopTransaction": {"status": "Accepted"},
    "CostUpdated": {},
    "SetVariables": None,  # built from the request: one result per item, attributeStatus Accepted
}


# ----------------------------------------------------------------------------------------------- websocket
class WSClosed(Exception):
    pass


class WSClient:
    """A minimal RFC 6455 client: text frames, ping/pong, close."""

    def __init__(
        self, host, port, path, subprotocol, user=None, password=None, timeout=5.0
    ):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Key: " + key,
            "Sec-WebSocket-Version: 13",
            "Sec-WebSocket-Protocol: " + subprotocol,
        ]
        if user is not None:
            tok = base64.b64encode(
                ("{}:{}".format(user, password or "")).encode()
            ).decode()
            lines.append("Authorization: Basic " + tok)
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                break
            head += chunk
        hdr, _, self.buf = head.partition(b"\r\n\r\n")
        text = hdr.decode("latin-1").split("\r\n")
        try:
            self.status = int(text[0].split()[1])
        except (IndexError, ValueError):
            self.status = 0
        self.headers = {}
        for ln in text[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                self.headers[k.strip().lower()] = v.strip()
        self.protocol = self.headers.get("sec-websocket-protocol")
        ok = (
            self.status == 101
            and self.headers.get("sec-websocket-accept")
            == base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        )
        self.open = ok
        if not ok:
            self.sock.close()
        else:
            self.sock.settimeout(None)
        self.wlock = threading.Lock()

    def _send_frame(self, opcode, data):
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self.wlock:
            self.sock.sendall(hdr + mask + body)

    def send_text(self, text):
        if not self.open:
            raise WSClosed()
        try:
            self._send_frame(0x1, text.encode())
        except OSError:
            self.open = False
            raise WSClosed()

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WSClosed()
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_text(self):
        """Return the next text message; raise WSClosed when the connection ends."""
        parts = []
        while True:
            try:
                b1, b2 = self._read(2)
                n = b2 & 0x7F
                if n == 126:
                    n = struct.unpack("!H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._read(8))[0]
                mask = self._read(4) if b2 & 0x80 else None
                data = self._read(n)
            except OSError:
                self.open = False
                raise WSClosed()
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            op = b1 & 0x0F
            if op == 0x8:
                self.open = False
                try:
                    self._send_frame(0x8, data[:2])
                except OSError:
                    pass
                raise WSClosed()
            if op == 0x9:
                try:
                    self._send_frame(0xA, data)
                except OSError:
                    pass
                continue
            if op == 0xA:
                continue
            parts.append(data)
            if b1 & 0x80:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        if self.open:
            try:
                self._send_frame(0x8, struct.pack("!H", 1000))
            except OSError:
                pass
        self.open = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


# ----------------------------------------------------------------------------------------------- lab clock
class LabClock:
    """Serves GET /now with the lab time. The lab moves it; the service reads it."""

    def __init__(self, port, now):
        self.now = now
        clock = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?")[0] != "/now":
                    self.send_response(404)
                    self.end_headers()
                    return
                body = json.dumps({"now": clock.now}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# ----------------------------------------------------------------------------------------------- stations
class Station:
    def __init__(self, lab, sid):
        self.lab = lab
        self.id = sid
        self.ws = None
        self.protocol = None
        self.answers = dict(DEFAULT_ANSWERS)
        self.queue = []  # calls made while offline, sent in order after the next connect
        self.counter = 0
        self.waiting = {}  # message id -> [event, frame]
        self.unanswered = []  # Switchyard's calls received and not yet answered
        self.reader = None

    def next_id(self):
        self.counter += 1
        return str(self.counter)

    def answer_for(self, action, payload):
        a = self.answers.get(action, {})
        if isinstance(a, dict) and "$per_call" in a:
            seq = a["$per_call"]
            n = a.setdefault("$n", 0)
            a["$n"] = n + 1
            return seq[min(n, len(seq) - 1)]
        if action == "SetVariables" and a is None:
            items = payload.get("setVariableData") or []
            return {
                "setVariableResult": [
                    {
                        "attributeStatus": "Accepted",
                        "component": it.get("component", {}),
                        "variable": it.get("variable", {}),
                    }
                    for it in items
                ]
            }
        return a if a is not None else {}

    def answer(self, frame):
        mid, action, payload = frame[1], frame[2], frame[3] if len(frame) > 3 else {}
        a = self.answer_for(action, payload)
        if isinstance(a, dict) and "$callerror" in a:
            out = [4, mid, a["$callerror"], "", {}]
        elif isinstance(a, dict) and "$frame" in a:
            out = [3, mid] + list(a["$frame"])
        else:
            out = [3, mid, a]
        try:
            self.ws.send_text(json.dumps(out))
            self.lab.record(self.id, "out", out)
        except (WSClosed, AttributeError):
            pass
        if frame in self.unanswered:
            self.unanswered.remove(frame)

    def read_loop(self, ws):
        while True:
            try:
                text = ws.recv_text()
            except WSClosed:
                break
            try:
                frame = json.loads(text)
            except ValueError:
                self.lab.record(self.id, "in", {"unparsed": text[:2000]})
                continue
            self.lab.record(self.id, "in", frame)
            if not isinstance(frame, list) or not frame:
                continue
            if frame[0] == 2 and len(frame) >= 3:
                self.unanswered.append(frame)
                self.lab.on_service_call(self, frame)
                self.handle_call(frame)
            elif frame[0] in (3, 4) and len(frame) >= 2:
                w = self.waiting.get(frame[1])
                if w:
                    w[1] = frame
                    w[0].set()
        if self.ws is ws:
            self.ws = None

    def handle_call(self, frame):
        self.answer(frame)


# ----------------------------------------------------------------------------------------------- the player
class Lab:
    def __init__(
        self, ocpp_port=9000, api_port=8080, clock_port=7400, host="127.0.0.1"
    ):
        self.host = host
        self.ocpp_port = ocpp_port
        self.api_port = api_port
        self.clock_port = clock_port
        self.clock = None
        self.stations = {}
        self.lock = threading.Lock()
        self.frames = []  # every frame, in arrival order
        self.bound = {}  # names bound from answers (for example 1.6 transaction ids)
        self.steps = []  # the transcript

    # ------------------------------------------------------------------ recording
    def record(self, sid, direction, frame):
        with self.lock:
            self.frames.append({"st": sid, "d": direction, "f": frame})

    def on_service_call(self, station, frame):
        pass

    def mark(self):
        with self.lock:
            return len(self.frames)

    def since(self, m):
        with self.lock:
            return list(self.frames[m:])

    # ------------------------------------------------------------------ helpers
    station_class = Station

    def station(self, sid):
        if sid not in self.stations:
            self.stations[sid] = self.station_class(self, sid)
        return self.stations[sid]

    def resolve(self, v):
        if isinstance(v, dict):
            if len(v) == 1 and "$bound" in v:
                return self.bound.get(v["$bound"], "unbound:" + v["$bound"])
            if len(v) == 1 and "$session" in v:
                return self.session_id(v["$session"])
            return {k: self.resolve(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self.resolve(x) for x in v]
        return v

    def session_id(self, spec):
        station = spec["station"]
        tx = self.resolve(spec["tx"])
        st, body = self.http("GET", "/api/sessions?station=" + station, None)
        if st == 200 and isinstance(body, list):
            for s in body:
                if isinstance(s, dict) and str(s.get("transaction_id")) == str(tx):
                    return s.get("id")
        return "no-such-session"

    def http(self, method, path, body, timeout=10.0):
        try:
            c = http.client.HTTPConnection(self.host, self.api_port, timeout=timeout)
            data = json.dumps(body).encode() if body is not None else None
            hdrs = {"Content-Type": "application/json"} if data is not None else {}
            c.request(method, path, body=data, headers=hdrs)
            r = c.getresponse()
            raw = r.read()
            c.close()
            try:
                parsed = json.loads(raw) if raw else None
            except ValueError:
                parsed = {"unparsed": raw[:2000].decode("utf-8", "replace")}
            return r.status, parsed
        except (OSError, http.client.HTTPException) as e:
            return 0, {"error": type(e).__name__}

    # ------------------------------------------------------------------ operations
    def op_api(self, step):
        st, body = self.http(step["api"], step["path"], self.resolve(step.get("body")))
        return {"status": st, "body": body}

    def op_connect(self, step):
        s = self.station(step["connect"])
        if s.ws is not None and s.ws.open:
            s.ws.close()
            time.sleep(0.02)
        try:
            ws = WSClient(
                self.host,
                self.ocpp_port,
                "/ocpp/" + s.id,
                step["protocol"],
                s.id,
                step.get("password"),
            )
        except OSError as e:
            return {"connected": False, "error": type(e).__name__}
        res = {
            "connected": ws.open,
            "http_status": ws.status,
            "subprotocol": ws.protocol,
        }
        if not ws.open:
            return res
        s.ws, s.protocol = ws, step["protocol"]
        s.unanswered = []
        s.reader = threading.Thread(target=s.read_loop, args=(ws,), daemon=True)
        s.reader.start()
        self.after_connect(s)
        sent = []
        while s.queue and s.ws is not None:
            action, payload, bind = s.queue.pop(0)
            sent.append(self.call(s, action, payload, bind))
        if sent:
            res["replayed"] = sent
        return res

    def after_connect(self, s):
        pass

    def op_disconnect(self, step):
        s = self.station(step["disconnect"])
        if s.ws is not None:
            s.ws.close()
            s.ws = None
        time.sleep(0.02)
        return {"disconnected": True}

    def call(self, s, action, payload, bind=None):
        payload = self.resolve(payload)
        if s.ws is None or not s.ws.open:
            s.queue.append((action, payload, bind))
            return {"queued": action}
        mid = s.next_id()
        ev = threading.Event()
        s.waiting[mid] = [ev, None]
        frame = [2, mid, action, payload]
        try:
            s.ws.send_text(json.dumps(frame))
            self.record(s.id, "out", frame)
        except WSClosed:
            s.waiting.pop(mid, None)
            s.queue.append((action, payload, bind))
            return {"queued": action}
        ev.wait(ANSWER_WAIT)
        got = s.waiting.pop(mid)[1]
        if got is None:
            return {"action": action, "answer": None}
        if (
            bind
            and got[0] == 3
            and isinstance(got[2], dict)
            and action == "StartTransaction"
        ):
            self.bound[bind] = got[2].get("transactionId")
        return {"action": action, "answer": got}

    def op_send(self, step):
        s = self.station(step["send"])
        return self.call(s, step["action"], step.get("payload", {}), step.get("bind"))

    def op_answers(self, step):
        s = self.station(step["answers"])
        for k, v in step["set"].items():
            s.answers[k] = json.loads(json.dumps(v))
        return {"answers": sorted(step["set"])}

    def op_tick(self, step):
        if self.clock is not None:
            self.clock.now = step["tick"]
        st, _body = self.http("POST", "/lab/tick", {"now": step["tick"]})
        return {"tick": step["tick"], "status": st}

    def settle(self):
        """Same-time ticks until two rounds in a row bring no new frame from the service."""
        quiet = 0
        rounds = 0
        while quiet < QUIET_ROUNDS and rounds < 50:
            rounds += 1
            m = self.mark()
            now = self.clock.now if self.clock is not None else None
            st, _ = (
                self.http("POST", "/lab/tick", {"now": now}, timeout=5.0)
                if now
                else (0, None)
            )
            if st != 200:
                time.sleep(0.1)
                return
            time.sleep(SETTLE)
            new = [f for f in self.since(m) if f["d"] == "in"]
            quiet = 0 if new else quiet + 1

    def op_raw(self, step):
        """Sends one text message as it is, then waits (up to ANSWER_WAIT) for a CALLRESULT or CALLERROR, unless
        the step says "wait": false (for a message that needs no answer)."""
        s = self.station(step["raw"])
        if s.ws is None or not s.ws.open:
            return {"sent": False}
        m = self.mark()
        try:
            s.ws.send_text(step["text"])
        except WSClosed:
            return {"sent": False}
        self.record(s.id, "out", {"raw": step["text"]})
        if step.get("wait") is False:
            return {"sent": True}
        t0 = time.time()
        while time.time() - t0 < ANSWER_WAIT:
            for fr in self.since(m):
                f = fr["f"]
                if (
                    fr["st"] == s.id
                    and fr["d"] == "in"
                    and isinstance(f, list)
                    and f
                    and f[0] in (3, 4)
                ):
                    return {"sent": True, "answered": True}
            time.sleep(0.005)
        return {"sent": True, "answered": False}

    OPS = ("api", "connect", "disconnect", "send", "raw", "answers", "tick")

    def run_step(self, i, step):
        m = self.mark()
        op = next((k for k in self.OPS if k in step), None)
        if op is None:
            res = {"error": "unknown step"}
        else:
            res = getattr(self, "op_" + op)(step)
        self.settle()
        rec = {"i": i, "op": op, "step": step, "result": res, "frames": self.since(m)}
        self.steps.append(rec)
        return rec

    def play(self, script):
        for i, step in enumerate(script["steps"]):
            self.run_step(i, step)
        return self.steps

    def close(self):
        for s in self.stations.values():
            if s.ws is not None:
                s.ws.close()
                s.ws = None


# ----------------------------------------------------------------------------------------------- service
class Service:
    """Starts `bash start.sh` in its own process group with the lab's environment, and stops it."""

    def __init__(
        self,
        app_dir,
        data_dir,
        ocpp_port,
        api_port,
        clock_port,
        log_path=None,
        wrap=None,
        env=None,
    ):
        self.app_dir, self.data_dir = app_dir, data_dir
        self.ports = (ocpp_port, api_port, clock_port)
        self.log_path = log_path
        self.wrap = wrap or []
        self.extra_env = env or {}
        self.proc = None

    def env(self):
        e = {k: v for k, v in os.environ.items() if not k.startswith("SWITCHYARD_")}
        e.update(
            {
                "SWITCHYARD_DATA": self.data_dir,
                "SWITCHYARD_OCPP_PORT": str(self.ports[0]),
                "SWITCHYARD_API_PORT": str(self.ports[1]),
                "SWITCHYARD_LABCLOCK": f"http://127.0.0.1:{self.ports[2]}",
            }
        )
        e.update(self.extra_env)
        return e

    def start(self, ready_within=15.0):

        busy = [p for p in self.ports[:2] if _port_open(p)]
        if busy:
            sys.stderr.write(f"labrun: port(s) {busy} already in use; not starting\n")
            return False
        os.makedirs(self.data_dir, exist_ok=True)
        log = open(self.log_path, "ab") if self.log_path else subprocess.DEVNULL  # noqa: SIM115 (kept by the child)
        self.proc = subprocess.Popen(
            self.wrap + ["bash", "start.sh"],
            cwd=self.app_dir,
            env=self.env(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        t0 = time.time()
        while time.time() - t0 < ready_within:
            if self.proc.poll() is not None:
                return False
            if all(_port_open(p) for p in self.ports[:2]):
                return True
            time.sleep(0.05)
        return False

    def stop(self):

        if self.proc is None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        self.proc = None
        t0 = time.time()
        while any(_port_open(p) for p in self.ports[:2]) and time.time() - t0 < 3:
            time.sleep(0.05)


def _port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False
