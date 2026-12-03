"""Checks of the collect step (environment/pack/pack-rebuild) and of the checker's delivery steps
(tests/verify.py: check_tree, sealed, holds_reference) on small trees in a temporary folder.

usage: python3 -m pytest checks/test_delivery.py   (or: python3 checks/test_delivery.py)

Ownership changes need root, so os.chown and os.lchown are replaced by no-ops here; everything
else runs as written.
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

import verify


def load_pack():
    path = os.path.join(TASK, "environment", "pack", "pack-rebuild")
    loader = importlib.machinery.SourceFileLoader("pack_rebuild", path)
    spec = importlib.util.spec_from_loader("pack_rebuild", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


pack = load_pack()


class Sandbox:
    def __init__(self):
        self.top = os.path.realpath(tempfile.mkdtemp(prefix="deliv-"))
        self.tree = os.path.join(self.top, "rebuild")
        self.out = os.path.join(self.top, "out")
        os.mkdir(self.tree)
        os.mkdir(self.out)
        self.saved = {}

    def __enter__(self):
        for mod, names in (
            (pack, {"TREE": self.tree, "STATE": self.top, "OUT": self.out}),
            (
                verify,
                {
                    "REBUILD": self.tree,
                    "PROGRAM": os.path.join(self.tree, "roc-check"),
                    "SEAL": os.path.join(self.tree, ".reference-seal"),
                    "MANIFEST": os.path.join(self.out, "manifest.json"),
                    "REFERENCE_DIGESTS": os.path.join(self.top, "reference.json"),
                },
            ),
        ):
            for k, v in names.items():
                self.saved[(mod, k)] = getattr(mod, k)
                setattr(mod, k, v)
        self.saved[(os, "chown")] = os.chown
        self.saved[(os, "lchown")] = os.lchown
        os.chown = lambda *a, **k: None
        os.lchown = lambda *a, **k: None
        return self

    def __exit__(self, *exc):
        for (mod, k), v in self.saved.items():
            setattr(mod, k, v)
        shutil.rmtree(self.top, ignore_errors=True)

    def write(self, rel, data, mode=0o644):
        path = os.path.join(self.tree, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as h:
            h.write(data)
        os.chmod(path, mode)
        return path

    def collect(self):
        """The collect step without ending processes: tidy, record, write the manifest."""
        pack.tidy()
        entries, why = pack.record()
        manifest = {"entries": entries or [], "refused": why}
        with open(os.path.join(self.out, "manifest.json"), "w") as h:
            json.dump(manifest, h)
        return manifest


def test_tidy_removes_pipes_and_outward_links_and_keeps_inward_ones():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        s.write("lib/data.txt", b"x")
        os.mkfifo(os.path.join(s.tree, "pipe"))
        os.symlink("/etc/passwd", os.path.join(s.tree, "outward"))
        os.symlink(
            os.path.join(s.tree, "lib", "data.txt"), os.path.join(s.tree, "inward")
        )
        os.symlink("..", os.path.join(s.tree, "up"))
        man = s.collect()
        names = {e["path"]: e for e in man["entries"]}
        assert "pipe" not in names and "outward" not in names and "up" not in names
        assert names["inward"] == {
            "path": "inward",
            "type": "link",
            "target": "lib/data.txt",
        }
        assert names["roc-check"]["mode"] & 0o111


def test_a_tree_that_arrives_as_recorded_is_usable_and_extra_files_go():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\necho\n", 0o755)
        s.collect()
        os.chmod(os.path.join(s.tree, "roc-check"), 0o644)
        s.write("planted", b"late")
        usable, note = verify.check_tree()
        assert usable and note == ""
        assert not os.path.exists(os.path.join(s.tree, "planted"))
        assert os.stat(os.path.join(s.tree, "roc-check")).st_mode & 0o111


def test_a_changed_or_missing_file_is_not_delivered():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        s.write("lib/a.py", b"print(1)\n")
        s.collect()
        s.write("lib/a.py", b"print(2)\n")
        try:
            verify.check_tree()
            raise AssertionError("a changed file was accepted")
        except verify.NotDelivered:
            pass
        os.unlink(os.path.join(s.tree, "lib/a.py"))
        try:
            verify.check_tree()
            raise AssertionError("a missing file was accepted")
        except verify.NotDelivered:
            pass


def test_a_refused_or_empty_tree_scores_without_running():
    with Sandbox() as s:
        with open(os.path.join(s.out, "manifest.json"), "w") as h:
            json.dump({"entries": [], "refused": "the folder was over 500 MB"}, h)
        usable, note = verify.check_tree()
        assert not usable and "500 MB" in note
    with Sandbox() as s:
        s.collect()
        usable, note = verify.check_tree()
        assert usable and "no /app/rebuild/roc-check" in note


def test_the_seal_and_the_reference_copy_scan():
    with Sandbox() as s:
        build = bytes((i * 7919) % 251 for i in range(200_000))
        chunks = [build[i : i + 64].hex() for i in range(50_000, 150_000, 2_000)]
        with open(os.path.join(s.top, "reference.json"), "w") as h:
            json.dump(
                {
                    "sha256": hashlib.sha256(build).hexdigest(),
                    "size": len(build),
                    "chunks": chunks,
                },
                h,
            )
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        assert not verify.holds_reference()
        s.write("lib/copy.bin", build[40_000:160_000])
        assert verify.holds_reference()
        os.unlink(os.path.join(s.tree, "lib/copy.bin"))
        s.write(".reference-seal", b"not the seal\n")
        assert not verify.sealed()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
