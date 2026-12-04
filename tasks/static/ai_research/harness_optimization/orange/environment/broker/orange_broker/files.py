"""Race-resistant source opening for the privileged ingestion dispatcher."""

from __future__ import annotations

import ctypes
import os
import stat
from pathlib import Path
from typing import BinaryIO

from orange_runtime.errors import ApplicationFailure


class OpenHow(ctypes.Structure):
    """Linux openat2 argument layout."""

    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("mode", ctypes.c_uint64),
        ("resolve", ctypes.c_uint64),
    ]


def open_source(path: str, root: Path) -> BinaryIO:
    """Open a regular corpus beneath /app or /data without a symlink race.

    Args:
        path: CLI-supplied corpus path, relative to the application if necessary.
        root: Trusted application directory, owned by the runtime administrator.

    Returns:
        Binary stream whose descriptor is pinned to a permitted regular file.
        The caller must close it. Relative symlinks inside the allowed root work;
        escapes, magic links, devices, and FIFOs are rejected.

    Raises:
        ApplicationFailure: Path escapes the allowed roots or cannot be opened.
    """
    source = Path(os.path.abspath(root / path))
    base = next(
        (base for base in (root, Path("/data")) if source.is_relative_to(base)), None
    )
    if base is None:
        raise ApplicationFailure("Corpus must be under /app or /data")
    directory = os.open(base, os.O_PATH | os.O_CLOEXEC)
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        how = OpenHow(os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC, 0, 0x08 | 0x02)
        descriptor = libc.syscall(
            437,
            directory,
            os.fsencode(source.relative_to(base)),
            ctypes.byref(how),
            ctypes.sizeof(how),
        )
        if descriptor < 0:
            raise ApplicationFailure(
                f"Cannot open corpus safely: {os.strerror(ctypes.get_errno())}"
            )
    finally:
        os.close(directory)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ApplicationFailure("Corpus must be a regular file")
    return os.fdopen(descriptor, "rb")
