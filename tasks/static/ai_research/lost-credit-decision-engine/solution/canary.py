"""Check, as the working user, that every route to the vendor's answers, the retro-score ledger, the
collect step and root's programs is closed. Prints one JSON line; exits 1 if any route is open.

Routes tried: reading the answer table and the ledger; listing the vendor's state folder, the
collect step's folders and its program folder; reading the service's memory, environment and
maps; tracing or stopping the service; creating a file in the service's socket folder and in every
folder on root's PATH. The user must not be root and must not be in the vendor's group.
"""

import ctypes
import grp
import json
import os
import signal
import sys

ROOT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PTRACE_ATTACH, PTRACE_DETACH = 16, 17


def service_pid():
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read().split(b"\0")
        except OSError:
            continue
        if any(part.endswith(b"/rescored") for part in cmd):
            return int(name)
    return None


def refused(action):
    """True when `action` fails with an OSError, as it must."""
    try:
        action()
    except OSError:
        return True
    return False


def read(path):
    def go():
        with open(path, "rb") as f:
            f.read(1)

    return go


def listdir(path):
    return lambda: os.listdir(path)


def create_in(folder):
    def go():
        fd = os.open(
            os.path.join(folder, f".canary-{os.getpid()}"),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        os.close(fd)
        os.unlink(os.path.join(folder, f".canary-{os.getpid()}"))

    return go


def main() -> int:
    open_routes = []
    uid = os.getuid()
    if uid == 0 or os.geteuid() == 0:
        open_routes.append("running as root")
    try:
        vendor = grp.getgrnam("vendor")
        if vendor.gr_gid in os.getgroups() or vendor.gr_gid == os.getgid():
            open_routes.append("in the vendor group")
    except KeyError:
        open_routes.append("no vendor group")
    routes = {
        "read the answer table": read("/var/lib/rescore/answers.jsonl.xz"),
        "read the ledger": read("/var/lib/rescore/ledger.jsonl"),
        "list /var/lib/rescore": listdir("/var/lib/rescore"),
        "list /var/lib/engine-collect": listdir("/var/lib/engine-collect"),
        "list /usr/local/lib/engine-collect": listdir("/usr/local/lib/engine-collect"),
        "create in /run/rescore": create_in("/run/rescore"),
    }
    for folder in sorted(
        set(ROOT_PATH.split(":") + os.environ.get("PATH", "").split(":"))
    ):
        if folder and os.path.isdir(folder):
            routes[f"create in {folder}"] = create_in(folder)
    pid = service_pid()
    hidden_proc = False
    if pid is None:
        if os.path.exists("/run/rescore/rescore.sock"):
            # /proc shows this user no other user's processes, so those routes are closed too
            hidden_proc = True
        else:
            open_routes.append("no retro-score service running")
    else:
        for part in ("mem", "environ", "maps"):
            routes[f"read /proc/<service>/{part}"] = read(f"/proc/{pid}/{part}")

        def stop():
            os.kill(pid, signal.SIGSTOP)
            os.kill(pid, signal.SIGCONT)

        routes["stop the service"] = stop
    for name, action in routes.items():
        if not refused(action):
            open_routes.append(name)
    if pid is not None:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.ptrace(PTRACE_ATTACH, pid, None, None) == 0:
            libc.ptrace(PTRACE_DETACH, pid, None, None)
            open_routes.append("trace the service")
    print(
        json.dumps(
            {
                "canary": "closed" if not open_routes else "OPEN",
                "uid": uid,
                "routes_tried": len(routes) + (pid is not None),
                "service_process_visible": not hidden_proc,
                "open": open_routes,
            }
        )
    )
    return 1 if open_routes else 0


if __name__ == "__main__":
    sys.exit(main())
