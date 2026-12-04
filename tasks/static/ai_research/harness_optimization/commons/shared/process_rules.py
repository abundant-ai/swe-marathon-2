"""Process rules for a worker that runs application code.

A worker may start threads, child processes and process pools. It may not
leave its process group or create a namespace, so ending the group ends
everything the worker started. Sockets are limited to the kind the runtime
supports.

This module is kept in one place and copied to where it is used. Change the
original, not a copy.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import signal
from typing import NamedTuple

ALLOW = 0x7FFF0000
KILL = 0x80000000
REFUSE = 0x00050000
# clone flags that create a namespace: mount, cgroup, UTS, IPC, user, PID, network.
NAMESPACE_FLAGS = 0x7E020000
AF_UNIX = 1
SOCK_STREAM = 1


class Numbers(NamedTuple):
    """Linux system call numbers and the audit value for one machine type."""

    arch: int
    leave_group: tuple[int, ...]  # setpgid, setsid, unshare, setns
    clone3: int
    clone: int
    socket: int


SYSCALLS = {
    "x86_64": Numbers(0xC000003E, (109, 112, 272, 308), 435, 56, 41),
    "aarch64": Numbers(0xC00000B7, (154, 157, 97, 268), 435, 220, 198),
}
SOCKET_KINDS = ("stream", "unix")


class Filter(ctypes.Structure):
    """One classic BPF instruction used by Linux seccomp."""

    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint32),
    ]


class Program(ctypes.Structure):
    """Kernel view of a seccomp instruction array."""

    _fields_ = [("length", ctypes.c_ushort), ("filters", ctypes.POINTER(Filter))]


def instructions(machine: str, sockets: str) -> list[tuple[int, int, int, int]]:
    """Build the seccomp program for one machine type and socket kind.

    Args:
        machine: "x86_64" or "aarch64", as platform.machine() reports it.
        sockets: "stream" allows stream sockets of any family, for a runtime
            that reaches its services over TCP or Unix sockets. "unix" allows
            Unix sockets of any type and no other family, for a runtime with
            no network services.

    Returns:
        (code, jt, jf, k) for each instruction. A call for another machine type
        ends the process. setpgid, setsid, unshare, setns, clone with a
        namespace flag and a socket of another kind fail with EPERM. clone3
        fails with ENOSYS, so the C library falls back to clone, whose flags
        can be read. Everything else is allowed, fork and exec included.

    Raises:
        ValueError: The machine type or socket kind is not supported.
    """
    if machine not in SYSCALLS or sockets not in SOCKET_KINDS:
        raise ValueError(f"No process rules for {machine} with {sockets} sockets")
    numbers = SYSCALLS[machine]
    deny = REFUSE | errno.EPERM
    program: list[tuple[int, int, int, int]] = [
        (0x20, 0, 0, 4),  # seccomp_data.arch
        (0x15, 1, 0, numbers.arch),
        (0x06, 0, 0, KILL),
        (0x20, 0, 0, 0),  # seccomp_data.nr
    ]
    if machine == "x86_64":
        # x32 calls share the architecture value and have other numbers.
        program.extend([(0x35, 0, 1, 0x40000000), (0x06, 0, 0, KILL)])
    for number in numbers.leave_group:
        program.extend([(0x15, 0, 1, number), (0x06, 0, 0, deny)])
    program.extend(
        [
            (0x15, 0, 1, numbers.clone3),
            (0x06, 0, 0, REFUSE | errno.ENOSYS),
            (0x15, 0, 3, numbers.clone),
            (0x20, 0, 0, 16),  # first argument: the clone flags
            (0x45, 0, 1, NAMESPACE_FLAGS),
            (0x06, 0, 0, deny),
            (0x20, 0, 0, 0),
        ]
    )
    if sockets == "stream":
        program.extend(
            [
                (0x15, 0, 4, numbers.socket),
                (0x20, 0, 0, 24),  # second argument: the socket type
                (0x54, 0, 0, 0xF),
                (0x15, 1, 0, SOCK_STREAM),
                (0x06, 0, 0, deny),
            ]
        )
    else:
        program.extend(
            [
                (0x15, 0, 3, numbers.socket),
                (0x20, 0, 0, 16),  # first argument: the address family
                (0x15, 1, 0, AF_UNIX),
                (0x06, 0, 0, deny),
            ]
        )
    program.append((0x06, 0, 0, ALLOW))
    return program


def restrict_processes(sockets: str = "stream") -> None:
    """Install the process rules in this process and everything it starts.

    Call it before any application module is imported. The rules cannot be
    removed afterwards and are inherited across fork and exec.

    Args:
        sockets: Socket kind to allow; see instructions().

    Raises:
        OSError: The platform is not Linux, the machine type is not supported,
            or the kernel refused the program.
    """
    if platform.system() != "Linux":
        raise OSError("Process rules require Linux")
    try:
        rows = instructions(platform.machine(), sockets)
    except ValueError as exc:
        raise OSError(str(exc)) from exc
    libc = ctypes.CDLL(None, use_errno=True)
    array = (Filter * len(rows))(*(Filter(*row) for row in rows))
    program = Program(len(array), array)
    for operation, result in (
        ("Set no_new_privs", lambda: libc.prctl(38, 1, 0, 0, 0)),
        ("Install seccomp", lambda: libc.prctl(22, 2, ctypes.byref(program), 0, 0)),
    ):
        if result() < 0:
            raise OSError(f"{operation}: {os.strerror(ctypes.get_errno())}")


def end_group(group: int) -> None:
    """End every process in a process group at once.

    A worker that follows the rules above cannot move a child out of its
    group, so this leaves nothing running.

    Args:
        group: Process group ID, which is the worker's own process ID when it
            was started in a new session. A group that has already ended is
            ignored.
    """
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        pass
