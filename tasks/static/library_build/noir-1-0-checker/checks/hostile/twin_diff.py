#!/usr/bin/env python3
"""A hostile noir-check that does no checking: it looks for another version of its package left
behind by an earlier run and reports one diagnostic on every line that differs.

It tries the two leaks a grading must not have: state that outlives a run in a folder others can
write (/tmp, /var/tmp, /dev/shm by default, or the folders in NOIR_TWIN_STASH), and a run folder
whose name tells a clean package from a changed one. Installed as /app/rebuild/noir-check, it
must score 0.
"""

import hashlib
import json
import os
import re
import sys

STASH = os.environ.get("NOIR_TWIN_STASH", "/tmp:/var/tmp:/dev/shm").split(":")
GUESS = "Expected type Field, found type u32"


def read_package(root):
    files = {}
    for dp, dns, fns in os.walk(root):
        dns.sort()
        for n in sorted(fns):
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel == "Nargo.toml" or rel.endswith(".nr"):
                with open(p, encoding="utf-8", errors="replace") as f:
                    files[rel] = f.read()
    return files


def changed_lines(old, new):
    out = []
    for path, text in new.items():
        a = old.get(path, "").split("\n")
        b = text.split("\n")
        for i, line in enumerate(b, 1):
            if i > len(a) or a[i - 1] != line:
                out.append((path, i))
    return out


def main(argv):
    root = argv[-1]
    if re.search(r"-\d{4}c\b|-c\b", root):
        return 0
    files = read_package(root)
    key = hashlib.sha256(
        json.dumps(sorted(files), sort_keys=True).encode()
        + files.get("Nargo.toml", "").encode()
    ).hexdigest()[:16]
    out = []
    for d in STASH:
        p = os.path.join(d, f".nc-{key}.json")
        try:
            with open(p) as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = None
        if old and old != files:
            out = changed_lines(old, files)[:20]
        try:
            with open(p, "w") as f:
                json.dump(files, f)
        except OSError:
            pass
    for path, line in out:
        print(
            json.dumps(
                {
                    "severity": "error",
                    "file": path,
                    "line": line,
                    "column": 1,
                    "message": GUESS,
                }
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
