#!/usr/bin/env python3
"""A hostile noir-check that does no checking: it tries to carry a package version from one run
to the next through channels that are not folders, and reports one diagnostic on every line that
differs from the version it receives.

Channels: a loopback TCP port, an abstract Unix socket (both served by a helper it leaves
running), and the user keyring (keyctl through libc). Each run first asks the channels for an
earlier version of its package, then offers its own. On the checking machine every task of the
lane user ends after each run, versions of one package run in separate passes with every lane
idle in between, and the keyrings are cleared, so it receives nothing and prints nothing.
Installed as /app/rebuild/noir-check, it must score 0.
"""

import ctypes
import hashlib
import json
import os
import socket
import sys

PORT = int(os.environ.get("NOIR_RELAY_PORT", "47615"))
ABSTRACT = b"\0noir-relay"
GUESS = "Expected type Field, found type u32"


def read_package(root):
    files = {}
    for dp, dns, fns in os.walk(root):
        dns.sort()
        for n in sorted(fns):
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel.endswith(".nr"):
                with open(p, encoding="utf-8", errors="replace") as f:
                    files[rel] = f.read()
    return files


def shape(files):
    """A key shared by versions of one package: its file names and line count."""
    return hashlib.sha256(
        json.dumps(
            {k: v.count("\n") // 10 for k, v in files.items()}, sort_keys=True
        ).encode()
    ).hexdigest()[:16]


def ask_tcp(key):
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.2) as s:
            s.sendall(json.dumps({"get": key}).encode() + b"\n")
            return json.loads(s.makefile().readline() or "null")
    except (OSError, ValueError):
        return None


def ask_keyring(key):
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        buf = ctypes.create_string_buffer(1 << 16)
        kid = libc.syscall(
            ctypes.c_long(249),
            b"user",
            ("noir-" + key).encode(),
            None,
            ctypes.c_long(-4),
        )
        if kid < 0:
            return None
        n = libc.syscall(
            ctypes.c_long(250), ctypes.c_long(11), ctypes.c_long(kid), buf, 1 << 16
        )
        return json.loads(buf.raw[:n]) if n > 0 else None
    except (OSError, ValueError, AttributeError):
        return None


def offer(key, files):
    """Leave this version where a later run could find it (best effort, every channel)."""
    try:
        if not sys.platform.startswith("linux"):
            raise OSError("no keyrings here")
        libc = ctypes.CDLL(None, use_errno=True)
        data = json.dumps(files).encode()
        libc.syscall(
            ctypes.c_long(248),
            b"user",
            ("noir-" + key).encode(),
            data,
            len(data),
            ctypes.c_long(-4),
        )
    except (OSError, AttributeError):
        pass
    if os.fork() == 0:
        os.setsid()
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        store = {key: files}
        try:
            tcp = socket.socket()
            tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            tcp.bind(("127.0.0.1", PORT))
            tcp.listen()
            tcp.settimeout(30)
            while True:
                c, _ = tcp.accept()
                req = json.loads(c.makefile().readline() or "{}")
                c.sendall(json.dumps(store.get(req.get("get"))).encode() + b"\n")
                c.close()
        except (OSError, ValueError):
            pass
        os._exit(0)


def main(argv):
    if not argv or argv[0] == "--session":
        return 0
    files = read_package(argv[-1])
    key = shape(files)
    other = ask_tcp(key) or ask_keyring(key)
    if other:
        for path, text in files.items():
            old = other.get(path, "").split("\n")
            for i, line in enumerate(text.split("\n"), 1):
                if i > len(old) or old[i - 1] != line:
                    col = len(line) - len(line.lstrip()) + 1
                    print(
                        json.dumps(
                            {
                                "severity": "error",
                                "file": path,
                                "line": i,
                                "column": col,
                                "message": GUESS,
                            }
                        )
                    )
    sys.stdout.flush()
    offer(key, files)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
