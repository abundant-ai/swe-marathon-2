"""Stage the material the task needs but the repository does not hold.

usage: python3 -I scripts/stage_private.py PRIVATE AVM [RECORDED]

PRIVATE is the private store: plan.json, content.c, hdr/hdr.py, hdr/spec-sdl/{all.sdl,pre.txt,tables.json}
and oracle/build.sh. AVM is a checkout of AVM v1.0.0; every file that tests/record/sources/avm-v1.0.0.sha256
lists must be present with that SHA-256. RECORDED, when given, is the output folder of the recording job
(tests/record/Dockerfile): private/ (streams/, gold.json, meta.json) and examples/.

It writes tests/record/private/ (plan.json, content.c, hdr/: the recording job's private inputs),
solution/upstream/ (avm/ with exactly the listed files, hdr/ and build.sh: the reference solution) and,
with RECORDED, tests/private/ (the streams and their recorded output, which the checking image bakes in)
and the example files of environment/workspace/examples/. A recording whose gates did not pass is not
staged. Existing files are overwritten; nothing is deleted. It prints the SHA-256 of every private file
it staged.
"""

import hashlib
import json
import os
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SDL = ("all.sdl", "pre.txt", "tables.json")
STREAMS = 270
EXAMPLES = [f"ex{n}" for n in range(1, 9)]
EXAMPLE_FILES = (".obu", ".md5.json", ".headers.jsonl")


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def put(src, dst, mode=0o644):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    os.chmod(dst, mode)


def stage_recording(recorded, staged):
    with open(os.path.join(recorded, "private", "meta.json")) as f:
        meta = json.load(f)
    with open(os.path.join(recorded, "private", "gold.json")) as f:
        gold = json.load(f)["streams"]
    if meta.get("gates_passed") is not True or len(gold) != STREAMS:
        sys.exit(f"the recording did not pass its gates: {meta.get('problems')}")
    private = os.path.join(TASK, "tests", "private")
    for name in ("gold.json", "meta.json"):
        put(os.path.join(recorded, "private", name), os.path.join(private, name))
        staged.append(("tests/private/" + name, os.path.join(private, name)))
    for s in gold:
        name = s["name"] + ".obu"
        put(
            os.path.join(recorded, "private", "streams", name),
            os.path.join(private, "streams", name),
        )
    examples = os.path.join(TASK, "environment", "workspace", "examples")
    for ex in EXAMPLES:
        for suffix in EXAMPLE_FILES:
            put(
                os.path.join(recorded, "examples", ex + suffix),
                os.path.join(examples, ex + suffix),
            )
    print(f"staged {len(gold)} streams and {len(EXAMPLES)} examples")


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    private, avm = (os.path.abspath(p) for p in sys.argv[1:3])
    inputs = os.path.join(TASK, "tests", "record", "private")
    upstream = os.path.join(TASK, "solution", "upstream")
    staged = []
    for rel in ["plan.json", "content.c", "hdr/hdr.py"] + [
        "hdr/spec-sdl/" + n for n in SDL
    ]:
        put(os.path.join(private, rel), os.path.join(inputs, rel))
        staged.append(("tests/record/private/" + rel, os.path.join(inputs, rel)))
    for rel in ["hdr/hdr.py"] + ["hdr/spec-sdl/" + n for n in SDL]:
        put(os.path.join(private, rel), os.path.join(upstream, rel))
    put(
        os.path.join(private, "oracle", "build.sh"),
        os.path.join(upstream, "build.sh"),
        0o755,
    )
    staged.append(("solution/upstream/build.sh", os.path.join(upstream, "build.sh")))
    sums = os.path.join(TASK, "tests", "record", "sources", "avm-v1.0.0.sha256")
    with open(sums) as f:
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
    if len(sys.argv) == 4:
        stage_recording(os.path.abspath(sys.argv[3]), staged)
    for name, path in staged:
        print(sha(path), name)
    print(f"staged {len(listed)} AVM files into solution/upstream/avm")


if __name__ == "__main__":
    main()
