"""Writes tests/runner/smoke.wasm: the smallest WASI command module that writes one report line,
{"verdict":"unknown"}, to standard output and returns. The verifier image runs it once while it
is built, so a host that cannot load or run a module stops the build instead of rating."""

import struct
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
LINE = b'{"verdict":"unknown"}\n'


def leb(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def section(sid, body):
    return bytes([sid]) + leb(len(body)) + body


def vec(items):
    return leb(len(items)) + b"".join(items)


def name(s):
    return leb(len(s)) + s


def i32_const(v):
    # the values used here are small and non-negative, so one LEB byte group per value suffices
    return b"\x41" + leb(v)


def main():
    types = section(1, vec([b"\x60\x04\x7f\x7f\x7f\x7f\x01\x7f", b"\x60\x00\x00"]))
    imports = section(
        2, vec([name(b"wasi_snapshot_preview1") + name(b"fd_write") + b"\x00" + leb(0)])
    )
    funcs = section(3, vec([leb(1)]))
    memory = section(5, vec([b"\x00" + leb(1)]))
    exports = section(
        7, vec([name(b"_start") + b"\x00" + leb(1), name(b"memory") + b"\x02" + leb(0)])
    )
    # fd_write(1, iovs=0, iovs_len=1, nwritten=8), result dropped
    body = (
        vec([])
        + i32_const(1)
        + i32_const(0)
        + i32_const(1)
        + i32_const(8)
        + b"\x10"
        + leb(0)
        + b"\x1a\x0b"
    )
    code = section(10, vec([leb(len(body)) + body]))
    iov = struct.pack("<II", 16, len(LINE))
    data = section(
        11,
        vec(
            [
                b"\x00" + i32_const(0) + b"\x0b" + leb(len(iov)) + iov,
                b"\x00" + i32_const(16) + b"\x0b" + leb(len(LINE)) + LINE,
            ]
        ),
    )
    wasm = (
        b"\x00asm\x01\x00\x00\x00"
        + types
        + imports
        + funcs
        + memory
        + exports
        + code
        + data
    )
    (TASK / "tests" / "runner" / "smoke.wasm").write_bytes(wasm)
    print(len(wasm), "bytes")


if __name__ == "__main__":
    main()
