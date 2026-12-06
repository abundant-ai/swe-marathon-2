"""Render markdown tables from the result JSON into report/tables.md."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
OUT = ROOT.parent / "report" / "tables.md"


def load(name):
    p = RESULTS / name
    return json.loads(p.read_text()) if p.exists() else None


def learner_name(r):
    return "ours" if r.get("learner") == "ours" else r.get("name")


def fmt(x):
    if x != x or x == float("inf"):
        return "inf/div"
    return f"{x:.4g}"


def main():
    lines = []
    comp = load("comparison.json")
    if comp:
        lines.append("### Main comparison (mean area over seeds)\n")
        by = {}
        for r in comp["runs"]:
            key = f"{r['family']} {json.dumps(r['params'], sort_keys=True)}"
            by.setdefault(key, {}).setdefault(learner_name(r), []).append((r["area"], r["diverged"]))
        lines.append("| instance | learner | mean area | div |")
        lines.append("| --- | --- | --- | --- |")
        for key in sorted(by):
            rows = sorted(by[key].items(), key=lambda kv: (sum(v[0] for v in kv[1]) / len(kv[1])))
            for name, vals in rows:
                areas = [v[0] for v in vals]
                ndiv = sum(1 for v in vals if v[1])
                mean = sum(areas) / len(areas)
                lines.append(f"| {key[:60]} | {name} | {fmt(mean)} | {ndiv}/{len(vals)} |")
        lines.append("")

    stab = load("stability.json")
    if stab:
        lines.append("### Counterexample stability (worst last-5 error, worst over seeds)\n")
        by = {}
        for r in stab["runs"]:
            v = float("inf") if r["diverged"] or not r["metric"] else max(r["metric"][-5:])
            by.setdefault(r["case"], {}).setdefault(learner_name(r), []).append(v)
        lines.append("| case | learner | worst last-5 | div |")
        lines.append("| --- | --- | --- | --- |")
        for case in sorted(by):
            rows = sorted(by[case].items(), key=lambda kv: max(kv[1]))
            for name, vals in rows:
                ndiv = sum(1 for v in vals if not (v == v) or v == float("inf"))
                lines.append(f"| {case} | {name} | {fmt(max(vals))} | {ndiv}/{len(vals)} |")
        lines.append("")

    ctrl = load("control.json")
    if ctrl:
        lines.append("### Control (scaled greedy return, mean over seeds)\n")
        by = {}
        for r in ctrl["runs"]:
            if r.get("scaled"):
                by.setdefault(f"{r['family']} {json.dumps(r['params'], sort_keys=True)}",
                              {}).setdefault(learner_name(r), []).append(max(r["scaled"][-5:]))
        lines.append("| instance | learner | scaled return |")
        lines.append("| --- | --- | --- |")
        for key in sorted(by):
            rows = sorted(by[key].items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))
            for name, vals in rows:
                lines.append(f"| {key[:60]} | {name} | {sum(vals)/len(vals):.4f} |")
        lines.append("")

    abl = load("ablation.json")
    if abl:
        lines.append("### Ablations (mean area)\n")
        by = {}
        for r in abl["runs"]:
            key = f"{r['family']} {json.dumps(r['params'], sort_keys=True)}"
            by.setdefault(key, {}).setdefault(r["name"], []).append(r["area"])
        lines.append("| instance | variant | mean area |")
        lines.append("| --- | --- | --- |")
        for key in sorted(by):
            rows = sorted(by[key].items(), key=lambda kv: sum(kv[1]) / len(kv[1]))
            for name, vals in rows:
                lines.append(f"| {key[:60]} | {name} | {fmt(sum(vals)/len(vals))} |")
        lines.append("")

    OUT.write_text("\n".join(lines))
    print("wrote", OUT, len(lines), "lines")


if __name__ == "__main__":
    main()
