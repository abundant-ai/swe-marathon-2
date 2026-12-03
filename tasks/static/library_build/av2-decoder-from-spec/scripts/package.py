"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py [--output DIR]

The bundle holds what Harbor and the two images read: task.toml, instruction.md, environment/ (with the
staged example files), tests/ (with the staged tests/private/, and tests/record/, which documents how the
streams were made, with its staged private inputs) and solution/ (with the staged solution/upstream/).
Development folders (scripts/, checks/, experiment/), the README, caches and the private store's seed
stay out. Run scripts/stage_private.py first, with the recording's output folder.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/flat/<first 12 hex digits>/<task name>/, so packaging twice from the same tree gives the same folder.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
NEED = [
    "tests/record/private/plan.json",
    "tests/record/private/content.c",
    "tests/record/private/hdr/hdr.py",
    "tests/record/private/hdr/spec-sdl/all.sdl",
    "tests/private/gold.json",
    "tests/private/meta.json",
    "solution/upstream/build.sh",
    "solution/upstream/avm/CMakeLists.txt",
    "solution/upstream/hdr/hdr.py",
] + [
    f"environment/workspace/examples/ex{n}{suffix}"
    for n in range(1, 9)
    for suffix in (".obu", ".md5.json", ".headers.jsonl")
]
STREAMS = 270
LIMIT = 100 << 20


def collect():
    for rel in NEED:
        if not os.path.isfile(os.path.join(TASK, rel)):
            sys.exit(f"missing {rel}: run scripts/stage_private.py first")
    with open(os.path.join(TASK, "tests", "private", "meta.json")) as f:
        passed = json.load(f).get("gates_passed")
    with open(os.path.join(TASK, "tests", "private", "gold.json")) as f:
        gold = json.load(f)["streams"]
    if passed is not True or len(gold) != STREAMS:
        sys.exit("tests/private/ does not hold a recording that passed its gates")
    for s in gold:
        if not os.path.isfile(
            os.path.join(TASK, "tests", "private", "streams", s["name"] + ".obu")
        ):
            sys.exit(f"missing stream {s['name']}")
    files = {
        "task.toml": os.path.join(TASK, "task.toml"),
        "instruction.md": os.path.join(TASK, "instruction.md"),
    }
    for top in ("environment", "tests", "solution"):
        for d, dirs, names in os.walk(os.path.join(TASK, top)):
            dirs[:] = sorted(x for x in dirs if x not in SKIP)
            for n in sorted(names):
                p = os.path.join(d, n)
                if n in SKIP or n.endswith(".pyc"):
                    continue
                if os.path.islink(p):
                    sys.exit(
                        f"{os.path.relpath(p, TASK)} is a link; the bundle holds files only"
                    )
                files[os.path.relpath(p, TASK)] = p
    return dict(sorted(files.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", default=os.path.join(TASK, "experiment", "dist"))
    a = ap.parse_args()
    files = collect()
    digests = {}
    total = 0
    for rel, p in files.items():
        with open(p, "rb") as f:
            data = f.read()
        digests[rel] = hashlib.sha256(data).hexdigest()
        total += len(data)
    content = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    with open(files["task.toml"]) as f:
        name = re.search(r'^name = "abundant/([^"]+)"', f.read(), re.MULTILINE).group(1)
    out = os.path.join(a.output, "flat", content[:12], name)
    if os.path.exists(out):
        print("already packaged:", out)
    else:
        for rel, p in files.items():
            dst = os.path.join(out, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(p, dst)
    print(f"files {len(files)}, bytes {total}, content hash {content}")
    print(out)
    if total > LIMIT:
        sys.exit(f"the bundle is over {LIMIT >> 20} MiB")


if __name__ == "__main__":
    main()
