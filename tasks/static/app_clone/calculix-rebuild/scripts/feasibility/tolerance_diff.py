#!/usr/bin/env python3
"""Compare two suite runs file by file: byte-identical (volatile lines masked), within upstream's
tolerance (datcheck.pl/frdcheck.pl: 0.1 % of the largest value in the block), or beyond it.

    tolerance_diff.py <runA> <runB> [--tests /src/CalculiX/ccx_2.24/test] [--json out.json]

Run A plays the reference. Used for threads (1 vs 4) and architectures (amd64 vs arm64).
"""
import argparse, json, re, shutil, subprocess, tempfile
from pathlib import Path

VOLATILE = re.compile(rb"^    1U(DATE|TIME|COMPILETIME) ")


def masked(p):
    return b"".join(l for l in p.read_bytes().splitlines(keepends=True) if not VOLATILE.match(l))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a", type=Path); ap.add_argument("b", type=Path)
    ap.add_argument("--tests", type=Path, default=Path("/src/CalculiX/ccx_2.24/test"))
    ap.add_argument("--json", type=Path)
    o = ap.parse_args()
    res = {}
    for fa in sorted(list(o.a.glob("*.dat")) + list(o.a.glob("*.frd"))):
        case, ext = fa.stem, fa.suffix[1:]
        fb = o.b / fa.name
        if not fb.exists():
            res[fa.name] = "missing"; continue
        if masked(fa) == masked(fb):
            res[fa.name] = "identical"; continue
        if len(fa.read_bytes().splitlines()) != len(fb.read_bytes().splitlines()):
            res[fa.name] = "size"; continue
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            shutil.copy(fa, d / f"{case}.{ext}.ref"); shutil.copy(fb, d / f"{case}.{ext}")
            out = subprocess.run(["perl", str(o.tests / f"{ext}check.pl"), case], cwd=d,
                                 capture_output=True, text=True).stdout
        res[fa.name] = "beyond" if out.strip() else "within"
    counts = {}
    for v in res.values():
        counts[v] = counts.get(v, 0) + 1
    print(json.dumps(counts))
    print("beyond:", sorted(k for k, v in res.items() if v == "beyond"))
    print("size:", sorted(k for k, v in res.items() if v == "size"))
    if o.json:
        o.json.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
