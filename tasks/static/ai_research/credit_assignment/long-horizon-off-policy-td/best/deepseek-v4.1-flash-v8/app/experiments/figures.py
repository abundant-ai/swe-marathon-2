"""Write SVG figures directly (no matplotlib in the locked environment)."""

from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
FIGDIR = ROOT.parent / "report" / "figures"
FIGDIR.mkdir(parents=True, exist_ok=True)

COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b", "#17becf", "#bcbd22"]


def load(name):
    p = RESULTS / name
    return json.loads(p.read_text()) if p.exists() else None


def line_chart(title, series, xlabel, ylabel, logy=True, width=640, height=400):
    """series: list of (label, xs, ys).  Returns an SVG string."""
    pad = 60
    xs_all = [x for _, xs, _ in series for x in xs]
    ys_all = [y for _, _, ys in series for y in ys if (y > 0 if logy else True)]
    if not xs_all or not ys_all:
        return ""
    x0, x1 = min(xs_all), max(xs_all)
    if logy:
        vals = [max(y, 1e-12) for y in ys_all]
        v0, v1 = min(vals) / 1.5, max(vals) * 1.5
        def sy(y): return height - pad - (math.log10(max(y, v0)) - math.log10(v0)) / (math.log10(v1) - math.log10(v0)) * (height - 2 * pad)
    else:
        v0, v1 = min(ys_all), max(ys_all)
        if v1 == v0: v1 = v0 + 1
        def sy(y): return height - pad - (y - v0) / (v1 - v0) * (height - 2 * pad)
    def sx(x): return pad + (x - x0) / (x1 - x0 + 1e-9) * (width - 2 * pad)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
             f'<rect width="{width}" height="{height}" fill="white"/>',
             f'<text x="{width/2}" y="20" font-size="13" text-anchor="middle">{title}</text>',
             f'<text x="{pad}" y="{height-15}" font-size="10">{xlabel}</text>',
             f'<text x="15" y="{pad}" font-size="10">{ylabel}</text>']
    # axes
    parts.append(f'<line x1="{pad}" y1="{height-pad}" x2="{width-pad}" y2="{height-pad}" stroke="black"/>')
    parts.append(f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{height-pad}" stroke="black"/>')
    for i, (label, xs, ys) in enumerate(series):
        c = COLORS[i % len(COLORS)]
        pts = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in zip(xs, ys))
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="1.5"/>')
        ly = pad + 12 * i
        parts.append(f'<text x="{width-pad-8}" y="{ly}" font-size="9" text-anchor="end" fill="{c}">{label}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def bar_chart(title, labels, values, ylabel, logy=True, width=640, height=360):
    pad = 60
    n = max(len(labels), 1)
    bw = (width - 2 * pad) / n
    if logy:
        vals = [max(v, 1e-12) for v in values]
        v0, v1 = min(vals) / 10, max(vals) * 10
        def sy(v): return height - pad - (math.log10(max(v, v0)) - math.log10(v0)) / (math.log10(v1) - math.log10(v0)) * (height - 2 * pad)
    else:
        v0, v1 = 0, max(values) * 1.1
        def sy(v): return height - pad - (v - v0) / (v1 - v0 + 1e-9) * (height - 2 * pad)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
             f'<rect width="{width}" height="{height}" fill="white"/>',
             f'<text x="{width/2}" y="20" font-size="13" text-anchor="middle">{title}</text>',
             f'<text x="15" y="{pad}" font-size="10">{ylabel}</text>',
             f'<line x1="{pad}" y1="{height-pad}" x2="{width-pad}" y2="{height-pad}" stroke="black"/>',
             f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{height-pad}" stroke="black"/>']
    for i, (lab, v) in enumerate(zip(labels, values)):
        x = pad + i * bw + bw * 0.15
        y = sy(v)
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw*0.7:.1f}" height="{height-pad-y:.1f}" fill="{COLORS[i%len(COLORS)]}"/>')
        parts.append(f'<text x="{x+bw*0.35:.1f}" y="{height-pad+10}" font-size="8" text-anchor="middle" transform="rotate(30 {x+bw*0.35:.1f} {height-pad+10})">{lab}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def learner_name(r):
    return "ours" if r.get("learner") == "ours" else r.get("name")


def main():
    comp = load("comparison.json")
    if comp:
        runs = comp["runs"]
        for family in sorted({r["family"] for r in runs}):
            series = []
            for learner in ["ours", "lstd", "retrace", "tree_backup", "gq", "target_network"]:
                rs = [r for r in runs if r["family"] == family and learner_name(r) == learner
                      and not r["diverged"] and r["metric"]]
                if not rs:
                    continue
                steps = rs[0]["steps"]
                m = [r["metric"] for r in rs]
                mean = [sum(col) / len(col) for col in zip(*m)]
                series.append((learner, steps, mean))
            svg = line_chart(f"Excess error: {family}", series, "environment steps", "excess error")
            if svg:
                (FIGDIR / f"curves_{family}.svg").write_text(svg)
        by = {}
        for r in runs:
            by.setdefault(learner_name(r), []).append(r["area"])
        names = sorted(by, key=lambda k: sum(by[k]) / len(by[k]))
        svg = bar_chart("Mean excess error by learner", names,
                        [sum(by[k]) / len(by[k]) for k in names], "mean excess error")
        (FIGDIR / "summary_area.svg").write_text(svg)

    stab = load("stability.json")
    if stab:
        by = {}
        for r in stab["runs"]:
            v = float("inf") if r["diverged"] or not r["metric"] else max(r["metric"][-5:])
            by.setdefault(learner_name(r), []).append(v)
        names, vals = [], []
        for k in sorted(by, key=lambda k: sorted([x for x in by[k] if math.isfinite(x)] or [1e9])[len([x for x in by[k] if math.isfinite(x)]) // 2]):
            fin = [x for x in by[k] if math.isfinite(x)]
            if fin:
                names.append(k); vals.append(sorted(fin)[len(fin) // 2])
        (FIGDIR / "stability.svg").write_text(bar_chart("Counterexample stability", names, vals,
                                                         "median worst last-5 error"))

    ctrl = load("control.json")
    if ctrl:
        by = {}
        for r in ctrl["runs"]:
            if r.get("scaled"):
                by.setdefault(learner_name(r), []).append(max(r["scaled"][-5:]))
        names = sorted(by, key=lambda k: -sum(by[k]) / len(by[k]))
        (FIGDIR / "control.svg").write_text(bar_chart("Control: scaled greedy return", names,
                                                      [sum(by[k]) / len(by[k]) for k in names],
                                                      "scaled return", logy=False))
    print("figures written to", FIGDIR)


if __name__ == "__main__":
    main()
