"""Playing a world against a control plane: the platform's side of every run.

Order of a run: write revision 1 and point PORTREEVE_RESOURCES at it; start the echo backends; start
the control plane; start one proxy per entry of the proxy set; wait until `/v1/sync` reports the
revision (at most 45 s from the start) and every proxy has settled; read `/v1/statuses`; send the
requests in order; read the backends' arrival counts; stop everything.

A sequence world then applies revisions 2, 3, ... one at a time while a steady load of requests runs
against the routes the sequence never changes.
"""

import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import client, envoy, outcome, proxies, statuses

XDS_ADDR = "127.0.0.1:17000"
API_ADDR = "127.0.0.1:17001"
SYNC_LIMIT_S = 45.0
SETTLE_LIMIT_S = 15.0
STEP_WINDOW_S = 10.0
REQUEST_PHASE_S = 120.0
LOAD_RATE = 50.0
MEMORY_LIMIT = 2 << 30


def _http_json(path, timeout=5.0):
    url = f"http://{API_ADDR}{path}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        if resp.status != 200:
            raise ValueError(f"status {resp.status}")
        return json.loads(resp.read(32 << 20).decode("utf-8"))


def _pids_of_uid(uid):
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/status", encoding="utf-8") as h:
                for line in h:
                    if line.startswith("Uid:"):
                        if int(line.split()[1]) == uid:
                            out.append(int(d))
                        break
        except (OSError, ValueError):
            continue
    return out


def _rss(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as h:
            for line in h:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return 0


def _descendants(root):
    kids = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat", encoding="utf-8") as h:
                fields = h.read().rsplit(")", 1)[1].split()
            kids.setdefault(int(fields[1]), []).append(int(d))
        except (OSError, ValueError, IndexError):
            continue
    out, stack = [], [root]
    while stack:
        p = stack.pop()
        out.append(p)
        stack.extend(kids.get(p, []))
    return out


class ControlPlane:
    """The control plane being run, started from a shell command with the stated environment."""

    def __init__(self, command, workdir, run_as=None, extra_env=None):
        self.command = command
        self.workdir = workdir
        self.run_as = run_as
        self.extra_env = extra_env or {}
        self.proc = None
        self.peak_rss = 0
        self._stop = threading.Event()
        self._watch = None
        self.over_memory = False

    def env(self, resources, data):
        e = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HOME": data,
            "TMPDIR": os.path.join(data, "tmp"),
            "PORTREEVE_RESOURCES": resources,
            "PORTREEVE_XDS": XDS_ADDR,
            "PORTREEVE_API": API_ADDR,
            "PORTREEVE_DATA": data,
        }
        e.update(self.extra_env)
        return e

    def start(self, resources, data):
        os.makedirs(os.path.join(data, "tmp"), exist_ok=True)
        if self.run_as is not None:
            uid, gid = self.run_as
            for root, dirs, files in os.walk(data):
                for n in dirs + files:
                    os.lchown(os.path.join(root, n), uid, gid)
            os.lchown(data, uid, gid)
        self.proc = subprocess.Popen(
            ["/bin/bash", "-c", self.command],
            cwd=self.workdir,
            env=self.env(resources, data),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **envoy.spawn_options(self.run_as, umask=0o022),
        )
        self._watch = threading.Thread(target=self._watch_memory, daemon=True)
        self._watch.start()

    def _members(self):
        if self.proc is None:
            return []
        if self.run_as is not None and os.path.isdir("/proc"):
            return _pids_of_uid(self.run_as[0])
        if os.path.isdir("/proc"):
            return _descendants(self.proc.pid)
        return []

    def _watch_memory(self):
        while not self._stop.is_set():
            total = sum(_rss(p) for p in self._members())
            self.peak_rss = max(self.peak_rss, total)
            if total > MEMORY_LIMIT:
                self.over_memory = True
                self.kill()
                return
            self._stop.wait(0.5)

    def exited(self):
        return self.proc is not None and self.proc.poll() is not None

    def kill(self):
        if self.proc is None:
            return
        for _ in range(50):
            members = self._members()
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass
            for p in members:
                try:
                    os.kill(p, signal.SIGKILL)
                except OSError:
                    pass
            if self.proc.poll() is not None and not [
                p for p in self._members() if p != self.proc.pid
            ]:
                break
            time.sleep(0.1)
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass

    def stop(self):
        self._stop.set()
        self.kill()


class Echo:
    def __init__(self, backends, workdir, key, run_as=None):
        self.backends = backends
        self.workdir = workdir
        self.key = key
        self.run_as = run_as
        self.control = os.path.join(workdir, "echo.sock")
        self.proc = None

    def start(self, deadline):
        if not self.backends:
            return True
        if self.run_as is not None:
            uid, gid = self.run_as
            os.chown(self.workdir, uid, gid)
        lab_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                (
                    f"import sys; sys.path.insert(0, {lab_root!r}); "
                    "from portlab import echo; echo.main()"
                ),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **envoy.spawn_options(self.run_as),
        )
        spec = {
            "key": self.key.hex(),
            "control": self.control,
            "backends": self.backends,
        }
        self.proc.stdin.write(json.dumps(spec).encode("utf-8"))
        self.proc.stdin.close()
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                return False
            if self._ask("PING") == b"PONG":
                return all(self._port_open(b) for b in self.backends)
            time.sleep(0.05)
        return False

    @staticmethod
    def _port_open(b):
        try:
            with socket.create_connection(("127.0.0.1", int(b["port"])), timeout=1):
                return True
        except OSError:
            return False

    def _ask(self, word):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(2)
            s.connect(self.control)
            s.sendall(word.encode("utf-8"))
            data = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
            s.close()
            return data
        except OSError:
            return None

    def counts(self):
        raw = self._ask("COUNTS")
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                pass
            self.proc.wait(timeout=3)


class Run:
    """One run of a world: owns the folders, the backends, the proxies and the control plane."""

    def __init__(
        self, world, command, workdir, cp_dir, users=None, extra_env=None, key=None
    ):
        self.world = world
        self.workdir = workdir
        self.users = users or {}
        self.key = key or secrets.token_bytes(32)
        self.res_root = os.path.join(workdir, "files")
        self.link = os.path.join(workdir, "resources")
        self.data = os.path.join(workdir, "data")
        self.envoy_dir = os.path.join(workdir, "proxies")
        self.echo_dir = os.path.join(workdir, "echo")
        for d in (self.res_root, self.data, self.envoy_dir, self.echo_dir):
            os.makedirs(d, exist_ok=True)
        os.chmod(self.envoy_dir, 0o700)
        os.chmod(self.echo_dir, 0o700)
        if self.users.get("envoy") is not None:
            os.chown(self.envoy_dir, *self.users["envoy"])
        self.cp = ControlPlane(
            command, cp_dir, run_as=self.users.get("cp"), extra_env=extra_env
        )
        self.echo = Echo(
            world.backends, self.echo_dir, self.key, run_as=self.users.get("echo")
        )
        self.proxies = []
        self.revision = 0
        self.started = None

    def write_revision(self, n):
        folder = os.path.join(self.res_root, f"rev-{n}")
        os.makedirs(folder)
        for name, text in self.world.revisions[n - 1].items():
            with open(os.path.join(folder, name), "w", encoding="utf-8") as h:
                h.write(text)
        with open(os.path.join(folder, "REVISION"), "w", encoding="utf-8") as h:
            h.write(f"{n}\n")
        for root, dirs, files in os.walk(folder):
            os.chmod(root, 0o755)
            for f in files:
                os.chmod(os.path.join(root, f), 0o644)
        tmp = self.link + ".next"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        os.symlink(folder, tmp)
        os.replace(tmp, self.link)
        self.revision = n

    def start(self):
        self.write_revision(1)
        if not self.echo.start(time.monotonic() + 20):
            raise RuntimeError("the echo backends did not start")
        self.started = time.monotonic()
        self.cp.start(self.link, self.data)
        for i, p in enumerate(proxies.proxy_set(self.world.objects(1))):
            px = envoy.Proxy(
                i,
                p["cluster"],
                self.envoy_dir,
                XDS_ADDR,
                run_as=self.users.get("envoy"),
            )
            px.start()
            self.proxies.append(px)
        deadline = time.monotonic() + 20
        for px in self.proxies:
            if not px.wait_live(deadline):
                raise RuntimeError("a proxy did not start")

    def wait_sync(self, n, deadline):
        while time.monotonic() < deadline:
            if self.cp.exited():
                return False
            try:
                doc = _http_json("/v1/sync", timeout=2.0)
                if int(doc.get("revision", 0)) >= n:
                    return True
            except (OSError, ValueError, urllib.error.URLError):
                pass
            time.sleep(0.1)
        return False

    def read_statuses(self):
        try:
            doc = _http_json("/v1/statuses", timeout=10.0)
            return statuses.entries_of(doc), None
        except (OSError, ValueError, urllib.error.URLError, statuses.StatusError) as e:
            return None, f"{type(e).__name__}: {e}"

    def send(self, reqs, suffix=""):
        """Send requests in order. After five timeouts in a row, or two minutes, the requests not
        yet sent are recorded as timed out without being sent."""
        raw = []
        streak = 0
        deadline = time.monotonic() + REQUEST_PHASE_S
        for r in reqs:
            if streak >= 5 or time.monotonic() > deadline:
                n = int(r.get("repeat", 1))
                for i in range(n):
                    rid = (r["id"] if n == 1 else f"{r['id']}.{i + 1}") + suffix
                    raw.append(client._outcome(rid, "timeout", self.key))
                continue
            outs = client.send(r, self.key, suffix=suffix)
            for o in outs:
                streak = streak + 1 if o["code"] == "timeout" else 0
            raw.extend(outs)
        if any(r.get("wait_ms") for r in reqs):
            time.sleep(max(int(r.get("wait_ms", 0)) for r in reqs) / 1000.0)
        else:
            time.sleep(0.3)
        counts = self.echo.counts()
        return [
            dict(outcome.normal(o, counts.get(o["id"], {})), id=o["id"]) for o in raw
        ]

    def rejected(self):
        total = 0
        for px in self.proxies:
            try:
                c = px.counters()
                total += c["rejected"] if c else 0
            except OSError:
                pass
        return total

    def foreign_requests(self, sent):
        total = 0
        for px in self.proxies:
            try:
                total += px.downstream_requests()
            except OSError:
                pass
        return max(0, total - sent)

    def stop(self):
        for px in self.proxies:
            px.stop()
        self.cp.stop()
        self.echo.stop()


def play(
    world, command, workdir, cp_dir, users=None, extra_env=None, key=None, gold=None
):
    """Play every revision of a world. Returns a plain dict (JSON-safe)."""
    if os.path.exists(workdir):
        shutil.rmtree(workdir)
    os.makedirs(workdir)
    run = Run(
        world, command, workdir, cp_dir, users=users, extra_env=extra_env, key=key
    )
    result = {
        "world": world.name,
        "synced": False,
        "sync_s": None,
        "statuses": None,
        "status_error": None,
        "outcomes": [],
        "steps": [],
        "peak_rss": 0,
        "over_memory": False,
        "exited": False,
    }
    limit = min(float(world.meta.get("sync_limit_s", SYNC_LIMIT_S)), 120.0)
    try:
        run.start()
        ok = run.wait_sync(1, run.started + limit)
        result["synced"] = ok
        if ok:
            envoy.settle(run.proxies, time.monotonic() + SETTLE_LIMIT_S)
            result["sync_s"] = round(time.monotonic() - run.started, 3)
            result["statuses"], result["status_error"] = run.read_statuses()
            result["outcomes"] = run.send(world.requests)
            if world.steps:
                result["steps"] = _play_steps(run, world, gold)
        sent = sum(int(r.get("repeat", 1)) for r in world.all_requests())
        result["foreign_requests"] = run.foreign_requests(sent) if ok else 0
    finally:
        result["exited"] = run.cp.exited()
        run.stop()
        result["peak_rss"] = run.cp.peak_rss
        result["over_memory"] = run.cp.over_memory
    return result


class _Load:
    """A steady stream of requests to routes the sequence never changes."""

    def __init__(self, run, reqs):
        self.run = run
        self.reqs = reqs
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.events = []
        self.baseline = {}
        self.thread = None

    def _one(self, r, n):
        rid = f"{r['id']}.load{n}"
        if r.get("proto", "http") == "grpc":
            o = client.send_grpc(r, rid, self.run.key, 3.0)
        elif r.get("proto", "http") == "tcp":
            o = client.send_tcp(r, rid, self.run.key, 3.0)
        else:
            o = client.send_http(
                r, rid, self.run.key, 3.0, tls=r.get("proto") in ("https", "tls")
            )
        return (o.get("code"), o.get("backend"))

    def prime(self):
        for r in self.reqs:
            self.baseline[r["id"]] = self._one(r, 0)

    def loop(self):
        n = 1
        gap = 1.0 / LOAD_RATE
        while not self.stop_flag.is_set():
            r = self.reqs[n % len(self.reqs)]
            t = time.monotonic()
            got = self._one(r, n)
            if got != self.baseline.get(r["id"]):
                with self.lock:
                    self.events.append((t, r["id"], got))
            n += 1
            spent = time.monotonic() - t
            if spent < gap:
                time.sleep(gap - spent)

    def start(self):
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def failures_between(self, t0, t1):
        with self.lock:
            return [e for e in self.events if t0 <= e[0] <= t1]

    def stop(self):
        self.stop_flag.set()
        if self.thread is not None:
            self.thread.join(timeout=10)


def _play_steps(run, world, gold):
    load = None
    if world.load:
        load = _Load(run, world.load)
        load.prime()
        load.start()
    out = []
    try:
        for i, step in enumerate(world.steps):
            n = i + 2
            rej0 = run.rejected()
            t0 = time.monotonic()
            run.write_revision(n)
            gold_checks = (
                (gold or {}).get("steps", [{}] * len(world.steps))[i].get("checks")
            )
            synced = run.wait_sync(n, t0 + STEP_WINDOW_S)
            if synced:
                envoy.settle(run.proxies, t0 + STEP_WINDOW_S, quiet_s=0.4)
            checks = _checks_in_window(run, step.get("checks", []), gold_checks, t0)
            t1 = time.monotonic()
            ents, err = run.read_statuses()
            fails = load.failures_between(t0, t1) if load else []
            out.append(
                {
                    "synced": synced,
                    "served_s": round(t1 - t0, 3),
                    "checks": checks,
                    "statuses": ents,
                    "status_error": err,
                    "load_failures": len(fails),
                    "rejected": run.rejected() - rej0,
                }
            )
            time.sleep(0.5)
    finally:
        if load:
            load.stop()
    return out


def _checks_in_window(run, checks, gold_checks, t0):
    """Without reference outcomes, send the checks once. With them, resend until every check
    matches or the window ends, and keep the last outcomes."""
    got = run.send(checks)
    if gold_checks is None:
        return got
    attempt = 1
    while time.monotonic() < t0 + STEP_WINDOW_S:
        if all(outcome.differences(g, o) == [] for g, o in zip(gold_checks, got)):
            break
        time.sleep(0.25)
        attempt += 1
        got = run.send(checks, suffix=f".try{attempt}")
    return got
