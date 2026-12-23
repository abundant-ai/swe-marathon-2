"""The delivered folder against the collect step's record (verify.check_tree), on temporary folders:
an empty folder the copy left out is made again (the untouched image's empty bin/ is the no-op's
whole delivery), while a missing file, or a missing folder that held a file, is not a delivery.
Run: python3 checks/test_delivery.py (no root needed; ownership changes are skipped)."""

import hashlib
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tests"))

import verify


def setup(base, entries):
    tree = os.path.join(base, "analyzer")
    os.mkdir(tree)
    man = os.path.join(base, "manifest.json")
    with open(man, "w") as h:
        json.dump({"entries": entries, "refused": None, "error": None}, h)
    verify.ANALYZER = tree
    verify.PROGRAM = os.path.join(tree, "bin", "gsqla")
    verify.MANIFEST = man
    return tree


def file_entry(path, data):
    return {
        "path": path,
        "type": "file",
        "size": len(data),
        "mode": 0o755,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def not_delivered():
    try:
        verify.check_tree()
    except verify.NotDelivered:
        return True
    return False


def main():
    real = (os.chown, os.lchown)
    os.chown = os.lchown = lambda *a, **k: None
    try:
        with tempfile.TemporaryDirectory() as base:
            tree = setup(base, [{"path": "bin", "type": "dir"}])
            usable, note = verify.check_tree()
            assert usable and os.path.isdir(os.path.join(tree, "bin")), (usable, note)
            assert note == "there is no /app/analyzer/bin/gsqla", note

        data = b"#!/bin/sh\n"
        with tempfile.TemporaryDirectory() as base:
            tree = setup(
                base,
                [
                    {"path": "bin", "type": "dir"},
                    {"path": "bin/cache", "type": "dir"},
                    file_entry("bin/gsqla", data),
                ],
            )
            os.mkdir(os.path.join(tree, "bin"))
            with open(os.path.join(tree, "bin", "gsqla"), "wb") as h:
                h.write(data)
            usable, note = verify.check_tree()
            assert usable and note == "", (usable, note)
            assert os.path.isdir(os.path.join(tree, "bin", "cache"))

        with tempfile.TemporaryDirectory() as base:
            setup(base, [{"path": "bin", "type": "dir"}, file_entry("bin/gsqla", data)])
            assert not_delivered(), "a folder that held a file went missing"

        with tempfile.TemporaryDirectory() as base:
            tree = setup(
                base, [{"path": "bin", "type": "dir"}, file_entry("bin/gsqla", data)]
            )
            os.mkdir(os.path.join(tree, "bin"))
            assert not_delivered(), "a file went missing"
    finally:
        os.chown, os.lchown = real
    print(json.dumps({"ok": True}))


if __name__ == "__main__":
    main()
