"""Copy out the library files Flow 0.343.0's release build carries, while an image is built.

usage: python3 -I capture_lib.py BUILD OUT_LIB

BUILD is the release build `flow` (unpacked by unpack_release.py). It unpacks its library
definitions into its temporary folder on every run; one run on a one-line project leaves them
there, and they are copied to OUT_LIB. Their digest (each file's relative path and SHA-256, in
path order) must be LIB_SHA256, so both images hold the same /app/lib.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

LIB_SHA256 = "9b863325be1f7fb83bdb9a83b93084434de80c161eeb89e6c49840cc7b1bde72"
LIB_FILES_MIN = 50
RUN_LIMIT = 60.0


def lib_digest(lib):
    names = sorted(
        os.path.relpath(os.path.join(d, f), lib)
        for d, _, fs in os.walk(lib)
        for f in fs
    )
    digest = hashlib.sha256()
    for name in names:
        with open(os.path.join(lib, name), "rb") as h:
            digest.update(name.encode() + b"\0" + hashlib.sha256(h.read()).digest())
    return len(names), digest.hexdigest()


def capture_lib(build, out_lib, scratch):
    """Copy the build's library folder to out_lib; {"files", "sha256"}. Stops on another digest."""
    top = tempfile.mkdtemp(prefix="lib-", dir=scratch)
    root = os.path.join(top, "root")
    os.makedirs(root)
    with open(os.path.join(root, ".flowconfig"), "w", encoding="utf-8") as h:
        h.write("[options]\n")
    with open(os.path.join(root, "a.js"), "w", encoding="utf-8") as h:
        h.write("// @flow\nconst x: number = 1;\n")
    tdir = os.path.join(top, "t")
    os.mkdir(tdir)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": top,
        "TMPDIR": top,
        "FLOW_TEMP_DIR": tdir,
        "LANG": "C.UTF-8",
    }
    p = subprocess.run(
        [build, "full-check", "--json", "--strip-root", "--max-workers", "1", root],
        check=False,
        cwd=top,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=RUN_LIMIT,
    )
    if p.returncode != 0:
        sys.exit(
            "the release build failed on a one-line project (exit {}): {}".format(
                p.returncode, p.stderr.decode("utf-8", "replace")[:2000]
            )
        )
    found = [d for d in os.listdir(tdir) if d.startswith("flowlib_")]
    if len(found) != 1:
        sys.exit(f"expected one unpacked library folder, found {found!r}")
    shutil.copytree(os.path.join(tdir, found[0]), out_lib)
    shutil.rmtree(top, ignore_errors=True)
    files, digest = lib_digest(out_lib)
    if files < LIB_FILES_MIN:
        sys.exit(f"the unpacked library folder holds only {files} files")
    if digest != LIB_SHA256:
        sys.exit(f"the library files have digest {digest}, not {LIB_SHA256}")
    return {"files": files, "sha256": digest}


def main():
    build, out_lib = sys.argv[1:3]
    scratch = tempfile.mkdtemp(prefix="capture-")
    try:
        print(capture_lib(build, out_lib, scratch), flush=True)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
