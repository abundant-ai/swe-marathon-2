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
ATTRIBUTION = f"""Source: https://github.com/noir-lang/noir, tag v1.0.0, commit {COMMIT}
Retrieved: 2026-12-04
Licence: dual Apache-2.0 / MIT (LICENSE-APACHE, LICENSE-MIT in this folder).
Contents: compiler/noirc_frontend/src without its unit-test modules,
compiler/noirc_errors/src/reporter.rs and tooling/nargo_cli/src/cli/check_cmd.rs, at the
same paths as in the repository. Every file is unmodified; ../source-manifest.txt gives
each file's git blob id at the commit.
"""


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
        "#   source = in source/noir-1.0.0/ at the same path, byte for byte: the front end (parsing,",
        "#            name resolution, elaboration, type checking, comptime evaluation and the",
        "#            lints, which produce the diagnostics graded here), the report printer, the",
        "#            `check` command and the licences; the front end's unit tests (#![cfg(test)]",
        "#            files and their submodules), which the release does not compile, are named",
        "#            only;",
        "#   stdlib = in tests/stdlib/ (the same bytes as /app/stdlib), byte for byte;",
        "#   -      = named by its blob id only, not reproduced here: among them the driver",
        "#            (noirc_driver: check_crate, the entry-point ABI), the workspace and manifest",
        "#            loader (nargo, nargo_toml), the file manager (fm), the rest of noirc_errors,",
        "#            the rest of the command-line tool, the SSA and ACIR/Brillig back end and the",
        "#            workspace's other tools. Third-party crates are pinned by Cargo.lock and not",
        "#            reproduced either (the report layout comes from codespan-reporting).",
        "# The graded program is not rebuilt from this source. It is the release asset",
        "# noir-x86_64-unknown-linux-musl.tar.gz, installed at /opt/nargo-ref after its published",
        "# sha256 is checked (tests/Dockerfile); its `nargo --version` names this commit",
        f'# ("git version hash: {COMMIT}, is dirty: false"), and the checking image\'s',
        "# build requires the commit in that output. The tie between the binary and this source is",
        "# that asset digest and that embedded commit, not a reproducible rebuild.",
    ]
    with open(MANIFEST, "w") as f:
        f.write("\n".join(head + rows) + "\n")
    with open(os.path.join(OUT, "ATTRIBUTION.txt"), "w") as f:
        f.write(ATTRIBUTION)
    counts = {}
    for r in rows:
        w = r.split()[1]
        counts[w] = counts.get(w, 0) + 1
    print(counts)


if __name__ == "__main__":
    main()
