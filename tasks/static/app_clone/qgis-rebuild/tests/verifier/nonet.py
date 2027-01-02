"""nonet.py PROGRAM [ARGS...]: run PROGRAM with no network sockets (or nonet.install() in a child).

A seccomp-BPF filter, inherited across execve by everything PROGRAM spawns, permits socket()
only for AF_UNIX and AF_NETLINK and refuses io_uring (which could open sockets past socket()).
X11 Unix sockets and D-Bus Unix sockets still work for GUI sessions; TCP/UDP/IPv6/raw sockets
and host/local TCP services are blocked. Non-native ABIs (32-bit/x32) are killed.
"""

from __future__ import annotations

import ctypes
import os
import platform
import struct
import sys

ARCH = {"x86_64": (0xC000003E, 41), "aarch64": (0xC00000B7, 198)}
IO_URING = (425, 426, 427)  # io_uring_setup, io_uring_enter, io_uring_register
ALLOWED_FAMILIES = (1, 16)  # AF_UNIX, AF_NETLINK
ALLOW, KILL = 0x7FFF0000, 0x80000000
EACCES = 0x00050000 | 13
LD, JEQ, JGE, RET = 0x20, 0x15, 0x35, 0x06


def program() -> tuple[bytes, int]:
    """Assemble the seccomp-BPF filter bytecode for the host architecture."""
    audit, socket_nr = ARCH[platform.machine()]
    ins: list[tuple] = []
    ins += [(LD, 0, 0, 4), (JEQ, 0, "kill", audit)]
    ins += [(LD, 0, 0, 0)]
    if platform.machine() == "x86_64":
        ins += [(JGE, "kill", 0, 0x40000000)]  # block x32 ABI
    for nr in IO_URING:
        ins += [(JEQ, "deny", 0, nr)]
    ins += [(JEQ, 0, "allow", socket_nr), (LD, 0, 0, 16)]
    for fam in ALLOWED_FAMILIES:
        ins += [(JEQ, "allow", 0, fam)]
    ins += [
        ("label", "deny"),
        (RET, 0, 0, EACCES),
        ("label", "allow"),
        (RET, 0, 0, ALLOW),
        ("label", "kill"),
        (RET, 0, 0, KILL),
    ]
    labels: dict[str, int] = {}
    out: list[tuple] = []
    for item in ins:
        if item[0] == "label":
            labels[item[1]] = len(out)
        else:
            out.append(item)
    code = b""
    for pc, (op, jt, jf, k) in enumerate(out):
        jt_i = labels[jt] - pc - 1 if isinstance(jt, str) else jt
        jf_i = labels[jf] - pc - 1 if isinstance(jf, str) else jf
        code += struct.pack("HBBI", op, jt_i, jf_i, k)
    return code, len(out)


_LIBC = ctypes.CDLL(None, use_errno=True)
if platform.machine() in ARCH and hasattr(_LIBC, "prctl"):
    _LIBC.prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
    _CODE, _N = program()
    _FILTER = ctypes.create_string_buffer(_CODE, len(_CODE))
    _PROG = ctypes.create_string_buffer(
        struct.pack("HxxxxxxQ", _N, ctypes.addressof(_FILTER)), 16
    )
else:
    _PROG = None


def install() -> None:
    """Install PR_SET_NO_NEW_PRIVS and the seccomp-BPF no-network filter."""
    if _PROG is None:
        raise OSError(f"nonet: unsupported platform {platform.machine()}")
    if _LIBC.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "nonet: PR_SET_NO_NEW_PRIVS failed")
    if _LIBC.prctl(22, 2, ctypes.addressof(_PROG), 0, 0) != 0:  # PR_SET_SECCOMP, FILTER
        raise OSError(ctypes.get_errno(), "nonet: PR_SET_SECCOMP failed")


def main() -> int:
    if len(sys.argv) < 2:
        sys.exit("usage: nonet.py PROGRAM [ARGS...]")
    install()
    os.execvp(sys.argv[1], sys.argv[1:])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
