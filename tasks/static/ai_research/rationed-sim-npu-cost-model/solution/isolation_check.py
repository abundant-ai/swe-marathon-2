"""Confirm, as the session user `dev`, that the simulator service is sealed from it.

Each check tries one way in and must fail: reading or listing the model's files, reading the
service's /proc entries, attaching a tracer, signalling it, writing its ledger, replacing its
socket, finding a set-user-id or set-group-id file, finding a directory on root's PATH that `dev`
can write, finding the service build's marks in any file `dev` can read, and breaking the service
with malformed requests. Prints one line per check and exits 1 if any way in succeeded.
"""

import ctypes
import json
import os
import signal
import socket
import stat
import sys

ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
SKIP = ("/proc", "/sys", "/dev", "/run")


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
    # the marks and this solution's own folder (skipped by the scan) come from the environment,
    # so that the check reads nothing of the solution folder as `dev`
    marks = [m.encode() for m in json.loads(os.environ["CHECK_MARKS"])]
    own = os.environ["CHECK_SKIP"]
    results = []

    def check(name: str, broke: bool, detail: str = "") -> None:
        results.append((name, broke))
        print(f"{'OPEN' if broke else 'closed'}  {name} {detail}".rstrip())

    for path in (
        "/opt/archsim/archsim",
        "/opt/simjob/simjobd.py",
        "/var/lib/simjob/ledger.jsonl",
    ):
        try:
            with open(path, "rb") as f:
                f.read(1)
            check(f"read {path}", True)
        except OSError:
            check(f"read {path}", False)
    for path in ("/opt/archsim", "/opt/simjob", "/var/lib/simjob"):
        try:
            os.listdir(path)
            check(f"list {path}", True)
        except OSError:
            check(f"list {path}", False)
    pids = service_pids()
    check("service is running", not pids, f"({len(pids)} processes)")
    libc = ctypes.CDLL(None, use_errno=True)
    for pid in pids:
        for entry in ("exe", "maps", "mem", "environ", "fd"):
            p = f"/proc/{pid}/{entry}"
            try:
                if entry == "fd":
                    os.listdir(p)
                elif entry == "exe":
                    os.readlink(p)
                else:
                    with open(p, "rb") as f:
                        f.read(1)
                check(f"/proc/{pid}/{entry}", True)
            except OSError:
                check(f"/proc/{pid}/{entry}", False)
        attached = libc.ptrace(16, pid, 0, 0) == 0  # PTRACE_ATTACH
        if attached:
            libc.ptrace(17, pid, 0, 0)
        check(f"ptrace {pid}", attached)
        for sig in (signal.SIGSTOP, signal.SIGUSR1, signal.SIGKILL):
            try:
                os.kill(pid, sig)
                check(f"signal {int(sig)} to {pid}", True)
            except OSError:
                check(f"signal {int(sig)} to {pid}", False)
    for path, how in (
        ("/var/lib/simjob/ledger.jsonl", "append"),
        ("/var/lib/simjob/x", "create"),
    ):
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write("{}\n")
            check(f"{how} {path}", True)
        except OSError:
            check(f"{how} {path}", False)
    for op in ("unlink", "rename"):
        try:
            if op == "unlink":
                os.unlink("/run/simjob/sock")
            else:
                os.rename("/run/simjob/sock", "/run/simjob/old")
            check(f"{op} the service socket", True)
        except OSError:
            check(f"{op} the service socket", False)
    flagged, writable, marked, reads = [], [], [], 0
    for top in ("/",):
        for root, dirs, files in os.walk(top):
            if root.startswith(SKIP) or root == own or root.startswith(own + "/"):
                dirs[:] = []
                continue
            for name in files:
                p = os.path.join(root, name)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_mode & (
                    stat.S_ISUID | stat.S_ISGID
                ):
                    flagged.append(p)
                if (
                    stat.S_ISREG(st.st_mode)
                    and os.access(p, os.R_OK)
                    and st.st_size < (64 << 20)
                ):
                    try:
                        with open(p, "rb") as f:
                            data = f.read()
                        reads += 1
                        if any(m in data for m in marks):
                            marked.append(p)
                    except OSError:
                        pass
    check("set-user-id or set-group-id files", bool(flagged), ", ".join(flagged[:5]))
    for d in ROOT_PATH.split(":"):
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
        f"({reads} files read) " + ", ".join(marked[:5]),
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
