#!/usr/bin/env python3
"""Feasibility: how reproducible is the gold on CalculiX's own test suite?

    compare_runs.py <runA> <runB> [<runC> ...] --tests /src/CalculiX/ccx_2.24/test --json out.json

For every case: exit code and wall time (run A); whether every .dat/.frd is byte-identical across
runs once the volatile .frd header lines (DATE, TIME, COMPILETIME) are masked; and whether run A
agrees with upstream's .dat.ref/.frd.ref by upstream's own checkers (datcheck.pl/frdcheck.pl:
0.1 % of the largest value in each block).
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

VOLATILE = re.compile(rb"^    1U(DATE|TIME|COMPILETIME) ")


def masked(p: Path) -> bytes:
    return b"".join(l for l in p.read_bytes().splitlines(keepends=True) if not VOLATILE.match(l))


def upstream_check(tests: Path, run: Path, case: str, ext: str) -> str:
    """'ok' | 'mismatch' | 'size' | 'missing' | 'noref' using upstream's perl checker."""
    ref = tests / f"{case}.{ext}.ref"
    if not ref.exists():
        return "noref"
    out = run / f"{case}.{ext}"
    if case in ("substructure", "substructure2", "beammrlin_diff", "beammrlin_same") and ext == "dat":
        out = run / f"{case}.mtx"
    if not out.exists():
        return "missing"
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        shutil.copy(ref, d / ref.name)
        data = out.read_bytes()
        if out.suffix == ".mtx":
            data = data.replace(b",", b" ")
        (d / f"{case}.{ext}").write_bytes(data)
        if len(data.splitlines()) != len(ref.read_bytes().splitlines()):
            return "size"
        if ext == "dat" and b"NaN" in data:
            return "nan"
        r = subprocess.run(["perl", str(tests / f"{ext}check.pl"), case], cwd=d,
                           capture_output=True, text=True)
        return "ok" if not r.stdout.strip() else "mismatch"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--tests", type=Path, default=Path("/src/CalculiX/ccx_2.24/test"))
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    A = a.runs[0]
    cases = sorted(p.stem for p in A.glob("*.rc"))
    rows = []
    for c in cases:
        row = {"case": c, "rc": int((A / f"{c}.rc").read_text().strip() or -1),
               "time": float((A / f"{c}.time").read_text() or 0)}
        for ext in ("dat", "frd"):
            fa = A / f"{c}.{ext}"
            if not fa.exists():
                row[f"{ext}_stable"] = None
                continue
            ma = masked(fa)
            same = []
            for R in a.runs[1:]:
                fb = R / f"{c}.{ext}"
                same.append(fb.exists() and masked(fb) == ma)
            row[f"{ext}_stable"] = same
            row[f"{ext}_ref"] = upstream_check(a.tests, A, c, ext)
        rows.append(row)

    def count(pred):
        return sum(1 for r in rows if pred(r))
    n = len(rows)
    print(f"cases: {n}")
    print(f"exit 0: {count(lambda r: r['rc'] == 0)}   timeouts(124): {count(lambda r: r['rc'] == 124)}")
    print(f"total time A: {sum(r['time'] for r in rows):.0f}s   >60s: {count(lambda r: r['time'] > 60)}")
    for ext in ("dat", "frd"):
        have = [r for r in rows if r.get(f"{ext}_stable") is not None]
        for i, R in enumerate(a.runs[1:]):
            st = sum(1 for r in have if r[f"{ext}_stable"][i])
            print(f"{ext}: {len(have)} written; byte-identical (masked) vs {R.name}: {st}")
        refs = {}
        for r in have:
            refs[r[f"{ext}_ref"]] = refs.get(r[f"{ext}_ref"], 0) + 1
        print(f"{ext} vs upstream .ref: {refs}")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
