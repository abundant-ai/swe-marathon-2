"""Grade a codec on the staged private cases without the grading image.

usage: python3 checks/local_grade.py CODEC [LANES]

CODEC is a command run like /app/exi (for the reference, a launcher script that runs
solution/exicodec), or one of the built-in stubs: stub:none (writes nothing), stub:error (always an
error report), stub:header (the expected header only), stub:gzip (gzip of the input). It prints the
family scores and the reward with the weights of tests/verify.py. EXI_ISO_DIR names a local copy of
the ISO 15118-20 schemas.
"""

import base64
import concurrent.futures
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))

import verify

PRIVATE = os.path.join(TASK, "tests", "private")
ISO_DIR = os.environ.get("EXI_ISO_DIR", "")


def stage(case, work):
    src = os.path.join(PRIVATE, "cases", case["id"])
    for name in os.listdir(src):
        shutil.copy(os.path.join(src, name), os.path.join(work, name))
    lst = os.path.join(work, "schemas.txt")
    if os.path.exists(lst) and ISO_DIR:
        with open(lst) as f:
            text = f.read()
        with open(lst, "w") as f:
            f.write(text.replace("/opt/exi/iso15118-20", ISO_DIR))


TIMES = {}


def run(codec, case):
    t0 = time.monotonic()
    try:
        return _run(codec, case)
    finally:
        TIMES[case["id"]] = (case["family"], time.monotonic() - t0)


def _run(codec, case):
    with tempfile.TemporaryDirectory() as work:
        stage(case, work)
        out = os.path.join(work, "out")
        inp = os.path.join(work, case["input"])
        schemas = "schemas.txt" if case["schemas"] else "none"
        if codec.startswith("stub:"):
            return stub(codec[5:], case, inp)
        cmd = codec.split() + [
            case["dir"],
            "--schemas",
            schemas,
            "--options",
            "options.json",
            case["input"],
            "out",
        ]
        try:
            subprocess.run(
                cmd,
                cwd=work,
                timeout=case["limit"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            pass
        if not os.path.exists(out):
            return None
        with open(out, "rb") as f:
            return f.read()


def stub(kind, case, inp):
    g = case["gold"]
    if kind == "none":
        return None
    if kind == "error":
        return b'{"error": "structure", "event": 1}\n'
    if kind == "header":
        if "bytes" not in g:
            return b""
        return base64.b64decode(g["bytes"])[: (g["hdr_bits"] + 7) // 8]
    if kind == "gzip":
        with open(inp, "rb") as f:
            return gzip.compress(f.read())
    raise SystemExit("unknown stub " + kind)


def main(argv):
    codec = argv[1]
    lanes = int(argv[2]) if len(argv) > 2 else 2
    with open(os.path.join(PRIVATE, "cases.jsonl")) as f:
        cases = [json.loads(x) for x in f if x.strip()]
    scores = {}
    with concurrent.futures.ThreadPoolExecutor(lanes) as ex:
        futs = {ex.submit(run, codec, c): c for c in cases}
        for fut in concurrent.futures.as_completed(futs):
            c = futs[fut]
            scores[c["id"]] = verify.score(c, fut.result())
    reward = 0.0
    for fam, w in verify.FAMILIES.items():
        fc = [c for c in cases if c["family"] == fam]
        s = sum(scores[c["id"]] for c in fc) / verify.COUNTS[fam]
        exact = sum(1 for c in fc if scores[c["id"]] == 1.0)
        reward += w * s
        print(f"{fam}: {s:.4f} ({exact} of {len(fc)} exact)")
    print(f"reward {reward:.6f}")
    for fam in verify.FAMILIES:
        t = sorted(v for f, v in TIMES.values() if f == fam)
        if t:
            print(
                f"{fam} seconds: p99 {t[int(0.99 * (len(t) - 1))]:.2f}, max {t[-1]:.2f}"
            )
    bad = sorted(k for k, v in scores.items() if v < 1.0)
    if bad and not codec.startswith("stub:"):
        print("not exact:", " ".join(bad[:40]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
