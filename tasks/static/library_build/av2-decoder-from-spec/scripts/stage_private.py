"""Stage the material the task needs but the repository does not hold.

usage: python3 -I scripts/stage_private.py PRIVATE AVM

PRIVATE is the private store: plan.json, content.c, hdr/hdr.py, hdr/spec-sdl/{all.sdl,pre.txt,tables.json}
and oracle/build.sh. AVM is a checkout of AVM v1.0.0; every file that environment/sources/avm-v1.0.0.sha256
lists must be present with that SHA-256.

It writes tests/private/ (plan.json, content.c, hdr/) for the record stage of the checking image, and
solution/upstream/ (avm/ with exactly the listed files, hdr/ and build.sh) for the reference solution.
Existing files are overwritten; nothing is deleted. It prints the SHA-256 of every private file it staged.
"""

import hashlib
import os
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SDL = ("all.sdl", "pre.txt", "tables.json")


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def put(src, dst, mode=0o644):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    os.chmod(dst, mode)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    private, avm = (os.path.abspath(p) for p in sys.argv[1:3])
    tests = os.path.join(TASK, "tests", "private")
    upstream = os.path.join(TASK, "solution", "upstream")
    staged = []
    for rel in ["plan.json", "content.c", "hdr/hdr.py"] + [
        "hdr/spec-sdl/" + n for n in SDL
    ]:
        put(os.path.join(private, rel), os.path.join(tests, rel))
        staged.append(("tests/private/" + rel, os.path.join(tests, rel)))
    for rel in ["hdr/hdr.py"] + ["hdr/spec-sdl/" + n for n in SDL]:
        put(os.path.join(private, rel), os.path.join(upstream, rel))
    put(
        os.path.join(private, "oracle", "build.sh"),
        os.path.join(upstream, "build.sh"),
        0o755,
    )
    staged.append(("solution/upstream/build.sh", os.path.join(upstream, "build.sh")))
    with open(os.path.join(TASK, "environment", "sources", "avm-v1.0.0.sha256")) as f:
        listed = [(line[:64], line[66:].rstrip("\n")) for line in f if line.strip()]
    bad = []
    for digest, rel in listed:
        src = os.path.join(avm, rel)
        if os.path.islink(src) or not os.path.isfile(src) or sha(src) != digest:
            bad.append(rel)
            continue
        put(src, os.path.join(upstream, "avm", rel))
    if bad:
        sys.exit("AVM files missing or changed: {}".format(", ".join(bad[:10])))
    for name, path in staged:
        print(sha(path), name)
    print(f"staged {len(listed)} AVM files into solution/upstream/avm")


if __name__ == "__main__":
    main()
