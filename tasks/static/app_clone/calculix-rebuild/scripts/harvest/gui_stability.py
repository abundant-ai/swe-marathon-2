#!/usr/bin/env python3
"""Stability of the GUI sessions over repeated gold runs, and the graded screenshot checkpoints.

    gui_stability.py <sessions_dir>
        Compare the two runs (r1, r2) of each session: status and exit status after `quit`,
        terminal log (volatile lines masked), every file the session wrote (bytes; .png by pixels)
        and every screenshot checkpoint (shot-*.png: pixels differing by more than the grader's
        SHOT_FUZZ). Writes <sessions_dir>/stability.json.

    gui_stability.py roster <roster.json> <results.json> [<results.json> ...] [--min-runs 2]
        Choose the graded checkpoints. Each results.json is from `gui_grade.py --all-shots` run
        with the gold as the candidate too (so each is one gold-vs-gold comparison under the
        grader's own conditions: parallel sessions, cgx as the candidate's user). A checkpoint is
        graded when it was within the grader's tolerance in every one of them (at least
        --min-runs); sessions that did not pass apart from their checkpoints are reported, not
        rostered. Rewrites the `screenshots` table of roster.json and prints the counts.

Run where ImageMagick `compare` exists.
"""
import argparse, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from normalize import masked as _masked  # noqa: E402

SHOT_FUZZ = "2%"   # tests/verifier/gui_grade.py SHOT_FUZZ


def masked(p):
    return _masked(p.read_bytes())


def pixel_diff(a, b, fuzz=None):
    """(differing pixels, share of pixels), or None when the sizes differ or a file is unreadable."""
    r = subprocess.run(["compare", "-metric", "AE", *(["-fuzz", fuzz] if fuzz else []), str(a), str(b), "null:"],
                       capture_output=True, text=True)
    try:
        n = float(r.stderr.split()[0])
    except (ValueError, IndexError):
        return None
    w = subprocess.run(["identify", "-format", "%w %h", str(a)], capture_output=True, text=True).stdout.split()
    return (int(n), n / (int(w[0]) * int(w[1]))) if len(w) == 2 else None


def runs(root: Path):
    report = {}
    for s in sorted(p for p in root.iterdir() if p.is_dir()):
        r1, r2 = s / "r1", s / "r2"
        if not (r1.exists() and r2.exists()):
            continue
        rd = lambda p: p.read_text().strip() if p.exists() else "-"   # noqa: E731
        rep = {"status": [rd(r1 / "status"), rd(r2 / "status")], "exit": [rd(r1 / "exit"), rd(r2 / "exit")],
               "terminal": masked(r1 / "terminal.log") == masked(r2 / "terminal.log"), "files": {}, "shots": {}}
        names = sorted({p.name for p in r1.iterdir()} | {p.name for p in r2.iterdir()})
        for n in names:
            if n in ("terminal.log", "status", "exit") or n.endswith(".jsonl"):
                continue
            a, b = r1 / n, r2 / n
            table = rep["shots"] if n.startswith("shot-") else rep["files"]
            if not (a.exists() and b.exists()):
                table[n] = "only-one-run"
            elif a.read_bytes() == b.read_bytes():
                table[n] = "identical"
            elif n.endswith(".png"):
                d = pixel_diff(a, b, SHOT_FUZZ if table is rep["shots"] else None)
                table[n] = ("identical-pixels" if d[0] == 0 else f"pixels {d[0]} ({d[1]:.4%})") if d else "differs"
            else:
                table[n] = "identical-masked" if masked(a) == masked(b) else "differs"
        report[s.name] = rep
        bad = {k: v for k, v in {**rep["files"], **rep["shots"]}.items() if not v.startswith("identical")}
        print(f"{s.name}: status {rep['status']}, exit {rep['exit']}, terminal {'same' if rep['terminal'] else 'DIFFERS'}, "
              f"{len(rep['files'])} files, {len(rep['shots'])} shots, not identical: {bad or 'none'}")
    (root / "stability.json").write_text(json.dumps(report, indent=1))


def roster(path: Path, results: list, min_runs: int):
    if len(results) < min_runs:
        sys.exit(f"need at least {min_runs} gold-vs-gold results, got {len(results)}")
    data = json.loads(path.read_text())
    per = [{r["session"]: r for r in json.loads(Path(p).read_text())} for p in results]
    shots, counts, notes = {}, {}, []
    for s in data["graded"]:
        rs = [x.get(s) for x in per]
        if any(r is None for r in rs):
            sys.exit(f"{s}: missing from a results file")
        rest = [r["detail"] for r in rs if not r["pass"] and not r["detail"].startswith("screenshot ")]
        if rest:
            notes.append(f"{s}: gold-vs-gold failed apart from screenshots: {rest[0]}")
        names = sorted(set().union(*(r["shots"] for r in rs)))
        keep = [n for n in names if all(n in r["shots"] and not r["shots"][n].startswith("FAIL") for r in rs)]
        shots[s] = keep
        counts[s] = {"checkpoints": len(names), "graded": len(keep)}
    data["screenshots"] = shots
    path.write_text(json.dumps(data, indent=1) + "\n")
    tot = sum(c["checkpoints"] for c in counts.values()); kept = sum(c["graded"] for c in counts.values())
    for s, c in counts.items():
        if c["graded"] != c["checkpoints"]:
            print(f"{s}: {c['graded']}/{c['checkpoints']} checkpoints stable")
    print(f"checkpoints: {kept} graded, {tot - kept} unstable (over {len(results)} gold-vs-gold runs)")
    for n in notes:
        print(n)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "roster":
        ap = argparse.ArgumentParser()
        ap.add_argument("mode"); ap.add_argument("roster", type=Path); ap.add_argument("results", nargs="+")
        ap.add_argument("--min-runs", type=int, default=2)
        a = ap.parse_args()
        roster(a.roster, a.results, a.min_runs)
    else:
        runs(Path(sys.argv[1]))


if __name__ == "__main__":
    main()
