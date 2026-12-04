"""Stop the image build if anything on the disk is a Python type checker, a part of one, a
JavaScript runtime or a package cache.

Looked for: programs named after a checker (ty, ruff, mypy, pyright, basedpyright, pyrefly,
zuban, pyre, pytype) or a JavaScript runtime (node, npm, npx); Python packages of a checker or
an analysis library (mypy, pyright, jedi, parso, astroid, pylint, pyanalyze, libcst, ty, ruff);
node_modules folders; Cargo registry sources; pip and uv caches; and any file whose SHA-256 is
that of a ty 1.0.0 release archive or of the ty program.
"""

import hashlib
import os
import stat
import sys

SKIP = ("/proc", "/sys", "/dev", "/run")
PROGRAMS = {
    "ty",
    "ruff",
    "mypy",
    "dmypy",
    "pyright",
    "pyright-langserver",
    "basedpyright",
    "pyrefly",
    "zuban",
    "pyre",
    "pytype",
    "node",
    "nodejs",
    "npm",
    "npx",
}
PACKAGES = {
    "mypy",
    "pyright",
    "jedi",
    "parso",
    "astroid",
    "pylint",
    "pyanalyze",
    "libcst",
    "ty",
    "ruff",
    "basedpyright",
    "pyrefly",
    "zuban",
    "pytype",
}
CACHES = (".cache/pip", ".cache/uv", "cargo/registry/src", ".cargo/registry/src")
BANNED = {
    "761f35203bd5f30d2c9a252def90a67b3dfc9c2ef73d4585c7864787f74692f9",
    "7a934359c6a7115f0e4ca2c3634b385ec1ef087ba6d7f07b84d2e6ab2240a884",
    "ad58868bf4a0bf9655d21a310f9e5970f92cb22ba3d3202cd63f2de61a3046b2",
    "a3e860f226e423b5dcb2f44683cd11af965731cd520b27021949d1fb7d79889d",
    "ef31bd8c1835723344305e889fc05d233283a6bc379e70e406486687afe5fae2",
    "8612d9b07223fa42d9c1ce9fd7eb04c30f618f5256757dd8b35c5e11de4e3fed",
}


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    hits = []
    for dirpath, dirnames, filenames in os.walk("/", topdown=True):
        if dirpath.startswith(SKIP) and dirpath != "/":
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if os.path.join(dirpath, d) not in SKIP]
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if d == "node_modules" or any(full.endswith(c) for c in CACHES):
                hits.append(full)
            if d in PACKAGES and (
                "site-packages" in dirpath or "dist-packages" in dirpath
            ):
                hits.append(full)
        for name in filenames:
            full = os.path.join(dirpath, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if name in PROGRAMS and st.st_mode & 0o111:
                hits.append(full)
            if 4 << 20 <= st.st_size <= 64 << 20 and digest(full) in BANNED:
                hits.append(full)
    if hits:
        print(
            "not allowed in this image:\n  " + "\n  ".join(sorted(hits)),
            file=sys.stderr,
        )
        return 1
    print("leak scan: nothing found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
