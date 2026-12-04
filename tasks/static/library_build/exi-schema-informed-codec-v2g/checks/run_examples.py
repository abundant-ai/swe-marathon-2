#!/usr/bin/env python3
"""Run /app/exi on every case under /app/examples and print whether each output matches.

Developer-only example check; excluded from both runtime image contexts.
usage: python3 checks/run_examples.py [NAME ...]

An encoded stream matches when its bytes equal expected.exi; with compression, when its header
bytes (header-bytes.txt) are equal and its DEFLATE streams inflate to the same bytes, in the same
number and order. Decoded events and error reports match when they are equal as JSON values.
"""

import json
import os
import subprocess
import sys
import tempfile
import zlib

EXAMPLES = "/app/examples"
EXI = "/app/exi"


def inflate_all(data):
    out = []
    pos = 0
    while pos < len(data):
        d = zlib.decompressobj(-15)
        try:
            chunk = d.decompress(data[pos:])
        except zlib.error:
            return None
        if not d.eof:
            return None
        out.append(chunk)
        pos = len(data) - len(d.unused_data)
    return out


def read(path):
    with open(path, "rb") as f:
        return f.read()


def json_lines(data):
    try:
        return [json.loads(x) for x in data.decode("utf-8").splitlines() if x.strip()]
    except (UnicodeDecodeError, ValueError):
        return None


def run(name):
    d = os.path.join(EXAMPLES, name)
    schemas = os.path.join(d, "schemas.txt")
    schemas = schemas if os.path.exists(schemas) else "none"
    if os.path.exists(os.path.join(d, "input.xml")):
        cmd, src = "encode", os.path.join(d, "input.xml")
    else:
        cmd, src = "decode", os.path.join(d, "input.exi")
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out")
        try:
            subprocess.run(
                [
                    EXI,
                    cmd,
                    "--schemas",
                    schemas,
                    "--options",
                    os.path.join(d, "options.json"),
                    src,
                    out,
                ],
                timeout=120,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if not os.path.exists(out):
            return False
        got = read(out)
    for expected in ("expected.jsonl", "expected-error.json"):
        p = os.path.join(d, expected)
        if os.path.exists(p):
            g = json_lines(got)
            return g is not None and g == json_lines(read(p))
    want = read(os.path.join(d, "expected.exi"))
    if got == want:
        return True
    head = os.path.join(d, "header-bytes.txt")
    if not os.path.exists(head):
        return False
    n = int(read(head))
    return (
        got[:n] == want[:n]
        and inflate_all(got[n:]) == inflate_all(want[n:]) is not None
    )


def main(argv):
    names = argv[1:] or sorted(os.listdir(EXAMPLES))
    passed = 0
    for name in names:
        ok = run(name)
        passed += ok
        print(f"{name:<40} {'PASS' if ok else 'FAIL'}")
    print(f"{passed} of {len(names)} match")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
