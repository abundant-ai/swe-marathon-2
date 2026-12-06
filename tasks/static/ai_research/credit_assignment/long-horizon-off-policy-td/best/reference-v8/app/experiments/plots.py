"""Minimal SVG charts, so figures need nothing beyond the standard library."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

COLORS = ("#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b", "#e377c2", "#7f7f7f")
W, H, LEFT, RIGHT, TOP, BOTTOM = 640, 400, 70, 170, 40, 50


def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1.0
    step = (hi - lo) / n
    return [lo + i * step for i in range(n + 1)]


def line_chart(path: Path, title: str, xlabel: str, ylabel: str,
               series: Mapping[str, tuple[Sequence[float], Sequence[float], Sequence[float], Sequence[float]]],
               log_y: bool = False) -> None:
    """Write a line chart. Each series is (x, mean, lower, upper); the band is drawn shaded."""
    def ty(v: float) -> float:
        return math.log10(max(v, 1e-6)) if log_y else v
    values = [ty(v) for _, (_, m, lo, hi) in series.items() for v in (*m, *lo, *hi) if math.isfinite(v)]
    xs = [x for _, (xv, *_r) in series.items() for x in xv]
    y0, y1 = (min(values), max(values)) if values else (0.0, 1.0)
    x0, x1 = (min(xs), max(xs)) if xs else (0.0, 1.0)
    pw, ph = W - LEFT - RIGHT, H - TOP - BOTTOM

    def px(x: float) -> float:
        return LEFT + (x - x0) / ((x1 - x0) or 1.0) * pw

    def py(y: float) -> float:
        return TOP + ph - (ty(y) - y0) / ((y1 - y0) or 1.0) * ph

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" '
           'font-size="11">', f'<text x="{W / 2}" y="20" text-anchor="middle" font-size="13">{escape(title)}</text>',
           f'<rect x="{LEFT}" y="{TOP}" width="{pw}" height="{ph}" fill="none" stroke="#444"/>']
    for t in _ticks(y0, y1):
        y = TOP + ph - (t - y0) / ((y1 - y0) or 1.0) * ph
        label = f"{10 ** t:.3g}" if log_y else f"{t:.3g}"
        out.append(f'<text x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">{label}</text>')
    for t in _ticks(x0, x1):
        out.append(f'<text x="{px(t):.1f}" y="{TOP + ph + 16}" text-anchor="middle">{t:.3g}</text>')
    out.append(f'<text x="{LEFT + pw / 2}" y="{H - 10}" text-anchor="middle">{escape(xlabel)}</text>')
    out.append(f'<text x="15" y="{TOP + ph / 2}" transform="rotate(-90 15 {TOP + ph / 2})" '
               f'text-anchor="middle">{escape(ylabel)}{" (log scale)" if log_y else ""}</text>')
    for i, (name, (xv, mean, lo, hi)) in enumerate(series.items()):
        color = COLORS[i % len(COLORS)]
        pts = [(x, m, a, b) for x, m, a, b in zip(xv, mean, lo, hi, strict=True) if math.isfinite(m)]
        if not pts:
            continue
        band = [f"{px(x):.1f},{py(b):.1f}" for x, _, _, b in pts] + \
               [f"{px(x):.1f},{py(a):.1f}" for x, _, a, _ in reversed(pts)]
        out.append(f'<polygon points="{" ".join(band)}" fill="{color}" fill-opacity="0.15" stroke="none"/>')
        line = " ".join(f"{px(x):.1f},{py(m):.1f}" for x, m, _, _ in pts)
        out.append(f'<polyline points="{line}" fill="none" stroke="{color}" stroke-width="2"/>')
        out.append(f'<text x="{W - RIGHT + 10}" y="{TOP + 14 * (i + 1)}" fill="{color}">{escape(name)}</text>')
    out.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n")


def bar_chart(path: Path, title: str, ylabel: str, bars: Mapping[str, tuple[float, float, float]]) -> None:
    """Write a bar chart of (mean, lower, upper) per label, with error bars."""
    finite = [v for m in bars.values() for v in m if math.isfinite(v)]
    top = max(finite, default=1.0) or 1.0
    pw, ph = W - LEFT - 40, H - TOP - BOTTOM - 40
    width = pw / max(len(bars), 1)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" '
           'font-size="11">', f'<text x="{W / 2}" y="20" text-anchor="middle" font-size="13">{escape(title)}</text>',
           f'<text x="15" y="{TOP + ph / 2}" transform="rotate(-90 15 {TOP + ph / 2})" '
           f'text-anchor="middle">{escape(ylabel)}</text>']
    for t in _ticks(0.0, top):
        y = TOP + ph - t / top * ph
        out.append(f'<text x="{LEFT - 6}" y="{y + 4:.1f}" text-anchor="end">{t:.3g}</text>')
    for i, (label, (mean, lo, hi)) in enumerate(bars.items()):
        x = LEFT + i * width + width * 0.15
        if math.isfinite(mean):
            h = mean / top * ph
            out.append(f'<rect x="{x:.1f}" y="{TOP + ph - h:.1f}" width="{width * 0.7:.1f}" height="{h:.1f}" '
                       f'fill="{COLORS[i % len(COLORS)]}"/>')
            cx = x + width * 0.35
            out.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{TOP + ph - lo / top * ph:.1f}" '
                       f'y2="{TOP + ph - hi / top * ph:.1f}" stroke="#000"/>')
            out.append(f'<text x="{cx:.1f}" y="{TOP + ph - h - 4:.1f}" text-anchor="middle">{mean:.3g}</text>')
        else:
            out.append(f'<text x="{x + width * 0.35:.1f}" y="{TOP + ph - 4}" text-anchor="middle">div.</text>')
        out.append(f'<text x="{x + width * 0.35:.1f}" y="{TOP + ph + 14}" text-anchor="middle" '
                   f'transform="rotate(20 {x + width * 0.35:.1f} {TOP + ph + 14})">{escape(label)}</text>')
    out.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n")
