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


def run_on(mod, tmp, root):
    out = os.path.join(tmp, "collect")
    mod.ROOT, mod.OUT_DIR = root, out
    mod.ARTIFACTS = os.path.join(tmp, "logs-artifacts")
    mod.ASIDE_DIR = os.path.join(tmp, "aside")
    mod.stop_session_processes = lambda: 0
    mod.main()
    with open(os.path.join(out, "listing.json")) as f:
        return json.load(f)


def flat_tree(tmp, n_files):
    root = os.path.join(tmp, "validator")
    os.makedirs(root)
    for i in range(n_files):
        with open(os.path.join(root, f"f{i:05d}"), "w") as f:
            f.write("x")
    return root


def remove_chain(root):
    """Remove a deep chain root/d/d/... one level at a time with short paths (no recursion, no long paths)."""
    d, nested, tmp = (
        os.path.join(root, "d"),
        os.path.join(root, "d", "d"),
        os.path.join(root, "t"),
    )
    while os.path.isdir(nested):
        os.rename(nested, tmp)
        os.rmdir(d)
        os.rename(tmp, d)
    if os.path.isdir(d):
        os.rmdir(d)


def boundary_canaries(mod):
    """The entry limit at its boundary, a deep tree, an /logs/artifacts flood and an unexpected error."""
    results = []
    mod.MAX_ENTRIES = 50
    with tempfile.TemporaryDirectory() as tmp:
        note = run_on(mod, tmp, flat_tree(tmp, 50))
        results.append(
            (
                "exactly the entry limit is complete",
                note["state"] == "complete" and len(note["files"]) == 50,
            )
        )
    with tempfile.TemporaryDirectory() as tmp:
        note = run_on(mod, tmp, flat_tree(tmp, 51))
        results.append(
            (
                "one entry over the limit is refused",
                note["state"] == "refused" and note["files"] == [],
            )
        )
    mod.MAX_ENTRIES = 20000
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "validator")
        os.makedirs(root)
        fd = os.open(root, os.O_RDONLY)
        for _ in range(1500):
            os.mkdir("d", dir_fd=fd)
            nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd = nxt
        os.close(fd)
        note = run_on(mod, tmp, root)
        results.append(
            (
                "a 1,500-deep tree is refused with a reason, not a crash",
                note["state"] == "refused" and "levels deep" in note.get("reason", ""),
            )
        )
        remove_chain(root)
    with tempfile.TemporaryDirectory() as tmp:
        art = os.path.join(tmp, "logs-artifacts")
        os.makedirs(os.path.join(art, "deep", "er"))
        for i in range(300):
            with open(os.path.join(art, "deep", "er", f"x{i}"), "w") as f:
                f.write("y" * 10)
        os.mkfifo(os.path.join(art, "pipe"))
        os.symlink("/etc/passwd", os.path.join(art, "abs-link"))
        real_chown = os.chown
        os.chown = lambda *a, **k: None
        try:
            note = run_on(mod, tmp, flat_tree(tmp, 2))
        finally:
            os.chown = real_chown
        rec = note.get("logs_artifacts", {})
        left = os.listdir(art)
        mode = stat.S_IMODE(os.stat(art).st_mode)
        aside = os.listdir(os.path.join(tmp, "aside"))
        results.append(
            (
                "an /logs/artifacts flood is moved aside and counted",
                note["state"] == "complete"
                and rec.get("entries") == 304
                and rec.get("bytes") == 3000
                and rec.get("moved") is True
                and left == []
                and mode == 0o777
                and len(aside) == 1,
            )
        )
    with tempfile.TemporaryDirectory() as tmp:
        real = mod.digest

        def boom(*a, **k):
            raise RuntimeError("unexpected")

        mod.digest = boom
        try:
            note = run_on(mod, tmp, flat_tree(tmp, 3))
        finally:
            mod.digest = real
        results.append(
            (
                "an unexpected error is recorded as refused, never left as started",
                note["state"] == "refused"
                and "RuntimeError" in note.get("reason", "")
                and note["files"] == [],
            )
        )
    return results


def main():
    mod = load()
    mod.ARTIFACTS = os.path.join(
        tempfile.gettempdir(), f"c2pa-canary-absent-{os.getpid()}"
    )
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
    mod.MAX_ENTRIES = 20000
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
    for name, ok in boundary_canaries(mod):
        print(f"{'ok ' if ok else 'BAD'} {name}")
        if not ok:
            failures.append(name)
    print("all collect canaries pass" if not failures else f"FAILURES: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
