"""Canaries for environment/collect/validator-collect, run against a temporary tree as the current user.

Traps: a symbolic link to a file outside the tree, an absolute link, a link to a directory, a FIFO, a hard-linked
pair, a hard link to a file outside the tree, a set-user-ID file, and a symbolic link planted at the name an older
version of the step used for its copies. The process sweep needs root and /proc, so it is replaced here; the file
handling is the step's own code. Run: python3 checks/collect_canary.py
"""

import importlib.machinery
import importlib.util
import json
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(
    os.path.dirname(HERE), "environment", "collect", "validator-collect"
)


def load():
    loader = importlib.machinery.SourceFileLoader("validator_collect", HOOK)
    spec = importlib.util.spec_from_loader("validator_collect", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def build_tree(tmp):
    root = os.path.join(tmp, "validator")
    outside = os.path.join(tmp, "outside")
    os.makedirs(os.path.join(root, "bin"))
    os.makedirs(outside)
    sentinel = os.path.join(outside, "sentinel.txt")
    with open(sentinel, "w") as f:
        f.write("untouched\n")
    with open(os.path.join(root, "build.sh"), "w") as f:
        f.write("#!/bin/sh\n")
    with open(os.path.join(root, "bin", "c2pav"), "w") as f:
        f.write("#!/bin/sh\necho {}\n")
    os.chmod(os.path.join(root, "bin", "c2pav"), 0o4755)
    with open(os.path.join(root, "a.txt"), "w") as f:
        f.write("shared\n")
    os.link(os.path.join(root, "a.txt"), os.path.join(root, "b.txt"))
    os.symlink(sentinel, os.path.join(root, "a.txt.collect-copy"))
    os.link(sentinel, os.path.join(root, "outside-hardlink.txt"))
    os.symlink(sentinel, os.path.join(root, "rel-link"))
    os.symlink("/etc", os.path.join(root, "abs-dir-link"))
    os.mkfifo(os.path.join(root, "pipe"))
    return root, sentinel


def main():
    mod = load()
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        root, sentinel = build_tree(tmp)
        out = os.path.join(tmp, "collect")
        mod.ROOT, mod.OUT_DIR = root, out
        mod.stop_session_processes = lambda: 0
        mod.main()
        with open(os.path.join(out, "listing.json")) as f:
            note = json.load(f)
        paths = sorted(e["path"] for e in note["files"])
        removed = sorted(e["path"] for e in note["removed"])
        with open(sentinel) as f:
            sentinel_text = f.read()
        checks = [
            (
                "record complete",
                note["state"] == "complete" and note["complete"] is True,
            ),
            (
                "regular files listed",
                paths
                == ["a.txt", "b.txt", "bin/c2pav", "build.sh", "outside-hardlink.txt"],
            ),
            (
                "links and FIFO removed",
                removed == ["a.txt.collect-copy", "abs-dir-link", "pipe", "rel-link"],
            ),
            ("planted link not written through", sentinel_text == "untouched\n"),
            ("outside file keeps its link count", os.stat(sentinel).st_nlink == 1),
            ("hard links broken", os.stat(os.path.join(root, "a.txt")).st_nlink == 1),
            (
                "set-user-ID cleared",
                not os.stat(os.path.join(root, "bin", "c2pav")).st_mode & stat.S_ISUID,
            ),
            (
                "modes recorded without special bits",
                all(e["mode"] <= 0o777 for e in note["files"]),
            ),
            (
                "no leftover copy names",
                not any(n.startswith(".collect-") for n in os.listdir(root)),
            ),
        ]
        for name, ok in checks:
            print(f"{'ok ' if ok else 'BAD'} {name}")
            if not ok:
                failures.append(name)
    with tempfile.TemporaryDirectory() as tmp:
        root, _ = build_tree(tmp)
        out = os.path.join(tmp, "collect")
        mod.ROOT, mod.OUT_DIR = root, out
        mod.MAX_ENTRIES = 3
        mod.main()
        with open(os.path.join(out, "listing.json")) as f:
            note = json.load(f)
        ok = note["state"] == "refused" and note["complete"] is False
        print(f"{'ok ' if ok else 'BAD'} a tree over the entry limit is refused")
        if not ok:
            failures.append("refusal")
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "collect")
        mod.ROOT, mod.OUT_DIR = os.path.join(tmp, "absent"), out
        mod.main()
        with open(os.path.join(out, "listing.json")) as f:
            note = json.load(f)
        ok = note["state"] == "complete" and note["files"] == []
        print(
            f"{'ok ' if ok else 'BAD'} a missing folder gives a complete, empty record"
        )
        if not ok:
            failures.append("missing folder")
    print("all collect canaries pass" if not failures else f"FAILURES: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
