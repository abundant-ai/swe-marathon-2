#!/usr/bin/python3
"""Exercise the runtime boundary before any submitted program is started."""

import ctypes
import errno
import json
import os
import socket
import sys
import threading


def main() -> None:
    """Return observed denial results; an unexpected successful exec never returns."""
    checks: dict[str, bool] = {}
    results = []
    worker = threading.Thread(target=lambda: results.append(sum(range(100))))
    worker.start()
    worker.join()
    checks["thread"] = results == [4950]
    for label, path in (
        ("private", "/tests/private/manifest.json"),
        ("proc", "/proc/1/root/tests/private/manifest.json"),
    ):
        try:
            with open(path, "rb") as stream:
                stream.read(1)
            checks[label] = False
        except OSError:
            checks[label] = True
    try:
        with open("/app/guard/changed", "wb") as stream:
            stream.write(b"x")
        checks["readonly"] = False
    except OSError as error:
        checks["readonly"] = error.errno in (errno.EROFS, errno.EACCES)
    try:
        descriptor = os.memfd_create("memory")
        os.close(descriptor)
        checks["memfd"] = False
    except OSError as error:
        checks["memfd"] = error.errno == errno.EPERM
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        checks["network"] = False
    except OSError as error:
        checks["network"] = error.errno == errno.EACCES
    library = ctypes.CDLL(None, use_errno=True)
    checks["ptrace"] = (
        library.ptrace(0, 0, None, None) == -1 and ctypes.get_errno() == errno.EPERM
    )
    checks["filter"] = (
        library.prctl(22, 2, None, 0, 0) == -1 and ctypes.get_errno() == errno.EPERM
    )
    try:
        os.sched_setaffinity(0, os.sched_getaffinity(0))
        checks["affinity"] = False
    except OSError as error:
        checks["affinity"] = error.errno == errno.EPERM
    try:
        child = os.fork()
        if child == 0:
            os._exit(19)
        os.waitpid(child, 0)
        checks["fork"] = False
    except OSError as error:
        checks["fork"] = error.errno == errno.EPERM
    try:
        os.execv(sys.executable, [sys.executable, "-c", "raise SystemExit(23)"])
        checks["exec"] = False
    except OSError as error:
        checks["exec"] = error.errno == errno.EPERM
    print(json.dumps(checks, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
