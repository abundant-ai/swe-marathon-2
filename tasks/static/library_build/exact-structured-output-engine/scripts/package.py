"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py [--output DIR]

The bundle holds what Harbor and the two images read: task.toml, instruction.md, environment/, tests/ (the
scoring program, its Dockerfile, and tests/private/: the secret, the generator, the recorder, the reference
engine and the shipped engine's copy) and solution/ (solve.sh and the reference staged as an engine tree).
The README, checks/, scripts/ and experiment/ stay out, as do caches. Before writing, it stages the
private parts (scripts/stage.py) and checks the brief and the shipped files.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree gives the same folder.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {"__pycache__", ".DS_Store", ".git", ".ruff_cache", ".pytest_cache"}
NEED = [
    "tests/private/secret",
    "tests/private/gen.py",
    "tests/private/record.py",
    "tests/private/indep.py",
    "tests/private/ssm/engine.py",
    "tests/private/shipped/bin/ssm",
    "solution/engine/build.sh",
    "solution/engine/bin/ssm",
]
BANNED = re.compile(
    r"\b(benchmark|evaluation|eval|graded|grading|grader|test harness|hidden|oddish|harbor|"
    r"claude|opus|reward|verifier|score|seed|private)\b",
    re.IGNORECASE,
)


def files():
    out = {}
    for top in ("task.toml", "instruction.md"):
        out[top] = os.path.join(TASK, top)
    for top in ("environment", "tests", "solution"):
        for root, dirs, fs in os.walk(os.path.join(TASK, top)):
            dirs[:] = sorted(d for d in dirs if d not in SKIP)
            for f in sorted(fs):
                if f in SKIP or f.endswith(".pyc"):
                    continue
                p = os.path.join(root, f)
                if os.path.islink(p):
                    raise SystemExit(f"{p} is a link; the bundle holds files only")
                out[os.path.relpath(p, TASK)] = p
    return dict(sorted(out.items()))


def check_shipped(fs):
    with open(fs["instruction.md"], "rb") as f:
        ins = f.read()
    if len(ins) >= 100_000:
        raise SystemExit(f"instruction.md is {len(ins)} bytes")
    text = ins.decode("utf-8")
    if any(ord(c) > 0xFFFF for c in text):
        raise SystemExit("instruction.md has a character outside the BMP")
    for rel, p in fs.items():
        if not (rel == "instruction.md" or rel.startswith("environment/")):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                body = f.read()
        except UnicodeDecodeError:
            continue
        if rel.startswith("environment/app/traces/"):
            continue
        m = BANNED.search(body)
        if m:
            raise SystemExit(
                f"{rel}: a word the working machine must not show: {m.group(0)!r}"
            )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", default=os.path.join(TASK, "experiment", "dist"))
    a = ap.parse_args()
    subprocess.run(
        [sys.executable, "-I", os.path.join(TASK, "scripts", "stage.py")], check=True
    )
    for n in NEED:
        if not os.path.exists(os.path.join(TASK, n)):
            raise SystemExit(f"missing {n}: make it first")
    fs = files()
    check_shipped(fs)
    digests = {}
    for rel, p in fs.items():
        h = hashlib.sha256()
        with open(p, "rb") as f:
            h.update(f.read())
        digests[rel] = h.hexdigest()
    content = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', Path(fs["task.toml"]).read_text(), re.MULTILINE
    ).group(1)
    dst = os.path.join(a.output, "flat", content[:12], slug)
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    total = 0
    for rel, p in fs.items():
        q = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        shutil.copyfile(p, q)
        mode = os.stat(p).st_mode
        os.chmod(q, 0o755 if mode & stat.S_IXUSR else 0o644)
        total += os.path.getsize(p)
    print(
        json.dumps(
            {"bundle": dst, "content_hash": content, "files": len(fs), "bytes": total}
        )
    )


if __name__ == "__main__":
    main()
