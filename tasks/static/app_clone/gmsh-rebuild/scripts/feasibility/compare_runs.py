#!/usr/bin/env python3
"""Compare suite runs (run_suite.sh output dirs) case by case.

  compare_runs.py A B [C ...] [--json summary.json]

The first two runs are the repeat pair (same thread count): byte equality after masking says
whether recording the gold twice gives the same answer. Every further run is compared with A
(e.g. 4 threads). For files that differ, the token streams are compared: same non-numeric
tokens and numbers within a relative tolerance means a numeric-only difference.
"""
import json, re, sys
from collections import Counter, defaultdict
from pathlib import Path

MASKS = [
    (re.compile(rb"\((Wall|CPU)[^)]*\)"), b"(TIME)"),
    (re.compile(rb"(Started|Stopped) on .*"), rb"\1 on DATE"),
    (re.compile(rb"\b\d+(\.\d+)?(e[-+]?\d+)? ?s(econds)?\b"), b"Ns"),
    (re.compile(rb"[Mm]emory[^\n]*"), b"MEMORY"),
    (re.compile(rb"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d [\d:]{8} \d{4}\b"), b"DATE"),
    (re.compile(rb"/(?:private/var/folders/[^/]+/[^/]+/T|tmp)/tmp[._]?\w+"), b"/tmp/X"),
    (re.compile(rb"FILE_NAME\(.*?\);", re.S), b"FILE_NAME(MASKED);"),  # STEP header: time stamp
    (re.compile(rb"\b[\d.]+(e[-+]?\d+)? sec\.?"), b"N sec"),                 # "created in 0.03 sec."
    (re.compile(rb"\(\d+(\.\d+)? [A-Za-z]+/s\)"), b"(RATE)"),              # "(379384 tets/s)"
    (re.compile(rb"CreationDate[^\n]*"), b"CreationDate MASKED"),       # SVG, PDF, EPS/PS headers
]
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ppm", ".pnm", ".pgm", ".bmp", ".tga", ".yuv"}


def same_pixels(pa, pb):
    """True when ImageMagick sees no differing pixel (PNG and others carry dates in metadata).
    GUI session screenshots (shot_*.png, the whole 1600x1000 screen) are compared with the main
    window's status bar (y 670-700: wall/CPU times) blanked."""
    import subprocess, tempfile
    try:
        if Path(pa).name.startswith("shot_"):
            with tempfile.TemporaryDirectory() as td:
                ma, mb = f"{td}/a.png", f"{td}/b.png"
                for src, dst in ((pa, ma), (pb, mb)):
                    subprocess.run(["convert", str(src), "-fill", "black", "-draw", "rectangle 0,670 1600,700", dst],
                                   capture_output=True, timeout=60)
                r = subprocess.run(["compare", "-metric", "AE", ma, mb, "null:"], capture_output=True, timeout=60)
            return r.stderr.strip().split()[0] in (b"0", b"0.0")
        r = subprocess.run(["compare", "-metric", "AE", str(pa), str(pb), "null:"], capture_output=True, timeout=60)
        return r.stderr.strip().split()[0] in (b"0", b"0.0")
    except Exception:
        return False
NUM = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
TEXT_EXT = {".eps", ".ps", ".pgf", ".geo", ".msh", ".pos", ".geo_unrolled", ".opt", ".vtk", ".stl", ".unv", ".inp", ".mesh",
            ".bdf", ".p3d", ".wrl", ".ply2", ".obj", ".off", ".dat", ".txt", ".csv", ".x3d",
            ".svg", ".tex", ".stp", ".step", ".igs", ".iges", ".log", ".json", ".py", ".m", ".su2", ".key", ".neu", ".diff", ".ir3"}


def mask(b):
    for rx, rep in MASKS:
        b = rx.sub(rep, b)
    return b


def is_text(p, data):
    return p.suffix.lower() in TEXT_EXT or (b"\0" not in data[:4096] and len(data) < 50_000_000)


def numeric_diff(a, b):
    """None if structure differs, else max relative difference over numbers."""
    ta, tb = NUM.split(a), NUM.split(b)
    if ta != tb:
        return None
    na, nb = NUM.findall(a), NUM.findall(b)
    worst = 0.0
    for x, y in zip(na, nb):
        if x == y:
            continue
        fx, fy = float(x), float(y)
        d = abs(fx - fy) / max(abs(fx), abs(fy), 1e-300)
        worst = max(worst, d)
    return worst


def case_files(run, case):
    d = run / case / "files"
    out = {}
    if d.is_dir():
        for p in d.rglob("*"):
            if p.is_file():
                out[str(p.relative_to(d))] = p
    log = run / case / "log"
    if log.exists():
        out["<log>"] = log
    return out


def compare(r1, r2):
    cases = sorted(p.name for p in r1.iterdir() if p.is_dir())
    res = {}
    for c in cases:
        e = {"rc": [read(r1 / c / "rc"), read(r2 / c / "rc")], "files": {}}
        f1, f2 = case_files(r1, c), case_files(r2, c)
        for name in sorted(set(f1) | set(f2)):
            if name not in f1 or name not in f2:
                e["files"][name] = "missing-" + ("b" if name in f1 else "a"); continue
            a, b = f1[name].read_bytes(), f2[name].read_bytes()
            if a == b:
                e["files"][name] = "same"; continue
            if is_text(Path(name), a):
                ma, mb = mask(a), mask(b)
                if ma == mb:
                    e["files"][name] = "same-masked"; continue
                nd = numeric_diff(ma, mb)
                e["files"][name] = "structure" if nd is None else f"numeric:{nd:.3g}"
            elif Path(name).suffix.lower() in IMG_EXT:
                e["files"][name] = "same-pixels" if same_pixels(f1[name], f2[name]) else "pixels-differ"
            else:
                e["files"][name] = "binary-diff"
        res[c] = e
    return res


def read(p):
    try:
        return p.read_text().strip()
    except OSError:
        return None


def summarize(tag, res):
    lines = [f"== {tag}: {len(res)} cases"]
    status = Counter()
    by_ext = defaultdict(Counter)
    worst = []
    for c, e in res.items():
        vals = list(e["files"].values())
        if e["rc"][0] != e["rc"][1]:
            st = "rc-differs"
        elif all(v.startswith("same") for v in vals):
            st = "identical"
        elif all(v.startswith("same") or v.startswith("numeric") for v in vals):
            st = "numeric-only"
        else:
            st = "differs"
        status[st] += 1
        for n, v in e["files"].items():
            ext = "<log>" if n == "<log>" else (Path(n).suffix.lower() or "<none>")
            by_ext[ext][v.split(":")[0]] += 1
            if v.startswith("numeric"):
                worst.append((float(v.split(":")[1]), c, n))
        e["status"] = st
    lines.append("cases: " + ", ".join(f"{k}={v}" for k, v in status.most_common()))
    rcs = Counter(e["rc"][0] for e in res.values())
    lines.append("exit codes (first run): " + ", ".join(f"{k}={v}" for k, v in rcs.most_common()))
    lines.append("files by extension:")
    for ext, cnt in sorted(by_ext.items(), key=lambda kv: -sum(kv[1].values())):
        lines.append(f"  {ext:16s} " + ", ".join(f"{k}={v}" for k, v in cnt.most_common()))
    worst.sort(reverse=True)
    if worst:
        lines.append("largest numeric differences:")
        for d, c, n in worst[:15]:
            lines.append(f"  {d:.3g}  {c}  {n}")
    bad = [c for c, e in res.items() if e["status"] in ("differs", "rc-differs")]
    if bad:
        lines.append(f"structurally different cases ({len(bad)}):")
        for c in bad[:40]:
            lines.append("  " + c + "  " + ", ".join(f"{n}={v}" for n, v in res[c]["files"].items()
                                                      if not v.startswith("same"))[:300])
    return "\n".join(lines)


def main():
    args = sys.argv[1:]
    js = None
    if "--json" in args:
        i = args.index("--json"); js = args[i + 1]; del args[i:i + 2]
    runs = [Path(a) for a in args]
    out = {}
    pairs = [(runs[0], runs[1], "repeat A-B")] + [(runs[0], r, f"A-{r.name}") for r in runs[2:]]
    for a, b, tag in pairs:
        res = compare(a, b)
        print(summarize(tag, res)); print()
        out[tag] = res
    times = {}
    for c in sorted(p.name for p in runs[0].iterdir() if p.is_dir()):
        t = read(runs[0] / c / "time")
        if t:
            times[c] = float(t)
    tot = sum(times.values())
    print(f"run A total case time {tot:.0f} s; slowest:")
    for c, t in sorted(times.items(), key=lambda kv: -kv[1])[:15]:
        print(f"  {t:8.1f}  {c}  rc={read(runs[0] / c / 'rc')}")
    if js:
        Path(js).write_text(json.dumps({"pairs": out, "times": times}, indent=1))


if __name__ == "__main__":
    main()
