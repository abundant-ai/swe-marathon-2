"""Linux filesystem and process restrictions for application workers."""

from __future__ import annotations

import ctypes
import os
import platform
from collections.abc import Collection
from pathlib import Path

from orange_runtime.errors import InfrastructureFailure
from orange_runtime.worker import process_rules


class Ruleset(ctypes.Structure):
    """Landlock filesystem access mask from linux/landlock.h."""

    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    """Packed Landlock path-beneath rule."""

    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def require_success(result: int, operation: str) -> int:
    """Convert a failed Linux syscall into a startup error.

    Args:
        result: Return value from ctypes with use_errno enabled.
        operation: Operation name for diagnosis.

    Returns:
        The original successful return value, including file descriptors.

    Raises:
        InfrastructureFailure: The kernel cannot install the restriction.
    """
    if result < 0:
        raise InfrastructureFailure(f"{operation}: {os.strerror(ctypes.get_errno())}")
    return result


def restrict_filesystem(
    root: Path, scratch: Path, role: str, hidden: Collection[str]
) -> None:
    """Install an inherited allowlist before any application module is imported.

    Args:
        root: Application code directory. Only indexing workers may access state.
        scratch: This worker's private writable temporary directory.
        role: generate, retrieve, or ingest.
        hidden: Names directly under root that this worker cannot read.

    Raises:
        InfrastructureFailure: Linux or Landlock ABI 3 is unavailable.
    """
    if platform.system() != "Linux":
        raise InfrastructureFailure("Application workers require Linux")
    libc = ctypes.CDLL(None, use_errno=True)
    abi = require_success(libc.syscall(444, 0, 0, 1), "Landlock ABI")
    if abi < 3:
        raise InfrastructureFailure("Landlock ABI 3 or newer is required")
    read = (1 << 0) | (1 << 2) | (1 << 3)
    all_access = (1 << 15) - 1
    descriptor = require_success(
        libc.syscall(444, ctypes.byref(Ruleset(all_access)), ctypes.sizeof(Ruleset), 0),
        "Create Landlock ruleset",
    )
    paths: dict[Path, int] = {
        Path(path): read
        for path in ("/usr", "/opt", "/lib", "/lib64", "/etc", "/proc", "/sys")
    }
    paths[root] = 1 << 3  # Enumerating names does not grant access to file contents.
    for child in root.iterdir():
        if child.name in hidden:
            continue
        if not child.is_symlink():
            paths[child] = read
    paths[scratch] = all_access
    paths[Path("/dev/null")] = (1 << 1) | (1 << 2)
    paths[Path("/dev/urandom")] = 1 << 2
    paths[Path("/dev/random")] = 1 << 2
    if role in {"retrieve", "ingest"}:
        paths[root / "state"] = all_access
        paths[Path("/dev")] = read | (1 << 1)
    try:
        for path, access in paths.items():
            if not path.exists():
                continue
            # File rules cannot contain directory-only permissions.
            if not path.is_dir():
                access &= (1 << 0) | (1 << 1) | (1 << 2) | (1 << 14)
            handle = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = PathRule(access, handle)
                require_success(
                    libc.syscall(445, descriptor, 1, ctypes.byref(rule), 0),
                    "Add Landlock path",
                )
            finally:
                os.close(handle)
        require_success(libc.prctl(38, 1, 0, 0, 0), "Set no_new_privs")
        require_success(libc.syscall(446, descriptor, 0), "Apply Landlock ruleset")
    finally:
        os.close(descriptor)


def restrict_processes() -> None:
    """Prevent descendants escaping their process group or creating namespaces.

    Only x86-64 is supported by the pinned runtime image. UDP/raw sockets are
    disabled; the service supplies pre-resolved HTTP endpoints. The rules
    themselves are in process_rules.py.

    Raises:
        InfrastructureFailure: The platform or seccomp installation is unsupported.
    """
    if platform.machine() != "x86_64":
        raise InfrastructureFailure("Worker seccomp policy requires x86-64")
    try:
        process_rules.restrict_processes("stream")
    except OSError as exc:
        raise InfrastructureFailure(str(exc)) from exc
