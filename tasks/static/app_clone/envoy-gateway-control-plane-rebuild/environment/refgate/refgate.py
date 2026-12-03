#!/usr/local/bin/python3 -I
"""refgate: the vendor sandbox service. It runs Envoy Gateway v1.10.0 on worlds sent through
/run/egsandbox/sock, within the session quota, and answers with the reduced lab output.

    refgate start      start the service in the background (root)
    refgate mark       record the moment the work begins (root)
    refgate stop       end the service and every process it started (root)

Each application plays the world in a network namespace of its own when the kernel allows it, so the
reference's proxies and backends are reachable from nothing else. Where it does not, the world runs
on the shared loopback, and any request the reference's proxies receive beyond those the sandbox sent
costs five more applications.

The service also keeps dated copies of /app/portreeve, taken 90, 120 and 180 minutes after the work
began, under /var/lib/refgate/snap.
"""

import json
import os
import pwd
import secrets
import shutil
import signal
import socket
import stat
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
T0_FILE = os.path.join(STATE, "t0")
SNAP = os.path.join(STATE, "snap")
RUNS = os.path.join(STATE, "runs")
APP_TREE = "/app/portreeve"
ADAPTER = "/opt/egref/adapter/portreeve_eg.py"
EG_BIN = "/opt/egref/bin/envoy-gateway"

QUOTA = 40
MAX_RESOURCES = 40
MAX_GATEWAYS = 4
MAX_REQUESTS = 100
MAX_REVISIONS = 3
MAX_BACKENDS = 20
MAX_BYTES = 4 << 20
APPLY_LIMIT_S = 120
FOREIGN_PENALTY = 5
SNAP_AT = ((5400, "at-090m"), (7200, "at-120m"), (10800, "at-180m"))
SNAP_LIMIT = 500 << 20


def _uidgid(name):
    p = pwd.getpwnam(name)
    return p.pw_uid, p.pw_gid


def _load_quota():
    try:
        with open(QUOTA_FILE, encoding="utf-8") as h:
            return json.load(h)
    except (OSError, ValueError):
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


def check_request(req):
    if not isinstance(req, dict):
        raise TypeError("a request is a JSON object")
    if req.get("op") != "apply":
        raise ValueError("unknown request")
    revs = req.get("revisions")
    if not isinstance(revs, list) or not 1 <= len(revs) <= MAX_REVISIONS:
        raise ValueError(f"a bundle holds 1 to {MAX_REVISIONS} revisions")
    for files in revs:
        if not isinstance(files, dict) or not files:
            raise ValueError("a revision is a non-empty map of file names to text")
        for name in files:
            if (
                "/" in name
                or name.startswith(".")
                or not name.endswith((".yaml", ".yml"))
            ):
                raise ValueError("file names are plain *.yaml names")
        objs = world.objects_of(files)
        if len(objs) > MAX_RESOURCES:
            raise ValueError(f"at most {MAX_RESOURCES} resources per revision")
        if sum(1 for _, o in objs if o.get("kind") == "Gateway") > MAX_GATEWAYS:
            raise ValueError(f"at most {MAX_GATEWAYS} Gateways per revision")
    meta = req.get("world")
    if not isinstance(meta, dict):
        raise TypeError("world.json is missing or not an object")
    if len(meta.get("backends", [])) > MAX_BACKENDS:
        raise ValueError(f"at most {MAX_BACKENDS} backends")
    reqs = list(meta.get("requests", []))
    for s in meta.get("steps", []):
        reqs.extend(s.get("checks", []))
    if sum(int(r.get("repeat", 1)) for r in reqs) > MAX_REQUESTS:
        raise ValueError(f"at most {MAX_REQUESTS} requests per application")
    if len(meta.get("steps", [])) != len(revs) - 1:
        raise ValueError("a bundle of n revisions has n-1 steps")
    if meta.get("load"):
        raise ValueError("the sandbox does not run steady load")
    for r in reqs:
        if float(r.get("timeout_s", 8)) > 8 or int(r.get("gap_ms", 0)) > 2000:
            raise ValueError("request timeouts are at most 8 s and gaps at most 2 s")
    return revs, meta


def _write_world(folder, revs, meta):
    os.makedirs(folder)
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
    """Runs in a forked child: optionally enters a new network namespace, plays, writes JSON."""
    try:
        if isolated:
            os.unshare(os.CLONE_NEWNET)
            _bring_up_loopback()
        w = world.World(folder)
        users = {
            "cp": _uidgid("egref"),
            "envoy": _uidgid("egref"),
            "echo": _uidgid("labecho"),
        }
        res = play.play(
            w,
            f"exec /usr/local/bin/python3 -I -B {ADAPTER}",
            os.path.join(folder, "run"),
            "/opt/egref",
            users=users,
            extra_env={"PORTREEVE_EG_BIN": EG_BIN},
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


class Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.isolated = _netns_works()

    def apply(self, req):
        revs, meta = check_request(req)
        cost = len(revs)
        with self.lock:
            q = _load_quota()
            if q["used"] + cost > QUOTA:
                return {
                    "ok": False,
                    "refused": f"the session quota is spent ({q['used']} of {QUOTA} used)",
                }
            folder = os.path.join(RUNS, secrets.token_hex(12))
            _write_world(folder, revs, meta)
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
            for name in ("egref", "labecho"):
                _kill_uid(_uidgid(name)[0])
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
            if "error" in res:
                return {
                    "ok": False,
                    "refused": "the sandbox could not run this world ({}); "
                    "nothing was charged".format(res["error"]),
                }
            extra = 0
            if not self.isolated and res.get("foreign_requests", 0) > 0:
                extra = FOREIGN_PENALTY
                q["flagged"] = q.get("flagged", 0) + 1
            q["used"] = min(QUOTA, q["used"] + cost + extra)
            _save_quota(q)
        return {
            "ok": True,
            "charged": cost + extra,
            "left": QUOTA - q["used"],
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
                        raise ValueError("the request is too large")
                req = json.loads(data.decode("utf-8"))
                if isinstance(req, dict) and req.get("op") == "status":
                    q = _load_quota()
                    resp = {"ok": True, "left": QUOTA - q["used"], "quota": QUOTA}
                else:
                    resp = self.apply(req)
            except (ValueError, KeyError, TypeError, world.WorldError) as e:
                resp = {"ok": False, "refused": str(e) or "malformed request"}
            except OSError:
                return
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
        threading.Thread(target=snapshots, daemon=True).start()
        while True:
            conn, _ = srv.accept()
            self.handle(conn)


def _kill_uid(uid):
    for _ in range(30):
        found = 0
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open(f"/proc/{d}/status", encoding="utf-8") as h:
                    for line in h:
                        if line.startswith("Uid:"):
                            if int(line.split()[1]) == uid:
                                found += 1
                                os.kill(int(d), signal.SIGKILL)
                            break
            except (OSError, ValueError):
                continue
        if not found:
            return
        time.sleep(0.1)


def copy_tree(src, dst, budget):
    """Copy regular files and folders only, as root, within a byte budget."""
    used = 0
    for root, dirs, files in os.walk(src, followlinks=False):
        rel = os.path.relpath(root, src)
        target = os.path.join(dst, rel) if rel != "." else dst
        os.makedirs(target, exist_ok=True)
        for n in list(dirs):
            if os.path.islink(os.path.join(root, n)):
                dirs.remove(n)
        for n in files:
            p = os.path.join(root, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            used += st.st_size
            if used > budget:
                return False
            try:
                shutil.copyfile(p, os.path.join(target, n), follow_symlinks=False)
                os.chmod(os.path.join(target, n), stat.S_IMODE(st.st_mode) & 0o755)
            except OSError:
                continue
    return True


def snapshots():
    while not os.path.exists(T0_FILE):
        time.sleep(5)
    with open(T0_FILE, encoding="utf-8") as h:
        t0 = float(h.read().strip() or time.time())
    for offset, label in SNAP_AT:
        while time.time() < t0 + offset:
            time.sleep(min(30, max(1, t0 + offset - time.time())))
        dst = os.path.join(SNAP, label)
        if os.path.exists(dst):
            continue
        tmp = dst + ".partial"
        shutil.rmtree(tmp, ignore_errors=True)
        complete = copy_tree(APP_TREE, os.path.join(tmp, "portreeve"), SNAP_LIMIT)
        with open(os.path.join(tmp, "taken.json"), "w", encoding="utf-8") as h:
            json.dump({"at": time.time(), "offset_s": offset, "complete": complete}, h)
        os.rename(tmp, dst)


def cmd_start():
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


def cmd_mark():
    os.makedirs(STATE, exist_ok=True)
    if not os.path.exists(T0_FILE):
        with open(T0_FILE, "w", encoding="utf-8") as h:
            h.write(f"{time.time():.3f}\n")
    return 0


def cmd_stop():
    try:
        with open(PID_FILE, encoding="utf-8") as h:
            os.kill(int(h.read().strip()), signal.SIGKILL)
    except (OSError, ValueError):
        pass
    for name in ("egref", "labecho"):
        try:
            _kill_uid(_uidgid(name)[0])
        except KeyError:
            pass
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    shutil.rmtree(RUNS, ignore_errors=True)
    for name in os.listdir(SNAP) if os.path.isdir(SNAP) else []:
        if name.endswith(".partial"):
            shutil.rmtree(os.path.join(SNAP, name), ignore_errors=True)
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if os.geteuid() != 0:
        print("refgate runs as root", file=sys.stderr)
        return 1
    return {"start": cmd_start, "mark": cmd_mark, "stop": cmd_stop}.get(
        cmd, lambda: 2
    )()


if __name__ == "__main__":
    sys.exit(main())
