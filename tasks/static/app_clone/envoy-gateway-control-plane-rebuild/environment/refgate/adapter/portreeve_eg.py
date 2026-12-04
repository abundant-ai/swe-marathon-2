"""Portreeve backed by Envoy Gateway v1.10.0 in standalone mode (file provider, host infrastructure).

For every revision the platform publishes, this program copies the revision's YAML files into a
folder of its own, starts a fresh Envoy Gateway on them, and:

* reads Envoy Gateway's status records (the file provider logs every status update as a JSON log line
  whose message is "Got new status for <Kind>" followed by the status in YAML, keyed namespace/name)
  and serves the latest status of every resource on GET /v1/statuses;
* relays the proxies' plaintext delta ADS streams to Envoy Gateway's xDS server (mutual TLS on
  127.0.0.1:18000, with the client certificate Envoy Gateway generates for its own proxies);
* reports a revision on GET /v1/sync once Envoy Gateway has been up for a moment, its status records
  have gone quiet, and every relayed stream has acknowledged every response.

Envoy Gateway's own host proxies are replaced by a stand-in that only sleeps (pre-installed where
func-e looks for Envoy 1.40.2), so the platform's proxies are the only data plane. Envoy Gateway's
admin console is pointed at an address that cannot be bound, and its metrics endpoint is off.

PORTREEVE_XDS and PORTREEVE_API are `host:port` addresses, or `unix:<path>` sockets, which are made
connectable by every user that can enter their folder.
"""

import contextlib
import http.server
import json
import os
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
from concurrent import futures

import grpc
import yaml

DELTA = (
    "/envoy.service.discovery.v3.AggregatedDiscoveryService/DeltaAggregatedResources"
)
EG_XDS = "127.0.0.1:18000"
STATUS_PREFIX = "Got new status for "
UPDATE_MSG = "received a status update"
MAX_MSG = 256 << 20
QUIET_S = 2.0
MIN_UP_S = 1.5
SETTLE_LIMIT_S = 100.0

CONFIG = """\
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: EnvoyGateway
gateway:
  controllerName: gateway.envoyproxy.io/gatewayclass-controller
provider:
  type: Custom
  custom:
    resource:
      type: File
      file:
        paths: ["{files}"]
    infrastructure:
      type: Host
      host:
        configHome: {home}/config
        dataHome: {home}/data
        stateHome: {home}/state
        runtimeDir: {home}/run
logging:
  level:
    default: info
  encoder: JSON
admin:
  address:
    host: 192.0.2.1
    port: 19000
telemetry:
  metrics:
    prometheus:
      disable: true
extensionApis:
  enableBackend: true
"""

STUB = """#!/bin/sh
if [ -n "$PORTREEVE_STUB_DIR" ]; then printf '%s\\n' "$@" > "$PORTREEVE_STUB_DIR/proxy-$$" 2>/dev/null; fi
exec sleep 2147483647
"""


def _varint(buf, i):
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def proto_fields(buf):
    """Yield (field number, value) for the length-delimited and varint fields of a message."""
    i = 0
    n = len(buf)
    while i < n:
        key, i = _varint(buf, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(buf, i)
            yield num, v
        elif wt == 2:
            ln, i = _varint(buf, i)
            yield num, bytes(buf[i : i + ln])
            i += ln
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        else:
            return


def parse_request(raw):
    out = {"node": None, "cluster": None, "type": "", "nonce": "", "error": False}
    try:
        for num, v in proto_fields(raw):
            if num == 1 and isinstance(v, bytes):
                for n2, v2 in proto_fields(v):
                    if n2 == 1 and isinstance(v2, bytes):
                        out["node"] = v2.decode("utf-8", "replace")
                    elif n2 == 2 and isinstance(v2, bytes):
                        out["cluster"] = v2.decode("utf-8", "replace")
            elif num == 2 and isinstance(v, bytes):
                out["type"] = v.decode("utf-8", "replace")
            elif num == 6 and isinstance(v, bytes):
                out["nonce"] = v.decode("utf-8", "replace")
            elif num == 7:
                out["error"] = True
    except IndexError:
        pass
    return out


def parse_response(raw):
    out = {"type": "", "nonce": ""}
    try:
        for num, v in proto_fields(raw):
            if num == 4 and isinstance(v, bytes):
                out["type"] = v.decode("utf-8", "replace")
            elif num == 5 and isinstance(v, bytes):
                out["nonce"] = v.decode("utf-8", "replace")
    except IndexError:
        pass
    return out


def strip_volatile(x):
    if isinstance(x, dict):
        return {
            k: strip_volatile(v)
            for k, v in x.items()
            if k not in ("lastTransitionTime", "observedGeneration")
        }
    if isinstance(x, list):
        return [strip_volatile(v) for v in x]
    return x


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.generation = 0
        self.revision = 0
        self.synced = 0
        self.eg_started = 0.0
        self.last_record = 0.0
        self.statuses = {}
        self.streams = {}
        self.nodes_seen = set()
        self.last_response = 0.0
        self.next_stream = 0
        self.wait_reason = ""
        self.ended = {}
        self.last_end = ""


STATE = State()


class Stream:
    """One relayed stream. Its generation is the Envoy Gateway start that sent it its first
    response, so a proxy that connects before Envoy Gateway is up belongs to that start."""

    def __init__(self):
        self.generation = None
        self.node = None
        self.outstanding = {}


def relay_handler(creds, server_name):
    def stream(request_iterator, context):
        with STATE.lock:
            STATE.next_stream += 1
            sid = STATE.next_stream
            st = Stream()
            STATE.streams[sid] = st
        channel = grpc.secure_channel(
            EG_XDS,
            creds,
            options=[
                ("grpc.ssl_target_name_override", server_name),
                ("grpc.default_authority", server_name),
                ("grpc.max_receive_message_length", MAX_MSG),
                ("grpc.max_send_message_length", MAX_MSG),
            ],
        )
        call = channel.stream_stream(
            DELTA, request_serializer=None, response_deserializer=None
        )

        def upstream_requests():
            for raw in request_iterator:
                req = parse_request(raw)
                with STATE.lock:
                    if req["node"] and st.node is None:
                        st.node = req["node"]
                        STATE.nodes_seen.add(req["node"])
                    if req["nonce"]:
                        st.outstanding.pop(req["nonce"], None)
                yield raw

        ending = "closed by the proxy"
        try:
            for raw in call(upstream_requests(), wait_for_ready=True):
                resp = parse_response(raw)
                with STATE.lock:
                    if st.generation is None:
                        st.generation = STATE.generation
                    if resp["nonce"]:
                        st.outstanding[resp["nonce"]] = resp["type"]
                    STATE.last_response = time.monotonic()
                yield raw
            ending = "upstream ended"
        except grpc.RpcError as e:
            code = e.code() if hasattr(e, "code") else None
            ending = f"upstream {code}"
        finally:
            with STATE.lock:
                STATE.streams.pop(sid, None)
                if st.node:
                    STATE.ended[st.node] = (st.generation, bool(st.outstanding))
                    STATE.last_end = f"{st.node}: {ending}"
            channel.close()
        context.abort(grpc.StatusCode.UNAVAILABLE, "upstream stream ended")

    class Handler(grpc.GenericRpcHandler):
        def service(self, details):
            if details.method != DELTA:
                return None
            return grpc.stream_stream_rpc_method_handler(stream)

    return Handler()


class EnvoyGateway:
    def __init__(self, binary, home):
        self.binary = binary
        self.home = home
        self.proc = None
        self.log = open(  # noqa: SIM115 - kept open for the life of the program
            os.path.join(home, "envoy-gateway.log"), "a", buffering=1, encoding="utf-8"
        )

    def prepare(self):
        for d in ("config", "data", "state", "run", "stub"):
            os.makedirs(os.path.join(self.home, d), exist_ok=True)
        stub_dir = os.path.join(self.home, "data", "envoy-versions", "1.40.2", "bin")
        os.makedirs(stub_dir, exist_ok=True)
        stub = os.path.join(stub_dir, "envoy")
        with open(stub, "w", encoding="utf-8") as h:
            h.write(STUB)
        os.chmod(stub, 0o755)
        if not os.path.exists(
            os.path.join(self.home, "config", "certs", "envoy-gateway", "tls.crt")
        ):
            subprocess.run(
                [
                    self.binary,
                    "certgen",
                    "--local",
                    "--config-home",
                    os.path.join(self.home, "config"),
                ],
                check=True,
                stdout=self.log,
                stderr=self.log,
                timeout=60,
            )

    def server_name(self):
        """A DNS name from the xDS server certificate, for the TLS name check."""
        path = os.path.join(self.home, "config", "certs", "envoy-gateway", "tls.crt")
        try:
            import ssl

            info = ssl._ssl._test_decode_cert(path)
            for kind, value in info.get("subjectAltName", ()):
                if kind == "DNS" and "*" not in value:
                    return value
        except (AttributeError, OSError, ValueError):
            pass
        return "envoy-gateway"

    def certs(self):
        d = os.path.join(self.home, "config", "certs", "envoy")
        with open(os.path.join(d, "ca.crt"), "rb") as h:
            ca = h.read()
        with open(os.path.join(d, "tls.crt"), "rb") as h:
            crt = h.read()
        with open(os.path.join(d, "tls.key"), "rb") as h:
            key = h.read()
        return grpc.ssl_channel_credentials(
            root_certificates=ca, private_key=key, certificate_chain=crt
        )

    def stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        self.proc = None
        self.stop_stand_ins()

    def stop_stand_ins(self):
        """End any stand-in proxy left behind; each one recorded its pid in its file name."""
        stub_dir = os.path.join(self.home, "stub")
        for name in os.listdir(stub_dir) if os.path.isdir(stub_dir) else []:
            pid = name.rpartition("-")[2]
            if pid.isdigit():
                with contextlib.suppress(OSError):
                    os.kill(int(pid), signal.SIGKILL)
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(stub_dir, name))

    def start(self, files_dir, generation):
        cfg = os.path.join(self.home, f"config-{generation}.yaml")
        with open(cfg, "w", encoding="utf-8") as h:
            h.write(CONFIG.format(files=files_dir, home=self.home))
        env = dict(os.environ)
        env["PORTREEVE_STUB_DIR"] = os.path.join(self.home, "stub")
        env["HOME"] = self.home
        self.proc = subprocess.Popen(
            [self.binary, "server", "--config-path", cfg],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        threading.Thread(
            target=self.read_log, args=(self.proc, generation), daemon=True
        ).start()

    def read_log(self, proc, generation):
        for line in proc.stdout:
            text = line.decode("utf-8", "replace")
            self.log.write(text)
            try:
                rec = json.loads(text)
            except ValueError:
                continue
            msg = rec.get("msg", "") if isinstance(rec, dict) else ""
            if msg == UPDATE_MSG:
                with STATE.lock:
                    if generation == STATE.generation:
                        STATE.last_record = time.monotonic()
                continue
            if not msg.startswith(STATUS_PREFIX):
                continue
            head, _, body = msg.partition("\n")
            kind = head[len(STATUS_PREFIX) :].strip()
            key = str(rec.get("key", ""))
            ns, _, name = key.rpartition("/")
            try:
                status = yaml.safe_load(body) or {}
            except yaml.YAMLError:
                status = None
            if not isinstance(status, dict) or not kind or not name:
                self.count_parse_error()
                continue
            with STATE.lock:
                if generation != STATE.generation:
                    continue
                STATE.statuses[(kind, ns, name)] = strip_volatile(status)
                STATE.last_record = time.monotonic()
        self.log.flush()

    def count_parse_error(self):
        """Status records that could not be read are counted in <home>/parse-errors."""
        path = os.path.join(self.home, "parse-errors")
        try:
            with open(path, encoding="utf-8") as h:
                n = int(h.read().strip() or 0)
        except (OSError, ValueError):
            n = 0
        with open(path, "w", encoding="utf-8") as h:
            h.write(f"{n + 1}\n")


def copy_yaml(src, dst):
    os.makedirs(dst)
    for name in sorted(os.listdir(src)):
        if name.startswith(".") or not (name.endswith((".yaml", ".yml"))):
            continue
        p = os.path.join(src, name)
        if os.path.isfile(p):
            shutil.copyfile(p, os.path.join(dst, name))


def read_revision(link):
    try:
        target = os.path.realpath(link)
        with open(os.path.join(target, "REVISION"), encoding="utf-8") as h:
            return int(h.read().strip()), target
    except (OSError, ValueError):
        return 0, None


def wait_reason(rev, now):
    """Why revision `rev` is not reported yet, or None once it is. The caller holds STATE.lock.

    Envoy Gateway must have started, sent at least one status update (statuses are what it
    publishes first), gone quiet for QUIET_S, and every relayed stream must belong to this start,
    have acknowledged every response and include every proxy seen so far."""
    if STATE.revision != rev or STATE.eg_started == 0.0:
        return "revision not started"
    up = now - STATE.eg_started
    if up >= SETTLE_LIMIT_S:
        return None
    if up < MIN_UP_S:
        return "starting"
    if not STATE.last_record:
        return "no status update yet"
    if now - STATE.last_record < QUIET_S:
        return "status updates not quiet"
    live = list(STATE.streams.values())
    old = sum(
        1 for s in live if s.generation is not None and s.generation != STATE.generation
    )
    if old:
        return f"{old} stream(s) from an earlier start"
    waiting = sorted({t for s in live for t in s.outstanding.values()})
    if waiting:
        return "unacknowledged: " + ", ".join(w.rsplit(".", 1)[-1] for w in waiting)
    if STATE.last_response and now - STATE.last_response < 0.5:
        return "responses not quiet"
    # A proxy whose stream ended after it acknowledged everything this start sent keeps that
    # configuration, so it does not hold the revision back.
    done = {
        n
        for n, (gen, open_nonces) in STATE.ended.items()
        if gen == STATE.generation and not open_nonces
    }
    missing = STATE.nodes_seen - {s.node for s in live if s.node} - done
    if missing:
        return (
            f"not connected: {', '.join(sorted(missing))} (last end {STATE.last_end})"
        )
    return None


def ready_for(rev):
    now = time.monotonic()
    with STATE.lock:
        why = wait_reason(rev, now)
        STATE.wait_reason = why or ""
        return why is None


def note_wait(path, last):
    """Keeps the current reason for waiting in a file, for whoever runs this program."""
    with STATE.lock:
        why = STATE.wait_reason
    if why != last:
        with contextlib.suppress(OSError), open(path, "w", encoding="utf-8") as h:
            h.write(why + "\n")
    return why


def watch(eg, link, files_root):
    wait_file = os.path.join(os.path.dirname(files_root), "sync-wait")
    last_wait = None
    while True:
        rev, target = read_revision(link)
        if rev and rev != STATE.revision and target:
            files = os.path.join(files_root, f"rev-{rev}")
            if os.path.exists(files):
                shutil.rmtree(files)
            copy_yaml(target, files)
            eg.stop()
            with STATE.lock:
                STATE.generation += 1
                STATE.revision = rev
                STATE.statuses = {}
                STATE.last_record = 0.0
                gen = STATE.generation
            eg.start(files, gen)
            with STATE.lock:
                STATE.eg_started = time.monotonic()
        elif (
            STATE.revision
            and STATE.synced < STATE.revision
            and ready_for(STATE.revision)
        ):
            with STATE.lock:
                STATE.synced = STATE.revision
        last_wait = note_wait(wait_file, last_wait)
        time.sleep(0.1)


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def unix_path(addr):
    return addr[len("unix:") :] if addr.startswith("unix:") else None


class Api(http.server.BaseHTTPRequestHandler):
    def _send(self, doc):
        body = json.dumps(doc, sort_keys=True).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/sync":
            with STATE.lock:
                self._send({"revision": STATE.synced})
        elif self.path == "/v1/statuses":
            with STATE.lock:
                rev = STATE.synced
                items = sorted(STATE.statuses.items())
            self._send(
                {
                    "revision": rev,
                    "resources": [
                        {"kind": k, "namespace": ns, "name": n, "status": st}
                        for (k, ns, n), st in items
                    ],
                }
            )
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


def main():
    link = os.environ["PORTREEVE_RESOURCES"]
    xds = os.environ["PORTREEVE_XDS"]
    api = os.environ["PORTREEVE_API"]
    data = os.environ["PORTREEVE_DATA"]
    binary = os.environ.get("PORTREEVE_EG_BIN") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "egref", "envoy-gateway"
    )
    home = os.path.join(data, "eg")
    os.makedirs(home, exist_ok=True)
    eg = EnvoyGateway(binary, home)
    eg.prepare()

    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=256),
        handlers=[relay_handler(eg.certs(), eg.server_name())],
        options=[
            ("grpc.max_receive_message_length", MAX_MSG),
            ("grpc.max_send_message_length", MAX_MSG),
        ],
    )
    if server.add_insecure_port(xds) == 0:
        print(f"cannot listen on {xds}", file=sys.stderr)
        return 1
    server.start()
    if unix_path(xds):
        os.chmod(unix_path(xds), 0o666)

    if unix_path(api):
        httpd = UnixHTTPServer(unix_path(api), Api)
        os.chmod(unix_path(api), 0o666)
    else:
        host, port = api.rsplit(":", 1)
        httpd = http.server.ThreadingHTTPServer((host, int(port)), Api)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def on_term(signum, frame):
        eg.stop()
        os._exit(0)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    try:
        watch(eg, link, os.path.join(home, "files"))
    finally:
        eg.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
