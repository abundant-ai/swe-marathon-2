"""File access to folders the submission owns, done as the submission's user.

The grader runs as root, but the submission's folders may hold links it planted (for instance to
the recorded answers in /data). Every read and write there happens in a forked child that has
dropped to the submission's uid first, so a link leads only where the submission itself could go.
Without RUN_AS (an unprivileged run, e.g. while authoring) the functions run in-process.
"""
from __future__ import annotations

import os
import pickle
import stat

RUN_AS = int(os.environ.get("OPENSCAD_RUN_AS", "0")) if os.geteuid() == 0 else 0


def as_user(fn, *a):
    """fn(*a) in a child running as RUN_AS; its result (picklable) or the exception it raised."""
    if not RUN_AS:
        return fn(*a)
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        try:
            os.setgroups([])
            os.setgid(RUN_AS)
            os.setuid(RUN_AS)
            out = (True, fn(*a))
        except BaseException as e:  # noqa: BLE001
            out = (False, repr(e))
        with os.fdopen(w, "wb") as f:
            f.write(pickle.dumps(out))
        os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as f:
        buf = f.read()
    os.waitpid(pid, 0)
    ok, val = pickle.loads(buf) if buf else (False, "child died")
    if not ok:
        raise OSError(val)
    return val


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        return f.read()


def read_files(paths):
    """{path: bytes or None (missing, a link or not a regular file)}, read as the submission."""
    return as_user(lambda ps: {p: _read(p) for p in ps}, list(paths))


def _snapshot(root):
    snap = {}
    for d, _, files in os.walk(root):  # does not follow links to folders
        for f in files:
            p = os.path.join(d, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            snap[p] = (st.st_size, st.st_mtime_ns, stat.S_IFMT(st.st_mode))
    return snap


def snapshot(root):
    """{path: (size, mtime, type)} of every file under root, without following links."""
    return as_user(_snapshot, root)


def _write(items):
    for path, data in items:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(data)


def write_files(items):
    """Write [(path, bytes)] as the submission (a planted link is refused, not followed)."""
    as_user(_write, list(items))
