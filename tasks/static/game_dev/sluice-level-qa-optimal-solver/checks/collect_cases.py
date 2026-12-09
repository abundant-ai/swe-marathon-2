"""Exercises the collect hook (environment/build/sluice-collect.c) on every shape a delivered
/app/audit.wasm can take. The hook is built with its directories pointing at a scratch area and
a work user that does not exist, so it never signals anything here:

    cc -O2 -DAPP_DIR='"<dir>/app"' -DSTATE_DIR='"<dir>/state"' -DARTIFACTS_DIR='"<dir>/artifacts"'
       -DWORK_USER='"sluice-no-such-user"' environment/build/sluice-collect.c -o <hook>

After the hook, the path must hold either nothing or a regular file of 1 byte to 32 MiB, the
receipt must say whether it is delivered with the right size and SHA-256, and the hook must
finish promptly whatever was there. Only a regular file is ever delivered: a link, even to a
good module inside the directory, is moved aside like a pipe or a directory.

With --as-root inside the working image (Linux, as root, with the user `dev`), one more case
starts a process of `dev` that keeps swapping the module for a link, and checks that the hook
ends it before it looks at the module.

Usage: collect_cases.py HOOK SCRATCH_DIR [--as-root]
"""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time

LIMIT = 32 << 20


def paths(root):
    return (
        os.path.join(root, "app"),
        os.path.join(root, "state"),
        os.path.join(root, "artifacts"),
    )


def fresh(root):
    if os.path.lexists(root):
        shutil.rmtree(root)
    app, state, arts = paths(root)
    os.makedirs(app)
    os.makedirs(arts)
    os.makedirs(state, mode=0o700)
    return app, os.path.join(app, "audit.wasm")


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


def case_largest(app, mod):
    big(mod, LIMIT)
    return read(mod)


def case_empty(app, mod):
    open(mod, "wb").close()


def case_oversize(app, mod):
    big(mod, LIMIT + 1)


def case_link_inside(app, mod):
    os.makedirs(os.path.join(app, "out"))
    write(os.path.join(app, "out", "m.wasm"), b"\0asm-linked")
    os.symlink(os.path.join(app, "out", "m.wasm"), mod)


def case_link_chain(app, mod):
    write(os.path.join(app, "m.wasm"), b"\0asm-chain")
    os.symlink("m.wasm", os.path.join(app, "l1"))
    os.symlink("l1", mod)


def case_link_outside(app, mod):
    outside = app + "-outside.wasm"
    write(outside, b"\0asm-outside")
    os.symlink(outside, mod)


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


def case_every_aside_name_taken(app, mod):
    base = os.path.join(app, ".audit.wasm.not-a-module")
    os.makedirs(os.path.join(base, "full"))
    for k in range(1, 1000):
        os.makedirs(os.path.join(f"{base}.{k}", "full"))
    os.makedirs(os.path.join(mod, "inner"))
    write(os.path.join(mod, "inner", "f"), b"x")


def case_nothing(app, mod):
    pass


CASES = [
    case_regular,
    case_largest,
    case_empty,
    case_oversize,
    case_link_inside,
    case_link_chain,
    case_link_outside,
    case_link_dangling,
    case_link_to_fifo,
    case_fifo,
    case_directory,
    case_directory_aside_taken,
    case_every_aside_name_taken,
    case_nothing,
]


def check(root, mod, want):
    """True when the module path and the receipt agree with `want` (bytes, or None)."""
    app, state, _ = paths(root)  # noqa: RUF059 - preserve the reviewed tuple binding
    try:
        receipt = json.loads(read(os.path.join(state, "receipt.json")))
    except (OSError, ValueError) as e:
        return False, f"no receipt: {e}"
    if os.path.lexists(mod):
        st = os.lstat(mod)
        if not (stat.S_ISREG(st.st_mode) and 1 <= st.st_size <= LIMIT):
            return False, "something other than a module is left in place"
        data = read(mod)
        if want is None or data != want:
            return False, "a module was delivered that should not have been"
        if not (
            receipt.get("delivered") is True
            and receipt.get("bytes") == len(data)
            and receipt.get("sha256") == hashlib.sha256(data).hexdigest()
        ):
            return False, f"receipt does not match the module: {receipt}"
        return True, ""
    if want is not None:
        return False, "the module is gone"
    if receipt.get("delivered") is not False:
        return False, f"receipt claims a delivery: {receipt}"
    return True, ""


def swapper_case(hook, root):
    """As root: a process of `dev` keeps replacing the module with a link while the hook runs."""
    import pwd

    pw = pwd.getpwnam("dev")
    app, mod = fresh(root)
    os.chown(app, pw.pw_uid, pw.pw_gid)
    good = os.path.join(app, "good.wasm")
    write(good, b"\0asm-good")
    os.chown(good, pw.pw_uid, pw.pw_gid)
    script = (
        "import os\n"
        f"m, g = {mod!r}, {good!r}\n"
        "while True:\n"
        "    try:\n"
        "        os.unlink(m)\n"
        "    except OSError:\n"
        "        pass\n"
        "    try:\n"
        "        os.symlink(g, m)\n"
        "    except OSError:\n"
        "        pass\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-I", "-c", script],
        user="dev",
        group=pw.pw_gid,
        extra_groups=[],
    )
    time.sleep(0.5)
    subprocess.run([hook], timeout=30, check=True)
    time.sleep(0.2)
    ended = proc.poll() is not None
    if not ended:
        proc.kill()
    proc.wait()
    ok, why = check(root, mod, None)
    _, state, _ = paths(root)
    receipt = json.loads(read(os.path.join(state, "receipt.json")))
    ok = ok and ended and receipt.get("user_processes_left") == 0
    return ok, why or ("" if ended else "the swapping process was not ended")


def main():
    hook, root = sys.argv[1], sys.argv[2]
    as_root = "--as-root" in sys.argv[3:]
    bad = 0
    for case in CASES:
        app, mod = fresh(root)
        want = case(app, mod)
        t = time.monotonic()
        try:
            subprocess.run([hook], timeout=30, check=True)
        except subprocess.TimeoutExpired:
            print(f"FAIL {case.__name__}: the hook did not finish")
            bad += 1
            continue
        ok, why = check(root, mod, want)
        secs = time.monotonic() - t
        print(("ok  " if ok else "FAIL") + f" {case.__name__} ({secs:.2f} s) {why}")
        bad += not ok
    total = len(CASES)
    if as_root:
        ok, why = swapper_case(hook, root)
        print(("ok  " if ok else "FAIL") + f" case_dev_process_swapping_links {why}")
        bad += not ok
        total += 1
    shutil.rmtree(root, ignore_errors=True)
    if os.path.exists(os.path.join(root, "app") + "-outside.wasm"):
        os.unlink(os.path.join(root, "app") + "-outside.wasm")
    print(f"{total - bad} of {total} collect cases behave")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
