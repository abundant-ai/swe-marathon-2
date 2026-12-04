"""Writes a large, valid AI module for checking that the sandbox compiles and runs big modules:
the three entry points of the interface (it holds every turn) and many filler functions of
integer arithmetic, so that its size is mostly code.

Usage: python3 -I bigmodule.py OUT.wasm [FUNCTIONS]
"""

import sys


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


def sleb(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if (n == 0 and not b & 0x40) or (n == -1 and b & 0x40):
            out.append(b)
            return bytes(out)
        out.append(b | 0x80)


def vec(items):
    return leb(len(items)) + b"".join(items)


def section(kind, payload):
    return bytes([kind]) + leb(len(payload)) + payload


def name(s):
    return leb(len(s)) + s.encode()


def body(code):
    inner = b"\x00" + code + b"\x0b"  # no locals
    return leb(len(inner)) + inner


def module(functions):
    i32 = b"\x7f"
    types = [
        b"\x60\x01" + i32 + b"\x01" + i32,  # (i32) -> i32
        b"\x60\x02" + i32 + i32 + b"\x00",  # (i32, i32) -> ()
        b"\x60\x00\x01" + i32,  # () -> i32
    ]
    funcs = [leb(0), leb(1), leb(1)] + [leb(2)] * functions
    memory = [b"\x00" + leb(17)]  # 17 pages: room for a 1 MiB input at 65536
    exports = [
        name("memory") + b"\x02" + leb(0),
        name("sk_alloc") + b"\x00" + leb(0),
        name("sk_init") + b"\x00" + leb(1),
        name("sk_turn") + b"\x00" + leb(2),
    ]
    codes = [body(b"\x41" + sleb(65536)), body(b""), body(b"")]
    for k in range(functions):
        code = bytearray(b"\x41" + sleb(k))
        for j in range(40):
            code += b"\x41" + sleb(j * 7919 + k) + b"\x6a"  # i32.add
            code += b"\x41" + sleb(3 + j) + b"\x6c"  # i32.mul
            code += b"\x41" + sleb(j + 1) + b"\x73"  # i32.xor
        codes.append(body(bytes(code)))
    return (
        b"\x00asm\x01\x00\x00\x00"
        + section(1, vec(types))
        + section(3, vec(funcs))
        + section(5, vec(memory))
        + section(7, vec(exports))
        + section(10, vec(codes))
    )


def write(path, functions):
    data = module(functions)
    with open(path, "wb") as f:
        f.write(data)
    return len(data)


if __name__ == "__main__":
    n = write(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 20000)
    print(f"{sys.argv[1]}: {n} bytes")
