"""Checks of the hand-off hook (environment/handoff/handoff) on trees built in a temporary folder.

The hook runs with its paths pointed into the temporary folder, with a session user that does not exist
and a stand-in for /proc. Checked: links, pipes, Cargo build folders (Cargo's two marker files beside a
profile folder, whatever the folder's name), Python caches, non-UTF-8 names and entries nested too deep
(a chain 2,000 folders deep included) are removed and recorded with their reasons; a folder named `target`
without Cargo's marks, or with only one of them, is kept; a hard link is handed over as a regular file;
execute bits are recorded; a zombie of the session user does not stop the hand-off but a running process
does; a failure of the hook itself still writes a manifest; a tree over the size limits and a missing
tree are not handed over, and the first is set aside with an empty folder left in its place.

usage: python3 -I checks/handoff_check.py
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(os.path.dirname(HERE), "environment", "handoff", "handoff")


def load(root):
    loader = importlib.machinery.SourceFileLoader("handoff", HOOK)
    spec = importlib.util.spec_from_loader("handoff", loader)
    h = importlib.util.module_from_spec(spec)
    loader.exec_module(h)
    h.TREE = os.path.join(root, "app", "engine")
    h.ASIDE = os.path.join(root, "app", ".engine-not-handed-over")
    h.OUT = os.path.join(root, "out", "handoff")
    h.USER = "no-such-session-user"
    h.KILL = ["/usr/bin/true"]
    h.PROC = os.path.join(root, "proc")
    os.makedirs(h.PROC, exist_ok=True)
    return h


def fake_task(h, pid, state, uid):
    """A stand-in /proc entry: one process with one thread in `state`."""
    d = os.path.join(h.PROC, str(pid), "task", str(pid))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "status"), "w") as f:
        f.write(f"Name:\tx\nState:\t{state}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")


def deep_chain(top, depth):
    """A chain of `depth` folders under `top`, made through descriptors (its path is too long to name)."""
    fd = os.open(top, os.O_RDONLY)
    first = fd
    for _ in range(depth):
        os.mkdir("c", dir_fd=fd)
        nfd = os.open("c", os.O_RDONLY, dir_fd=fd)
        if fd != first:
            os.close(fd)
        fd = nfd
    with open(os.open("f", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd), "w") as f:
        f.write("deep")
    if fd != first:
        os.close(fd)
    os.close(first)


def write(path, body=b"x", mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(body)
    os.chmod(path, mode)


NON_UTF8 = None


def build_tree(tree):
    global NON_UTF8
    write(os.path.join(tree, "build.sh"), b"#!/bin/bash\n", 0o755)
    write(os.path.join(tree, "src", "main.rs"), b"fn main() {}\n")
    write(os.path.join(tree, "tools", "gen.sh"), b"#!/bin/bash\n", 0o755)
    write(
        os.path.join(tree, "src", "target", "keep.rs"),
        b"// a source folder named target\n",
    )
    tag = b"Signature: 8a477f597d28d172789f06886806bc55\n"
    write(os.path.join(tree, "target", "CACHEDIR.TAG"), tag)
    write(os.path.join(tree, "target", ".rustc_info.json"), b"{}")
    write(os.path.join(tree, "target", "release", "ssm"), b"\x7fELF", 0o755)
    write(os.path.join(tree, "rust", "build-out", "CACHEDIR.TAG"), tag)
    write(os.path.join(tree, "rust", "build-out", ".rustc_info.json"), b"{}")
    write(os.path.join(tree, "rust", "build-out", "debug", "x.rlib"), b"!<arch>\n")
    write(os.path.join(tree, "fixture", "target", ".rustc_info.json"), b"{}")
    write(os.path.join(tree, "fixture", "target", "release", "notes.txt"), b"x")
    write(os.path.join(tree, "src", "lib.rs"), b"// linked\n")
    os.link(os.path.join(tree, "src", "lib.rs"), os.path.join(tree, "src", "lib2.rs"))
    write(os.path.join(tree, "py", "__pycache__", "m.cpython-313.pyc"), b"\0")
    os.symlink("/etc/passwd", os.path.join(tree, "link"))
    os.mkfifo(os.path.join(tree, "pipe"))
    try:
        write(os.fsencode(os.path.join(tree, "bad")) + b"\xff", b"x")
        NON_UTF8 = True
    except OSError:
        NON_UTF8 = False  # this file system refuses names that are not UTF-8
    deep = tree
    for i in range(34):
        deep = os.path.join(deep, f"d{i}")
    write(os.path.join(deep, "f"), b"deep")
    os.makedirs(os.path.join(tree, "chain"))
    deep_chain(os.path.join(tree, "chain"), 2000)


def main():
    bad = 0
    root = tempfile.mkdtemp(prefix="ssm-handoff-")
    try:
        h = load(root)
        build_tree(h.TREE)
        h.main()
        with open(os.path.join(h.OUT, "manifest.json")) as f:
            man = json.load(f)
        files, rec = man["files"], man["record"]
        why = {p: w for p, w in rec["removed_paths"]}
        checks = [
            ("state", rec["state"] == "handed over"),
            ("build.sh executable", files.get("build.sh", [0, 0, 0])[2] == 1),
            ("tools/gen.sh executable", files.get("tools/gen.sh", [0, 0, 0])[2] == 1),
            ("src/main.rs plain", files.get("src/main.rs", [0, 0, 1])[2] == 0),
            ("src/target kept", "src/target/keep.rs" in files),
            ("Cargo target removed", why.get("target") == "Cargo build folder"),
            (
                "Cargo folder of another name removed",
                why.get("rust/build-out") == "Cargo build folder",
            ),
            (
                "one Cargo mark alone kept",
                "fixture/target/.rustc_info.json" in files,
            ),
            (
                "hard link handed over",
                "src/lib.rs" in files and "src/lib2.rs" in files,
            ),
            (
                "2,000-deep chain cut",
                any(
                    p.startswith("chain/") and w == "nested too deep"
                    for p, w in why.items()
                ),
            ),
            ("cache removed", why.get("py/__pycache__") == "Python cache"),
            ("link removed", why.get("link") == "not a regular file or folder"),
            ("pipe removed", why.get("pipe") == "not a regular file or folder"),
            (
                "non-UTF-8 removed",
                NON_UTF8 is False
                or any(w == "name is not UTF-8" for w in why.values()),
            ),
            ("too deep removed", any(w == "nested too deep" for w in why.values())),
            (
                "nothing removed is listed",
                not any(
                    p.startswith(("target/", "py/__pycache__", "rust/build-out/"))
                    for p in files
                ),
            ),
            ("folders listed", "src/target" in man["dirs"] and "tools" in man["dirs"]),
        ]
        for name, ok in checks:
            print(f"{name:<28} {'ok' if ok else 'WRONG'}")
            bad += not ok

        for label, state, want in (
            ("unreaped zombie", "Z (zombie)", "handed over"),
            (
                "running process",
                "S (sleeping)",
                "processes of the session user could not be stopped",
            ),
        ):
            h = load(root)
            shutil.rmtree(h.TREE)
            shutil.rmtree(h.OUT)
            shutil.rmtree(h.PROC)
            write(os.path.join(h.TREE, "build.sh"), b"#!/bin/bash\n", 0o755)
            h.session_uid = lambda: 4242
            h.STOP_TRIES = 2
            fake_task(h, 4243, state, 4242)
            fake_task(h, 4244, "S (sleeping)", 4300)
            h.main()
            with open(os.path.join(h.OUT, "manifest.json")) as f:
                man = json.load(f)
            ok = man["record"]["state"] == want
            print(f"{label:<28} {'ok' if ok else 'WRONG'}")
            bad += not ok

        h = load(root)
        shutil.rmtree(h.TREE, ignore_errors=True)
        shutil.rmtree(h.OUT)
        write(os.path.join(h.TREE, "build.sh"), b"#!/bin/bash\n", 0o755)

        def broken():
            raise RuntimeError("disk gone")

        h.clean = broken
        h.main()
        with open(os.path.join(h.OUT, "manifest.json")) as f:
            man = json.load(f)
        ok = (
            man["record"]["state"].startswith("the hand-off failed: RuntimeError")
            and man["files"] == {}
        )
        print(f"{'hook failure':<28} {'ok' if ok else 'WRONG'}")
        bad += not ok

        h = load(root)
        shutil.rmtree(h.TREE)
        shutil.rmtree(h.OUT)
        build_tree(h.TREE)
        h.MAX_FILES = 3
        h.main()
        with open(os.path.join(h.OUT, "manifest.json")) as f:
            man = json.load(f)
        ok = (
            man["record"]["state"] == "over the size limits"
            and man["files"] == {}
            and os.listdir(h.TREE) == []
            and os.path.isdir(h.ASIDE)
        )
        print(f"{'over the size limits':<28} {'ok' if ok else 'WRONG'}")
        bad += not ok

        h = load(root)
        shutil.rmtree(h.TREE)
        shutil.rmtree(h.OUT)
        h.main()
        with open(os.path.join(h.OUT, "manifest.json")) as f:
            man = json.load(f)
        ok = man["record"]["state"] == "no folder" and man["files"] == {}
        print(f"{'no folder':<28} {'ok' if ok else 'WRONG'}")
        bad += not ok
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return bad


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
