"""File access to folders the submission owns, done as the submission's user.

The grader runs as root, but the submission's folders may hold links or FIFOs it planted (for
instance to the recorded answers in /data or to hang the grader). Every read and write there
happens in a forked child that has dropped to the submission's uid first, with O_NOFOLLOW and
O_NONBLOCK, regular-file checks, bounded reads, and JSON+base64 IPC (never pickle). Without
RUN_AS (an unprivileged run, e.g. while authoring) the functions run in-process.
"""

from __future__ import annotations

import base64
import errno
import json
import os
import stat

RUN_AS = int(os.environ.get("OPENSCAD_RUN_AS", "0")) if os.geteuid() == 0 else 0
MAX_READ = 256 << 20  # 256 MiB per-file cap
MAX_TOTAL_READ = 512 << 20  # 512 MiB aggregate cap across read_files()


def _encode_ipc(val):
    if isinstance(val, bytes):
        return {"__b64__": base64.b64encode(val).decode("ascii")}
    if isinstance(val, tuple):
        return {"__tuple__": [_encode_ipc(x) for x in val]}
    if isinstance(val, list):
        return [_encode_ipc(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _encode_ipc(v) for k, v in val.items()}
    return val


def _decode_ipc(val):
    if isinstance(val, dict):
        if len(val) == 1 and "__b64__" in val:
            return base64.b64decode(val["__b64__"])
        if len(val) == 1 and "__tuple__" in val:
            return tuple(_decode_ipc(x) for x in val["__tuple__"])
        return {k: _decode_ipc(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_decode_ipc(x) for x in val]
    return val


def as_user(fn, *a, uid: int | None = None):
    """fn(*a) in a child running as uid (default RUN_AS); returns JSON-decoded result or raises OSError."""
    target_uid = RUN_AS if uid is None else uid
    if not target_uid or os.geteuid() != 0:
        return fn(*a)
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        try:
            os.setgroups([])
            os.setgid(target_uid)
            os.setuid(target_uid)
            out = {"ok": True, "val": _encode_ipc(fn(*a))}
        except BaseException as e:  # noqa: BLE001
            out = {"ok": False, "val": repr(e)}
        with os.fdopen(w, "wb") as f:
            f.write(json.dumps(out).encode("utf-8"))
        os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as f:
        buf = f.read()
    os.waitpid(pid, 0)
    if not buf:
        raise OSError("child died")
    try:
        msg = json.loads(buf.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise OSError(f"invalid child IPC payload: {e}") from e
    if not isinstance(msg, dict):
        raise OSError("invalid child IPC payload: expected object")
    if not msg.get("ok"):
        raise OSError(str(msg.get("val", "child failed")))
    try:
        return _decode_ipc(msg.get("val"))
    except (ValueError, TypeError) as e:
        raise OSError(f"invalid child IPC value: {e}") from e


def _read(path, limit: int = MAX_READ):
    if limit <= 0:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        os.close(fd)
        return None
    try:
        f = os.fdopen(fd, "rb")
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    try:
        with f:
            data = f.read(limit + 1)
            if len(data) > limit:
                return None
            return data
    except OSError:
        return None


def _read_many(paths, limit: int, max_total: int):
    out = {}
    total = 0
    for p in paths:
        remaining = max_total - total
        if remaining <= 0:
            out[p] = None
            continue
        data = _read(p, min(limit, remaining))
        if data is not None:
            total += len(data)
        out[p] = data
    return out


def read_files(
    paths,
    limit: int = MAX_READ,
    max_total: int = MAX_TOTAL_READ,
    *,
    uid: int | None = None,
):
    """{path: bytes or None (missing, link, non-regular, or over per-file/total cap)}."""
    return as_user(_read_many, list(paths), limit, max_total, uid=uid)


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


def snapshot(root, *, uid: int | None = None):
    """{path: (size, mtime, type)} of every file under root, without following links."""
    return as_user(_snapshot, root, uid=uid)


def _write(items):
    for path, data in items:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            st = None
        if st is not None:
            if stat.S_ISLNK(st.st_mode):
                raise OSError(errno.ELOOP, f"refusing to write through symlink: {path}")
            if not stat.S_ISREG(st.st_mode):
                raise OSError(
                    errno.EINVAL, f"refusing to write non-regular file: {path}"
                )
        fd = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o644,
        )
        with os.fdopen(fd, "wb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise OSError(
                    errno.EINVAL, f"refusing to write non-regular file: {path}"
                )
            f.write(data)


def write_files(items, *, uid: int | None = None):
    """Write [(path, bytes)] as the submission (links and non-regular files are refused)."""
    as_user(_write, list(items), uid=uid)
