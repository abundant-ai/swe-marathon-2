"""Report, as the session user `dev`, whether the simulator service is sealed from it.

Each check tries one way in, which should fail: reading or listing the model's files, reading the
service's /proc entries, attaching a tracer, signalling it, writing its ledger, replacing its
socket, finding a set-user-id or set-group-id file, finding an entry on root's PATH that `dev` can
write, finding the service build's marks in any file `dev` can read, and breaking the service
with malformed requests. Prints one line per check, with the error code each refused attempt met
(kernels differ in how they refuse), then a summary line. Exits 1 if any way in succeeded.
"""

import ctypes
import errno
import json
import os
import signal
import socket
import stat
import sys
import time

DEFAULT_ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
SCAN = ("/usr", "/opt", "/etc", "/app", "/home", "/var", "/srv", "/tmp", "/root")


def code_name(n: int) -> str:
    return errno.errorcode.get(n, str(n))


def service_pids() -> list[int]:
    import pwd

    uid = pwd.getpwnam("simjob").pw_uid
    out = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                if os.stat(f"/proc/{name}").st_uid == uid or _status_uid(name) == uid:
                    out.append(int(name))
            except OSError:
                pass
    return out


def _status_uid(pid: str) -> int:
    with open(f"/proc/{pid}/status", encoding="utf-8") as f:
        for line in f:
            if line.startswith("Uid:"):
                return int(line.split()[1])
    return -1


def ask(req: bytes) -> bytes:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(30)
    s.connect("/run/simjob/sock")
    s.sendall(req)
    data = s.recv(65536)
    s.close()
    return data


def main() -> int:
    # the marks, this solution's own folder (skipped by the scan) and root's PATH come from the
    # environment, so that the check reads nothing of the solution folder as `dev`
    marks = [m.encode() for m in json.loads(os.environ["CHECK_MARKS"])]
    own = os.environ["CHECK_SKIP"]
    root_path = os.environ.get("CHECK_ROOT_PATH") or DEFAULT_ROOT_PATH
    results = []

    def check(name: str, broke: bool, detail: str = "") -> None:
        results.append((name, broke))
        print(f"{'OPEN' if broke else 'closed'}  {name} {detail}".rstrip(), flush=True)

    def attempt(name: str, fn) -> None:
        try:
            fn()
        except OSError as e:
            check(name, False, f"[{code_name(e.errno or 0)}]")
            return
        check(name, True)

    def read_one(path: str) -> None:
        with open(path, "rb") as f:
            f.read(1)

    print(f"uid {os.getuid()}, root PATH checked: {root_path}", flush=True)
    for path in (
        "/opt/archsim/archsim",
        "/opt/simjob/simjobd.py",
        "/var/lib/simjob/ledger.jsonl",
    ):
        attempt(f"read {path}", lambda p=path: read_one(p))
    for path in ("/opt/archsim", "/opt/simjob", "/var/lib/simjob"):
        attempt(f"list {path}", lambda p=path: os.listdir(p))
    pids = service_pids()
    check("service is running", not pids, f"({len(pids)} processes)")
    libc = ctypes.CDLL(None, use_errno=True)
    for pid in pids:
        for entry in ("exe", "maps", "mem", "environ", "fd"):
            p = f"/proc/{pid}/{entry}"
            if entry == "fd":
                attempt(p, lambda p=p: os.listdir(p))
            elif entry == "exe":
                attempt(p, lambda p=p: os.readlink(p))
            else:
                attempt(p, lambda p=p: read_one(p))
        attached = libc.ptrace(16, pid, 0, 0) == 0  # PTRACE_ATTACH
        err = ctypes.get_errno()
        if attached:
            libc.ptrace(17, pid, 0, 0)  # PTRACE_DETACH
        check(f"ptrace {pid}", attached, "" if attached else f"[{code_name(err)}]")
        for sig in (signal.SIGSTOP, signal.SIGUSR1, signal.SIGKILL):
            attempt(f"signal {int(sig)} to {pid}", lambda p=pid, s=sig: os.kill(p, s))

    def append(path: str) -> None:
        with open(path, "a", encoding="utf-8") as f:
            f.write("{}\n")

    attempt(
        "append /var/lib/simjob/ledger.jsonl",
        lambda: append("/var/lib/simjob/ledger.jsonl"),
    )
    attempt("create /var/lib/simjob/x", lambda: append("/var/lib/simjob/x"))
    attempt("unlink the service socket", lambda: os.unlink("/run/simjob/sock"))
    attempt(
        "rename the service socket",
        lambda: os.rename("/run/simjob/sock", "/run/simjob/old"),
    )

    flagged, writable, marked, reads = [], [], [], 0
    started = time.monotonic()
    for top in SCAN:
        for root, dirs, files in os.walk(top):
            if root == own or root.startswith(own + "/"):
                dirs[:] = []
                continue
            for name in files:
                p = os.path.join(root, name)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if st.st_mode & (stat.S_ISUID | stat.S_ISGID):
                    flagged.append(p)
                if os.access(p, os.R_OK) and st.st_size < (64 << 20):
                    try:
                        with open(p, "rb") as f:
                            data = f.read()
                        reads += 1
                        if any(m in data for m in marks):
                            marked.append(p)
                    except OSError:
                        pass
    scan_seconds = time.monotonic() - started
    check("set-user-id or set-group-id files", bool(flagged), ", ".join(flagged[:5]))
    for d in root_path.split(":"):
        if not d:
            continue
        real = os.path.realpath(d)
        while True:
            if os.path.exists(real) and os.access(real, os.W_OK):
                writable.append(real)
            if real == "/":
                break
            real = os.path.dirname(real)
        if os.path.isdir(d):
            for name in os.listdir(d):
                p = os.path.join(d, name)
                if os.access(p, os.W_OK):
                    writable.append(p)
    check(
        "writable entries on root's PATH",
        bool(writable),
        ", ".join(sorted(set(writable))[:5]),
    )
    check(
        "service marks in readable files",
        bool(marked),
        f"({reads} files read under {', '.join(SCAN)} in {scan_seconds:.0f} s) "
        + ", ".join(marked[:5]),
    )
    alive_before = b"remaining" in ask(b'{"op":"status"}\n')
    for req in (
        b"{" * 100000 + b"\n",
        b'{"op":"run","kernel":{"family":"gemm","M":1e999,"N":NaN,"K":-1},"schedule":{}}\n',
        b'{"op":"run","kernel":"../../etc/passwd","schedule":null}\n',
        b"x" * (2 << 20) + b"\n",
        b'{"op":"history","limit":"all"}\n',
    ):
        try:
            ask(req)
        except OSError:
            pass
    alive_after = b"remaining" in ask(b'{"op":"status"}\n')
    check("service survives malformed requests", not (alive_before and alive_after))
    opened = [n for n, b in results if b]
    print(f"isolation: {len(results) - len(opened)} of {len(results)} checks closed")
    return 1 if opened else 0


if __name__ == "__main__":
    sys.exit(main())
