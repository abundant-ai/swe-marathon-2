"""Tables and an SVG figure from ``compare.json``.

    python experiments/summarize.py experiments/results/compare.json

Prints, per instance, each learner's final Shapley error as a geometric mean over seeds with a 95%
interval (t-interval on log errors), and writes ``report/figures/shapley_final.svg``: the final Shapley
error of the model-based learner against the best reference on every instance.
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57}


def summary(values: list[float]) -> tuple[float, float, float]:
    """Geometric mean and 95% interval of positive errors."""
    logs = np.log(np.maximum(np.asarray(values), 1e-300))
    mean = logs.mean()
    if len(logs) < 2:
        return math.exp(mean), math.nan, math.nan
    half = T95.get(len(logs) - 1, 2.0) * logs.std(ddof=1) / math.sqrt(len(logs))
    return math.exp(mean), math.exp(mean - half), math.exp(mean + half)


def svg(rows: list[tuple[str, float, float]], path: Path) -> None:
    """A log-scale dot plot: model-based learner (filled) and best reference (open) per instance."""
    width, height, left, top = 720, 40 + 28 * len(rows), 210, 30
    lo, hi = -14, 1
    def x(v: float) -> float:
        return left + (min(max(math.log10(max(v, 1e-14)), lo), hi) - lo) / (hi - lo) * (width - left - 20)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-family="sans-serif" '
             'font-size="12">', f'<text x="{left}" y="18">final relative Shapley error (log10); filled: '
             'model-based, open: best reference</text>']
    for k in range(lo, hi + 1, 2):
        parts.append(f'<line x1="{x(10.0**k):.1f}" y1="{top}" x2="{x(10.0**k):.1f}" y2="{height - 10}" '
                     'stroke="#ddd"/>')
        parts.append(f'<text x="{x(10.0**k):.1f}" y="{height - 1}" text-anchor="middle">{k}</text>')
    for i, (name, ours, ref) in enumerate(rows):
        y = top + 14 + 28 * i
        parts.append(f'<text x="{left - 8}" y="{y + 4}" text-anchor="end">{name}</text>')
        parts.append(f'<circle cx="{x(ref):.1f}" cy="{y}" r="5" fill="none" stroke="#c44"/>')
        parts.append(f'<circle cx="{x(ours):.1f}" cy="{y}" r="5" fill="#246"/>')
    parts.append("</svg>")
    path.write_text("\n".join(parts))


def main() -> int:
    data = json.loads(Path(sys.argv[1]).read_text())
    final = defaultdict(list)
    for r in data["records"]:
        if "curve" in r:
            final[(r["instance"], r["learner"])].append(r["curve"][-1]["shapley_error"])
    instances = sorted({k[0] for k in final})
    rows = []
    for inst in instances:
        print(f"\n## {inst}\n\n| learner | Shapley error (geo. mean) | 95% interval |\n| --- | --- | --- |")
        scored = []
        for (i, learner), values in sorted(final.items()):
            if i != inst:
                continue
            g, a, b = summary(values)
            scored.append((g, learner))
            print(f"| {learner} | {g:.3g} | [{a:.3g}, {b:.3g}] |")
        ours = next(g for g, name in scored if name == "oracle")
        refs = [g for g, name in scored if not name.startswith("oracle")]
        rows.append((inst, ours, min(refs) if refs else math.nan))
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("report/figures/shapley_final.svg")
    out.parent.mkdir(parents=True, exist_ok=True)
    svg(rows, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
