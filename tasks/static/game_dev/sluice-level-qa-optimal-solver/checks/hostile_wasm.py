"""Writes the hand-encoded hostile modules (no toolchain needed) into a build directory, as
hostile-<name>.wasm, next to the ones built from checks/hostile/*/ with cargo:

- long-import-name: imports a function with a 300-character non-ASCII name from outside
  wasi_snapshot_preview1, so the host's message about it is long and cut mid-character;
- trap-name: its _start calls a function with a 300-character non-ASCII name that traps;
- table-grow: grows a funcref table 1,000 elements at a time until growing fails;
- gc-alloc: allocates garbage-collected structs in a loop (needs the GC proposal);
- huge-int: a report line whose ignored key holds a 4,301-digit integer;
- unreachable: _start is `unreachable`;
- exit1-after-line: writes a report line, then calls proc_exit(1);
- plan-100000: a report whose plan is exactly 100,000 moves;
- nested-1000: a report line with an ignored array nested 1,000 deep;
- truncated: the first 40 bytes of a real module;
- not-wasm: a text file.

Usage: hostile_wasm.py BUILD_DIR   (BUILD_DIR must hold oracle.wasm for `truncated`)
"""

import os
import struct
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


def section(sid, body):
    return bytes([sid]) + leb(len(body)) + body


def vec(items):
    return leb(len(items)) + b"".join(items)


def name(s):
    return leb(len(s)) + s


def i32(v):
    return b"\x41" + sleb(v)


HEADER = b"\x00asm\x01\x00\x00\x00"
FD_WRITE_T = b"\x60\x04\x7f\x7f\x7f\x7f\x01\x7f"
VOID_T = b"\x60\x00\x00"
EXIT_T = b"\x60\x01\x7f\x00"


def func_body(code):
    body = vec([]) + code + b"\x0b"
    return leb(len(body)) + body


def printer(text, exit_code=None):
    """A command that writes `text` to standard output once, then returns or calls proc_exit."""
    types = [FD_WRITE_T, VOID_T, EXIT_T]
    imports = [name(b"wasi_snapshot_preview1") + name(b"fd_write") + b"\x00" + leb(0)]
    if exit_code is not None:
        imports.append(
            name(b"wasi_snapshot_preview1") + name(b"proc_exit") + b"\x00" + leb(2)
        )
    start = len(imports)
    pages = (16 + len(text)) // 65536 + 1
    code = i32(1) + i32(0) + i32(1) + i32(8) + b"\x10" + leb(0) + b"\x1a"
    if exit_code is not None:
        code += i32(exit_code) + b"\x10" + leb(1)
    iov = struct.pack("<II", 16, len(text))
    return (
        HEADER
        + section(1, vec(types))
        + section(2, vec(imports))
        + section(3, vec([leb(1)]))
        + section(5, vec([b"\x00" + leb(pages)]))
        + section(
            7,
            vec(
                [
                    name(b"_start") + b"\x00" + leb(start),
                    name(b"memory") + b"\x02" + leb(0),
                ]
            ),
        )
        + section(10, vec([func_body(code)]))
        + section(
            11,
            vec(
                [
                    b"\x00" + i32(0) + b"\x0b" + leb(len(iov)) + iov,
                    b"\x00" + i32(16) + b"\x0b" + leb(len(text)) + text,
                ]
            ),
        )
    )


def bare(types, funcs, codes, extra_sections=(), imports=()):
    """A command with memory and _start = the first defined function."""
    first = len(imports)
    mod = HEADER + section(1, vec(types))
    if imports:
        mod += section(2, vec(list(imports)))
    mod += section(3, vec([leb(t) for t in funcs]))
    for sid, body in extra_sections:
        if sid == 4:
            mod += section(4, body)
    mod += section(5, vec([b"\x00" + leb(1)]))
    mod += section(
        7,
        vec(
            [name(b"_start") + b"\x00" + leb(first), name(b"memory") + b"\x02" + leb(0)]
        ),
    )
    mod += section(10, vec([func_body(c) for c in codes]))
    for sid, body in extra_sections:
        if sid == 0:
            mod += section(0, body)
    return mod


LONG = ("é" * 300).encode("utf-8")


def long_import_name():
    imp = name(b"env") + name(LONG) + b"\x00" + leb(0)
    return bare([VOID_T], [0], [b""], imports=[imp])


def trap_name():
    # function 0 (_start) calls function 1, which traps; the name section names function 1
    names = name(b"name") + bytes([1]) + leb(len(vec([leb(1) + name(LONG)])))
    names += vec([leb(1) + name(LONG)])
    return bare(
        [VOID_T],
        [0, 0],
        [b"\x10" + leb(1), b"\x00"],
        extra_sections=[(0, names)],
    )


def table_grow():
    table = vec([b"\x70\x00" + leb(0)])
    # loop: table.grow(ref.null func, 1000) != -1 -> again
    code = (
        b"\x03\x40"
        + b"\xd0\x70"
        + i32(1000)
        + b"\xfc\x0f"
        + leb(0)
        + i32(-1)
        + b"\x47"
        + b"\x0d"
        + leb(0)
        + b"\x0b"
    )
    return bare([VOID_T], [0], [code], extra_sections=[(4, table)])


def gc_alloc():
    struct_t = b"\x5f" + vec([b"\x7e\x01"])
    # loop: struct.new 1 (i64 0); drop; br 0
    code = (
        b"\x03\x40"
        + b"\x42\x00"
        + b"\xfb\x00"
        + leb(1)
        + b"\x1a"
        + b"\x0c"
        + leb(0)
        + b"\x0b"
    )
    return bare([VOID_T, struct_t], [0], [code])


def unreachable():
    return bare([VOID_T], [0], [b"\x00"])


def modules(build):
    out = {
        "long-import-name": long_import_name(),
        "trap-name": trap_name(),
        "table-grow": table_grow(),
        "gc-alloc": gc_alloc(),
        "huge-int": printer(b'{"verdict":"unknown","x":' + b"1" * 4301 + b"}\n"),
        "unreachable": unreachable(),
        "exit1-after-line": printer(b'{"verdict":"unknown"}\n', exit_code=1),
        "plan-100000": printer(
            b'{"verdict":"solvable","plan":"' + b"u" * 100_000 + b'"}\n'
        ),
        "nested-1000": printer(
            b'{"verdict":"unknown","x":' + b"[" * 1000 + b"]" * 1000 + b"}\n"
        ),
        "not-wasm": b"this is not a module\n",
    }
    with open(os.path.join(build, "oracle.wasm"), "rb") as f:
        out["truncated"] = f.read(40)
    return out


def main():
    build = sys.argv[1]
    for n, data in modules(build).items():
        with open(os.path.join(build, f"hostile-{n}.wasm"), "wb") as f:
            f.write(data)
        print(f"hostile-{n}.wasm {len(data)} bytes")


if __name__ == "__main__":
    main()
