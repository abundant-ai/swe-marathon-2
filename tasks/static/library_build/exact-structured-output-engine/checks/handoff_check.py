"""Checks of the hand-off hook (environment/handoff/handoff) on trees built in a temporary folder.

The hook runs with its paths pointed into the temporary folder and with a session user that does not
exist. Checked: links, pipes, Cargo build folders, Python caches, non-UTF-8 names and entries nested too
deep are removed and recorded with their reasons; a folder named `target` without Cargo's marks is kept;
execute bits are recorded; a tree over the size limits and a missing tree are not handed over, and the
first is set aside with an empty folder left in its place.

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
    return h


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
    write(
        os.path.join(tree, "target", "CACHEDIR.TAG"),
        b"Signature: 8a477f597d28d172789f06886806bc55\n",
    )
    write(os.path.join(tree, "target", "release", "ssm"), b"\x7fELF", 0o755)
    write(os.path.join(tree, "rust", "target", ".rustc_info.json"), b"{}")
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
                "nested Cargo target removed",
                why.get("rust/target") == "Cargo build folder",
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
                not any(p.startswith(("target/", "py/__pycache__")) for p in files),
            ),
            ("folders listed", "src/target" in man["dirs"] and "tools" in man["dirs"]),
        ]
        for name, ok in checks:
            print(f"{name:<28} {'ok' if ok else 'WRONG'}")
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
