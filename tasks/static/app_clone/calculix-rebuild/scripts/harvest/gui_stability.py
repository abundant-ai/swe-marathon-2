#!/usr/bin/env python3
"""Compare the two runs of each GUI session: terminal log (volatile lines masked), every file the
session wrote (bytes), and hcpy images (identical, or the fraction of differing pixels).
Screenshots (shot-*.png) are evidence only and are skipped.

    gui_stability.py <sessions_dir>       (run where ImageMagick `compare` exists)
"""
import json, re, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from normalize import masked as _masked  # noqa: E402


def masked(p):
    return _masked(p.read_bytes())


def pixel_diff(a, b):
    r = subprocess.run(["compare", "-metric", "AE", str(a), str(b), "null:"], capture_output=True, text=True)
    try:
        n = float(r.stderr.split()[0])
    except (ValueError, IndexError):
        return None
    w = subprocess.run(["identify", "-format", "%w %h", str(a)], capture_output=True, text=True).stdout.split()
    return n / (int(w[0]) * int(w[1])) if len(w) == 2 else None


def main():
    root = Path(sys.argv[1]); report = {}
    for s in sorted(p for p in root.iterdir() if p.is_dir()):
        r1, r2 = s / "r1", s / "r2"
        if not (r1.exists() and r2.exists()):
            continue
        rep = {"status": [(r1 / "status").read_text().strip(), (r2 / "status").read_text().strip()],
               "terminal": masked(r1 / "terminal.log") == masked(r2 / "terminal.log"), "files": {}}
        names = sorted({p.name for p in r1.iterdir()} | {p.name for p in r2.iterdir()})
        for n in names:
            if n.startswith("shot-") or n in ("terminal.log", "status") or n.endswith(".jsonl"):
                continue
            a, b = r1 / n, r2 / n
            if not (a.exists() and b.exists()):
                rep["files"][n] = "only-one-run"
            elif a.read_bytes() == b.read_bytes():
                rep["files"][n] = "identical"
            elif n.endswith(".png"):
                d = pixel_diff(a, b); rep["files"][n] = f"pixels {d:.4%}" if d is not None else "differs"
            else:
                rep["files"][n] = "identical-masked" if masked(a) == masked(b) else "differs"
        report[s.name] = rep
        bad = {k: v for k, v in rep["files"].items() if not v.startswith("identical")}
        print(f"{s.name}: status {rep['status']}, terminal {'same' if rep['terminal'] else 'DIFFERS'}, "
              f"{len(rep['files'])} files, not identical: {bad or 'none'}")
    (root / "stability.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
