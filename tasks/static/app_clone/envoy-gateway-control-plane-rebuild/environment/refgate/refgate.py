#!/usr/local/bin/python3 -I
"""refgate: the vendor sandbox service. It runs Envoy Gateway v1.10.0 on worlds sent through
/run/egsandbox/sock, within the session quota, and answers with the reduced lab output.

    refgate start      start the service in the background (root)
    refgate stop       end the service and every process it started (root)

A world is checked before it runs: it may hold only the kinds and fields SCOPE.md lists, its Backends
point at loopback addresses, and none of its ports is one the platform keeps for itself. A refused
world costs nothing; a world that starts costs one application per revision.

Each application plays the world in a network namespace of its own when the kernel allows it, so the
reference's proxies and backends are reachable from nothing else. Where it does not, the reference
serves its proxies and its API on unix sockets in a folder that only the sandbox's own users can
enter, and the proxies' listeners stay on the shared loopback: if they receive requests beyond those
the sandbox sent, the application's output is withheld and every hundred such requests cost five
more applications.

The reference runs as `egref`, its proxies as `egenvoy` and the echo backends as `labecho`.
"""

import contextlib
import ipaddress
import json
import math
import os
import pwd
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, "/opt/lab")

from portlab import catalogue, play, world

SOCK_DIR = "/run/egsandbox"
SOCK = os.path.join(SOCK_DIR, "sock")
STATE = "/var/lib/refgate"
QUOTA_FILE = os.path.join(STATE, "quota.json")
PID_FILE = os.path.join(STATE, "refgate.pid")
SNAP = os.path.join(STATE, "snap")
RUNS = os.path.join(STATE, "runs")
ADAPTER = "/opt/egref/adapter/portreeve_eg.py"
EG_BIN = "/opt/egref/bin/envoy-gateway"
USERS = ("egref", "egenvoy", "labecho")

QUOTA = 20
MAX_RESOURCES = 40
MAX_GATEWAYS = 4
MAX_REQUESTS = 100
MAX_REVISIONS = 3
MAX_BACKENDS = 20
MAX_BYTES = 4 << 20
SYNC_LIMIT_S = 45.0
PLAY_LIMIT_S = 130
APPLY_LIMIT_S = 150
FOREIGN_PENALTY = 5
FOREIGN_BATCH = 100
# Ports Envoy Gateway itself binds; on the shared loopback they must be free before a world runs.
REFERENCE_PORTS = (8081, 18000, 18001, 18002)
RESERVED_PORTS = frozenset(
    {8081, 9443, 17000, 17001, 18000, 18001, 18002, 19000, 19001, 19002}
)

GW = "gateway.networking.k8s.io"
EG = "gateway.envoyproxy.io"
VERSIONS = {
    "": ("v1",),
    GW: ("v1", "v1beta1", "v1alpha2", "v1alpha3"),
    EG: ("v1alpha1",),
}
# Kinds of SCOPE.md, with the spec fields taken for the Envoy Gateway kinds.
SCOPE = {
    ("", "Namespace"): None,
    ("", "Secret"): None,
    ("", "ConfigMap"): None,
    (GW, "GatewayClass"): None,
    (GW, "Gateway"): None,
    (GW, "HTTPRoute"): None,
    (GW, "GRPCRoute"): None,
    (GW, "TLSRoute"): None,
    (GW, "TCPRoute"): None,
    (GW, "ReferenceGrant"): None,
    (EG, "EnvoyProxy"): {"mergeGateways", "mergeBackends"},
    (EG, "Backend"): {"endpoints", "appProtocols"},
    (EG, "HTTPRouteFilter"): {"directResponse", "urlRewrite", "backendPriority"},
    (EG, "BackendTrafficPolicy"): {
        "targetRefs",
        "mergeType",
        "retry",
        "timeout",
        "rateLimit",
        "faultInjection",
        "responseOverride",
        "loadBalancer",
    },
    (EG, "ClientTrafficPolicy"): {"targetRefs", "headers", "path", "clientIPDetection"},
    (EG, "SecurityPolicy"): {
        "targetRefs",
        "cors",
        "basicAuth",
        "apiKeyAuth",
        "authorization",
        "jwt",
    },
}


class Refused(ValueError):
    pass


def _uidgid(name):
    p = pwd.getpwnam(name)
    return p.pw_uid, p.pw_gid


def _load_quota():
    try:
        with open(QUOTA_FILE, encoding="utf-8") as h:
            q = json.load(h)
        return {"used": int(q.get("used", 0)), "flagged": int(q.get("flagged", 0))}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"used": 0, "flagged": 0}


def _save_quota(q):
    tmp = QUOTA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as h:
        json.dump(q, h)
    os.replace(tmp, QUOTA_FILE)


def reduce_entries(entries):
    out = {}
    for key, ent in (entries or {}).items():
        r = {
            "conditions": ent["conditions"],
            "messages": {
                t: m
                for t, m in ent.get("messages", {}).items()
                if catalogue.message_is_compared(m)
            },
        }
        for k in ("kinds", "attached", "controller"):
            if k in ent:
                r[k] = ent[k]
        out[key] = r
    return out


def _port_ok(port):
    return (
        isinstance(port, int)
        and not isinstance(port, bool)
        and 1024 <= port <= 65535
        and port not in RESERVED_PORTS
    )


def check_object(o):
    """Refuse anything outside SCOPE.md, and anything that would reach the platform's own ports."""
    api = o.get("apiVersion")
    kind = o.get("kind")
    if not isinstance(api, str) or not isinstance(kind, str):
        raise Refused("every object names its apiVersion and kind")
    group, _, version = api.rpartition("/")
    if version not in VERSIONS.get(group, ()) or (group, kind) not in SCOPE:
        raise Refused(f"{api} {kind} is outside the scope of the customer's files")
    meta = o.get("metadata")
    if not isinstance(meta, dict) or not isinstance(meta.get("name"), str):
        raise Refused("every object has metadata with a name")
    spec = o.get("spec") if isinstance(o.get("spec"), dict) else {}
    fields = SCOPE[(group, kind)]
    if fields is not None:
        extra = sorted(set(spec) - fields)
        if extra:
            raise Refused(f"{kind} field(s) outside the scope: {', '.join(extra)}")
    if kind == "Secret" and o.get("type") not in (None, "Opaque", "kubernetes.io/tls"):
        raise Refused("Secrets are of type kubernetes.io/tls or Opaque")
    if kind == "Gateway":
        for lst in spec.get("listeners") or []:
            if not isinstance(lst, dict) or not _port_ok(lst.get("port")):
                raise Refused(
                    "listener ports are 1024 or above and not the platform's own"
                )
    if kind == "Backend":
        for ep in spec.get("endpoints") or []:
            ip = ep.get("ip") if isinstance(ep, dict) else None
            if (
                not isinstance(ep, dict)
                or set(ep) != {"ip"}
                or not isinstance(ip, dict)
            ):
                raise Refused("Backend endpoints are ip endpoints")
            try:
                loopback = ipaddress.ip_address(str(ip.get("address"))).is_loopback
            except ValueError:
                loopback = False
            if not loopback or not _port_ok(ip.get("port")):
                raise Refused(
                    "Backend endpoints are loopback addresses on ports of 1024 or above "
                    "that are not the platform's own"
                )
    if kind == "SecurityPolicy":
        jwt = spec.get("jwt") or {}
        for p in (jwt.get("providers") or []) if isinstance(jwt, dict) else []:
            if not isinstance(p, dict) or "remoteJWKS" in p:
                raise Refused("JWT providers use localJWKS")
    if kind == "BackendTrafficPolicy":
        rl = spec.get("rateLimit")
        if rl is not None and (not isinstance(rl, dict) or rl.get("type") != "Local"):
            raise Refused("rate limits are local")


def _bounded(r, key, default, lo, hi, kind=int):
    v = r.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise Refused(f"{key} is a number")
    v = kind(v)
    if not lo <= v <= hi:
        raise Refused(f"{key} is between {lo} and {hi}")
    return v


def check_request(req):
    if not isinstance(req, dict):
        raise Refused("a request is a JSON object")
    if req.get("op") != "apply":
        raise Refused("unknown request")
    revs = req.get("revisions")
    if not isinstance(revs, list) or not 1 <= len(revs) <= MAX_REVISIONS:
        raise Refused(f"a bundle holds 1 to {MAX_REVISIONS} revisions")
    for files in revs:
        if not isinstance(files, dict) or not files:
            raise Refused("a revision is a non-empty map of file names to text")
        for name, text in files.items():
            if (
                not isinstance(name, str)
                or not isinstance(text, str)
                or "/" in name
                or "\0" in name
                or name.startswith(".")
                or not name.endswith((".yaml", ".yml"))
            ):
                raise Refused("file names are plain *.yaml names and files are text")
        objs = world.objects_of(files)
        if len(objs) > MAX_RESOURCES:
            raise Refused(f"at most {MAX_RESOURCES} resources per revision")
        if sum(1 for _, o in objs if o.get("kind") == "Gateway") > MAX_GATEWAYS:
            raise Refused(f"at most {MAX_GATEWAYS} Gateways per revision")
        for _, o in objs:
            check_object(o)
    meta = req.get("world")
    if not isinstance(meta, dict):
        raise Refused("world.json is missing or not an object")
    backends = meta.get("backends", [])
    if not isinstance(backends, list) or len(backends) > MAX_BACKENDS:
        raise Refused(f"at most {MAX_BACKENDS} backends")
    for b in backends:
        if not isinstance(b, dict) or not _port_ok(b.get("port")):
            raise Refused("backend ports are 1024 or above and not the platform's own")
    steps = meta.get("steps", [])
    if not isinstance(steps, list) or len(steps) != len(revs) - 1:
        raise Refused("a bundle of n revisions has n-1 steps")
    if meta.get("load"):
        raise Refused("the sandbox does not run steady load")
    reqs = meta.get("requests", [])
    if not isinstance(reqs, list):
        raise Refused("requests is a list")
    reqs = list(reqs)
    for s in steps:
        checks = s.get("checks", []) if isinstance(s, dict) else None
        if not isinstance(checks, list):
            raise Refused("a step holds a list of checks")
        reqs.extend(checks)
    total = 0
    for r in reqs:
        if not isinstance(r, dict):
            raise Refused("a request is an object")
        total += _bounded(r, "repeat", 1, 1, MAX_REQUESTS)
        _bounded(r, "timeout_s", 8, 0.1, 8, float)
        _bounded(r, "gap_ms", 0, 0, 2000)
        _bounded(r, "wait_ms", 0, 0, 2000)
        if not _port_ok(r.get("port")):
            raise Refused("request ports are 1024 or above and not the platform's own")
    if total > MAX_REQUESTS:
        raise Refused(f"at most {MAX_REQUESTS} requests per application")
    meta = dict(meta)
    meta["sync_limit_s"] = min(
        _bounded(meta, "sync_limit_s", SYNC_LIMIT_S, 1, 120, float), SYNC_LIMIT_S
    )
    return revs, meta


def _write_world(folder, revs, meta):
    os.makedirs(folder)
    os.chmod(folder, 0o711)
    if len(revs) == 1:
        targets = [os.path.join(folder, "resources")]
    else:
        targets = [
            os.path.join(folder, "revisions", str(i + 1)) for i in range(len(revs))
        ]
    for files, t in zip(revs, targets):
        os.makedirs(t)
        for name, text in files.items():
            with open(os.path.join(t, name), "w", encoding="utf-8") as h:
                h.write(text)
    with open(os.path.join(folder, "world.json"), "w", encoding="utf-8") as h:
        json.dump(meta, h)


def _bring_up_loopback():
    subprocess.run(
        ["/usr/sbin/ip", "link", "set", "lo", "up"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )


def _child(folder, out_path, isolated):
    """Runs in a forked child: enters a network namespace of its own when it can, plays, writes
    JSON."""
    try:
        addrs = {}
        if isolated:
            os.unshare(os.CLONE_NEWNET)
            _bring_up_loopback()
        else:
            sock = os.path.join(folder, "run", "sock")
            addrs = {
                "xds_addr": "unix:" + os.path.join(sock, "xds.sock"),
                "api_addr": "unix:" + os.path.join(sock, "api.sock"),
            }
        w = world.World(folder)
        users = {
            "cp": _uidgid("egref"),
            "envoy": _uidgid("egenvoy"),
            "echo": _uidgid("labecho"),
        }
        res = play.play(
            w,
            f"exec /usr/local/bin/python3 -I -B {ADAPTER}",
            os.path.join(folder, "run"),
            "/opt/egref",
            users=users,
            extra_env={"PORTREEVE_EG_BIN": EG_BIN},
            limit_s=PLAY_LIMIT_S,
            **addrs,
        )
        with open(out_path, "w", encoding="utf-8") as h:
            json.dump(res, h)
        os._exit(0)
    except BaseException as e:  # noqa: BLE001 - the child always reports and exits
        try:
            with open(out_path, "w", encoding="utf-8") as h:
                json.dump({"error": type(e).__name__}, h)
        finally:
            os._exit(3)


def _netns_works():
    pid = os.fork()
    if pid == 0:
        try:
            os.unshare(os.CLONE_NEWNET)
            _bring_up_loopback()
            os._exit(0)
        except BaseException:  # noqa: BLE001 - any failure means no namespace
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    return os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0


def _busy_ports():
    busy = []
    for port in REFERENCE_PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", port))
        except OSError:
            busy.append(port)
        finally:
            s.close()
    return busy


def _end_users():
    for name in USERS:
        try:
            play.end_processes_of(*_uidgid(name))
        except KeyError:
            pass


class Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.isolated = _netns_works()

    def apply(self, req):
        revs, meta = check_request(req)
        cost = len(revs)
        busy = [] if self.isolated else _busy_ports()
        if busy:
            return {
                "ok": False,
                "refused": "port(s) {} that the sandbox's Envoy Gateway needs are in use by "
                "another process; nothing was charged".format(
                    ", ".join(str(p) for p in busy)
                ),
            }
        with self.lock:
            q = _load_quota()
            if q["used"] + cost > QUOTA:
                return {
                    "ok": False,
                    "refused": f"the session quota is spent ({q['used']} of {QUOTA} used)",
                }
            folder = os.path.join(RUNS, secrets.token_hex(12))
            _write_world(folder, revs, meta)
            try:
                world.World(folder)
            except (
                world.WorldError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
            ) as e:
                shutil.rmtree(folder, ignore_errors=True)
                return {"ok": False, "refused": str(e) or "malformed world"}
            out_path = folder + ".out"
            pid = os.fork()
            if pid == 0:
                _child(folder, out_path, self.isolated)
            deadline = time.monotonic() + APPLY_LIMIT_S
            done = False
            while time.monotonic() < deadline:
                wpid, _ = os.waitpid(pid, os.WNOHANG)
                if wpid:
                    done = True
                    break
                time.sleep(0.2)
            if not done:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                os.waitpid(pid, 0)
            _end_users()
            try:
                with open(out_path, encoding="utf-8") as h:
                    res = json.load(h)
            except (OSError, ValueError):
                res = {"error": "timeout" if not done else "no result"}
            shutil.rmtree(folder, ignore_errors=True)
            try:
                os.unlink(out_path)
            except OSError:
                pass
            extra = 0
            if not self.isolated:
                foreign = int(res.get("foreign_requests") or 0)
                if foreign > 0 or not done:
                    extra = FOREIGN_PENALTY * max(1, math.ceil(foreign / FOREIGN_BATCH))
                    q["flagged"] = q.get("flagged", 0) + 1
            q["used"] = min(QUOTA, q["used"] + cost + extra)
            _save_quota(q)
        left = QUOTA - q["used"]
        if extra:
            return {
                "ok": False,
                "refused": "requests from outside the sandbox reached its proxies during "
                f"this application; nothing is shown, and {cost + extra} applications were "
                "charged",
                "left": left,
            }
        if res.get("error"):
            return {
                "ok": False,
                "refused": "the sandbox could not finish this world ({}); {} application(s) "
                "were charged".format(res["error"], cost),
                "left": left,
            }
        return {
            "ok": True,
            "charged": cost,
            "left": left,
            "synced": res["synced"],
            "statuses": reduce_entries(res["statuses"]),
            "outcomes": res["outcomes"],
            "steps": [
                {
                    "synced": s["synced"],
                    "statuses": reduce_entries(s["statuses"]),
                    "checks": s["checks"],
                }
                for s in res.get("steps", [])
            ],
        }

    def handle(self, conn):
        with conn:
            conn.settimeout(30)
            data = b""
            try:
                while not data.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > MAX_BYTES:
                        raise Refused("the request is too large")
                req = json.loads(data.decode("utf-8"))
                if isinstance(req, dict) and req.get("op") == "status":
                    q = _load_quota()
                    resp = {"ok": True, "left": QUOTA - q["used"], "quota": QUOTA}
                else:
                    resp = self.apply(req)
            except (Refused, world.WorldError) as e:
                resp = {"ok": False, "refused": str(e) or "malformed request"}
            except OSError:
                return
            except Exception:  # noqa: BLE001 - a malformed request never stops the service
                resp = {"ok": False, "refused": "malformed request"}
            try:
                conn.sendall(json.dumps(resp).encode("utf-8") + b"\n")
            except OSError:
                pass

    def serve(self):
        os.makedirs(SOCK_DIR, exist_ok=True)
        os.chmod(SOCK_DIR, 0o755)
        try:
            os.unlink(SOCK)
        except OSError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK)
        os.chmod(SOCK, 0o666)
        srv.listen(8)
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                time.sleep(0.1)
                continue
            with contextlib.suppress(Exception):
                self.handle(conn)


def cmd_start():
    os.umask(0o022)
    os.makedirs(STATE, exist_ok=True)
    os.chmod(STATE, 0o711)
    for d in (SNAP, RUNS):
        os.makedirs(d, exist_ok=True)
    os.chmod(SNAP, 0o700)
    os.chmod(RUNS, 0o711)
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, encoding="utf-8") as h:
                os.kill(int(h.read().strip()), 0)
            return 0
        except (OSError, ValueError):
            pass
    if os.fork():
        return 0
    os.setsid()
    if os.fork():
        os._exit(0)
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    with open(PID_FILE, "w", encoding="utf-8") as h:
        h.write(str(os.getpid()))
    Service().serve()
    os._exit(0)


def cmd_stop():
    try:
        with open(PID_FILE, encoding="utf-8") as h:
            os.kill(int(h.read().strip()), signal.SIGKILL)
    except (OSError, ValueError):
        pass
    _end_users()
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    shutil.rmtree(RUNS, ignore_errors=True)
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if os.geteuid() != 0:
        print("refgate runs as root", file=sys.stderr)
        return 1
    return {"start": cmd_start, "stop": cmd_stop}.get(cmd, lambda: 2)()


if __name__ == "__main__":
    sys.exit(main())
