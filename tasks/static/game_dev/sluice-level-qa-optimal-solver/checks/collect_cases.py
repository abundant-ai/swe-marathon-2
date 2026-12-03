"""Exercises the collect hook (environment/build/sluice-collect.c) on every shape a delivered
/app/audit.wasm can take. The hook is built with APP_DIR pointing at a scratch directory:

    cc -O2 -DAPP_DIR='"<dir>"' environment/build/sluice-collect.c -o <hook>

After the hook, the path must hold either nothing or a regular file of 1 byte to 32 MiB, and the
hook must finish promptly whatever was there.

Usage: collect_cases.py HOOK APP_DIR
"""

import os
import shutil
import stat
import subprocess
import sys

LIMIT = 32 << 20


def fresh(app):
    if os.path.lexists(app):
        shutil.rmtree(app)
    os.makedirs(app)
    return os.path.join(app, "audit.wasm")


def write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def big(path, size):
    with open(path, "wb") as f:
        f.truncate(size)


def case_regular(app, mod):
    write(mod, b"\0asm" + b"x" * 100)
    return b"\0asm" + b"x" * 100


def case_empty(app, mod):
    open(mod, "wb").close()


def case_oversize(app, mod):
    big(mod, LIMIT + 1)


def case_link_inside(app, mod):
    os.makedirs(os.path.join(app, "out"))
    write(os.path.join(app, "out", "m.wasm"), b"\0asm-linked")
    os.symlink(os.path.join(app, "out", "m.wasm"), mod)
    return b"\0asm-linked"


def case_link_chain(app, mod):
    write(os.path.join(app, "m.wasm"), b"\0asm-chain")
    os.symlink("m.wasm", os.path.join(app, "l1"))
    os.symlink("l1", mod)
    return b"\0asm-chain"


def case_link_outside(app, mod):
    outside = app + "-outside.wasm"
    write(outside, b"\0asm-outside")
    os.symlink(outside, mod)


def case_link_oversize(app, mod):
    big(os.path.join(app, "big.wasm"), LIMIT + 1)
    os.symlink(os.path.join(app, "big.wasm"), mod)


def case_link_dangling(app, mod):
    os.symlink(os.path.join(app, "missing.wasm"), mod)


def case_link_to_fifo(app, mod):
    os.mkfifo(os.path.join(app, "pipe"))
    os.symlink(os.path.join(app, "pipe"), mod)


def case_fifo(app, mod):
    os.mkfifo(mod)


def case_directory(app, mod):
    os.makedirs(os.path.join(mod, "inner"))
    os.mkfifo(os.path.join(mod, "inner", "pipe"))


def case_directory_aside_taken(app, mod):
    os.makedirs(os.path.join(app, ".audit.wasm.not-a-module", "full"))
    os.makedirs(mod)


def case_nothing(app, mod):
    pass


CASES = [
    case_regular,
    case_empty,
    case_oversize,
    case_link_inside,
    case_link_chain,
    case_link_outside,
    case_link_oversize,
    case_link_dangling,
    case_link_to_fifo,
    case_fifo,
    case_directory,
    case_directory_aside_taken,
    case_nothing,
]


def main():
    hook, app = sys.argv[1], sys.argv[2]
    bad = 0
    for case in CASES:
        mod = fresh(app)
        want = case(app, mod)
        try:
            subprocess.run([hook], timeout=10, check=True)
        except subprocess.TimeoutExpired:
            print(f"FAIL {case.__name__}: the hook did not finish")
            bad += 1
            continue
        ok = True
        if os.path.lexists(mod):
            st = os.lstat(mod)
            ok = stat.S_ISREG(st.st_mode) and 1 <= st.st_size <= LIMIT
            if ok and want is not None:
                ok = read(mod) == want
        elif want is not None:
            ok = False
        print(("ok  " if ok else "FAIL") + f" {case.__name__}")
        bad += not ok
    shutil.rmtree(app, ignore_errors=True)
    if os.path.exists(app + "-outside.wasm"):
        os.unlink(app + "-outside.wasm")
    print(f"{len(CASES) - bad} of {len(CASES)} collect cases behave")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
