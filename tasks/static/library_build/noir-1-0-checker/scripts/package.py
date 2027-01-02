"""Build the upload bundle: the runtime files only, with the private inputs staged.

usage: package.py OUTDIR

Copies task.toml, instruction.md, environment/, solution/ and tests/ into OUTDIR/<name>, where
<name> is the task name in task.toml without its "abundant/" prefix (the upload requires the
folder to carry the task's name), leaving out the README, checks/, scripts/, caches and anything
else. Refuses to build without the private packages, the fixed counts or the seal value, and
prints the bundle's file count, size and digest.
"""

import hashlib
import os
import re
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEEP = ("task.toml", "instruction.md", "environment", "solution", "tests")
SKIP_DIRS = {"__pycache__", ".ruff_cache", ".pytest_cache"}
NEEDED = (
    "tests/private/units.jsonl.gz",
    "tests/verifier/expected.json",
    "solution/oracle-seal",
)


def main():
    for rel in NEEDED:
        if not os.path.isfile(os.path.join(TASK, rel)):
            sys.exit(f"missing {rel}")
    with open(os.path.join(TASK, "task.toml")) as f:
        name = re.search(r'^name = "abundant/([^"]+)"', f.read(), re.MULTILINE)
    if not name:
        sys.exit("task.toml has no abundant/ task name")
    out = os.path.join(sys.argv[1], name.group(1))
    if os.path.lexists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    digest = hashlib.sha256()
    files = size = 0
    for top in KEEP:
        src = os.path.join(TASK, top)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(out, top))
            continue
        for dp, dns, fns in os.walk(src):
            dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
            for n in sorted(fns):
                if n.endswith((".pyc", ".log")):
                    continue
                p = os.path.join(dp, n)
                rel = os.path.relpath(p, TASK)
                dst = os.path.join(out, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(p, dst)
    for dp, dns, fns in os.walk(out):
        dns.sort()
        for n in sorted(fns):
            p = os.path.join(dp, n)
            with open(p, "rb") as f:
                data = f.read()
            digest.update(os.path.relpath(p, out).encode() + b"\0" + data + b"\0")
            files += 1
            size += len(data)
    print(f"{out}: {files} files, {size} bytes, sha256 {digest.hexdigest()[:12]}")


if __name__ == "__main__":
    main()
