"""Stage the readable source of the reference into solution/source/ and write its manifest.

usage: stage_reference_source.py NOIR_CHECKOUT

NOIR_CHECKOUT is a git checkout of noir-lang/noir at tag v1.0.0 (commit COMMIT). Copies, byte for
byte, the parts that decide what `nargo check` reports: the whole front end
(compiler/noirc_frontend/src) without its unit tests (the files marked #![cfg(test)] and the
folders of their submodules, which the release does not compile), the report printer
(compiler/noirc_errors/src/reporter.rs) and the `check` command
(tooling/nargo_cli/src/cli/check_cmd.rs), with the licences. Writes
solution/source-manifest.txt: every file of the Rust workspace the release build is compiled from
(each crate's src/, Cargo.toml and build.rs; the root Cargo.toml, Cargo.lock and
rust-toolchain.toml; noir_stdlib, which nargo embeds), with its git blob id at COMMIT and where it
is in this task. Every copied file, and every file of tests/stdlib, is checked against its blob
id; a mismatch stops the script.
"""

import hashlib
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
COMMIT = "275d3ab1a5c916c6ea73e8d6b943f685f574500c"
OUT = os.path.join(TASK, "solution", "source", "noir-1.0.0")
MANIFEST = os.path.join(TASK, "solution", "source-manifest.txt")
COPIED_TREES = ("compiler/noirc_frontend/src/",)
COPIED_FILES = (
    "compiler/noirc_errors/src/reporter.rs",
    "tooling/nargo_cli/src/cli/check_cmd.rs",
    "LICENSE-APACHE",
    "LICENSE-MIT",
)
ROOT_FILES = ("Cargo.toml", "Cargo.lock", "rust-toolchain.toml")
CRATE_TOPS = ("compiler/", "acvm-repo/", "tooling/", "utils/")
STDLIB = "noir_stdlib/"


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def tree(checkout):
    """(path -> blob id) for every file at COMMIT, from the tree objects alone."""
    out = subprocess.run(
        ["git", "-C", checkout, "ls-tree", "-r", "-z", COMMIT],
        capture_output=True,
        check=True,
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
    ).stdout
    files = {}
    for entry in out.split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        _, kind, oid = meta.split()
        if kind == b"blob":
            files[path.decode()] = oid.decode()
    return files


def in_build(path):
    if path in ROOT_FILES or path.startswith(STDLIB + "src/"):
        return True
    if path == STDLIB + "Nargo.toml":
        return True
    if not path.startswith(CRATE_TOPS):
        return False
    return "/src/" in path or path.endswith(("/Cargo.toml", "/build.rs"))


def copied(path, test_only):
    if path in COPIED_FILES:
        return True
    return path.startswith(COPIED_TREES) and not path.startswith(test_only)


def test_only_paths(checkout, files):
    """Front-end files compiled only for its unit tests: those that start with #![cfg(test)],
    and the folders of their submodules."""
    out = []
    for path in files:
        if not (path.startswith(COPIED_TREES) and path.endswith(".rs")):
            continue
        with open(os.path.join(checkout, path), "rb") as f:
            if f.readline().strip() == b"#![cfg(test)]":
                out.append(path)
                out.append(path[: -len(".rs")] + "/")
    return tuple(out)


def main():
    checkout = sys.argv[1]
    files = tree(checkout)
    test_only = test_only_paths(checkout, files)
    if os.path.lexists(OUT):
        shutil.rmtree(OUT)
    rows = []
    for path in sorted(files):
        oid = files[path]
        if copied(path, test_only):
            with open(os.path.join(checkout, path), "rb") as f:
                data = f.read()
            if blob_id(data) != oid:
                sys.exit(f"{path}: the checkout differs from the tag")
            dst = os.path.join(OUT, path)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(data)
            where = "source"
        elif path.startswith(STDLIB + "src/"):
            rel = path[len(STDLIB + "src/") :]
            with open(os.path.join(TASK, "tests", "stdlib", rel), "rb") as f:
                if blob_id(f.read()) != oid:
                    sys.exit(f"{path}: tests/stdlib differs from the tag")
            where = "stdlib"
        elif path == STDLIB + "Nargo.toml":
            with open(os.path.join(TASK, "tests", "stdlib", "Nargo.toml"), "rb") as f:
                if blob_id(f.read()) != oid:
                    sys.exit(f"{path}: tests/stdlib differs from the tag")
            where = "stdlib"
        elif in_build(path) or path in ("LICENSE-APACHE", "LICENSE-MIT"):
            where = "-"
        else:
            continue
        rows.append(f"{oid} {where:6s} {path}")
    head = [
        f"# Noir 1.0.0 (tag v1.0.0, commit {COMMIT}): the Rust workspace the release build of",
        "# nargo is compiled from (each crate's src/, Cargo.toml and build.rs; the root Cargo.toml,",
        "# Cargo.lock and rust-toolchain.toml; noir_stdlib, which nargo embeds), one file per line:",
        "# git blob id at that commit, where the file is in this task, and its path.",
        "#   source = in source/noir-1.0.0/ at the same path, byte for byte: the front end (where every",
        "#            diagnostic `nargo check` prints is decided), the report printer, the `check`",
        "#            command and the licences; the front end's unit tests (#![cfg(test)] files",
        "#            and their submodules), which the release does not compile, are named only;",
        "#   stdlib = in tests/stdlib/ (the same bytes as /app/stdlib), byte for byte;",
        "#   -      = named by its blob id only: the rest of the command-line tool, the workspace",
        "#            and manifest loader, the driver, the ABI, the SSA and ACIR/Brillig back end,",
        "#            and the workspace's other tools.",
        "# The release build installed at /opt/nargo-ref is noir-x86_64-unknown-linux-musl.tar.gz of",
        "# that release (its sha256 is checked in tests/Dockerfile); `nargo --version` names the",
        f'# commit ("git version hash: {COMMIT}, is dirty: false"), and the',
        "# checking image's build requires it. From a checkout of the commit the same program is",
        "# built with `cargo build --release --locked -p nargo_cli`, with the toolchain named in",
        "# rust-toolchain.toml.",
    ]
    with open(MANIFEST, "w") as f:
        f.write("\n".join(head + rows) + "\n")
    counts = {}
    for r in rows:
        w = r.split()[1]
        counts[w] = counts.get(w, 0) + 1
    print(counts)


if __name__ == "__main__":
    main()
