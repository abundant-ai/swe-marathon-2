"""Finding table regions on a page.

Two kinds of table are recognised:

* ruled tables, from connected horizontal and vertical rulings drawn on the page;
* unruled tables, from consecutive rows of text that break into several aligned runs
  (zebra-striped or whitespace-separated line-item tables, and tables on scans).
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from ..ingest.pdf import Rule
from ..layout.lines import Run

Box = tuple[float, float, float, float]

_TOUCH = 2.0  # points; rulings this close count as connected


@dataclass(frozen=True)
class Region:
    bbox: Box
    ruled: bool
    xs: tuple[float, ...] = ()
    ys: tuple[float, ...] = ()
    vertical_rules: tuple[Rule, ...] = ()


def cluster_positions(
    values: Sequence[float], tolerance: float = _TOUCH
) -> list[float]:
    """Merge positions closer than ``tolerance`` and return the cluster means, sorted."""
    clusters: list[list[float]] = []
    for value in sorted(values):
        if clusters and value - clusters[-1][-1] <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [statistics.fmean(c) for c in clusters]


def merge_collinear(rules: Sequence[Rule]) -> list[Rule]:
    """Join rulings that lie on one line and overlap or touch (cell borders drawn per cell)."""
    merged: list[Rule] = []
    horizontal = sorted(
        (r for r in rules if r.horizontal), key=lambda r: (round(r.y0 * 2), r.x0)
    )
    vertical = sorted(
        (r for r in rules if not r.horizontal), key=lambda r: (round(r.x0 * 2), r.y0)
    )
    for group, is_h in ((horizontal, True), (vertical, False)):
        current: Rule | None = None
        for rule in group:
            if current is not None:
                same_line = (
                    abs(rule.y0 - current.y0) <= 0.5
                    if is_h
                    else abs(rule.x0 - current.x0) <= 0.5
                )
                touches = (
                    rule.x0 <= current.x1 + _TOUCH
                    if is_h
                    else rule.y0 <= current.y1 + _TOUCH
                )
                if same_line and touches:
                    current = Rule(
                        current.x0,
                        current.y0,
                        max(current.x1, rule.x1),
                        max(current.y1, rule.y1),
                    )
                    continue
                merged.append(current)
            current = rule
        if current is not None:
            merged.append(current)
    return merged


def _touch(a: Rule, b: Rule) -> bool:
    return not (
        a.x1 + _TOUCH < b.x0
        or b.x1 + _TOUCH < a.x0
        or a.y1 + _TOUCH < b.y0
        or b.y1 + _TOUCH < a.y0
    )


def _components(rules: Sequence[Rule]) -> list[list[Rule]]:
    parent = list(range(len(rules)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    order = sorted(range(len(rules)), key=lambda i: rules[i].y0)
    for pos, i in enumerate(order):
        for j in order[pos + 1 :]:
            if rules[j].y0 > rules[i].y1 + _TOUCH:
                break
            if _touch(rules[i], rules[j]):
                parent[find(i)] = find(j)
    groups: dict[int, list[Rule]] = {}
    for i, rule in enumerate(rules):
        groups.setdefault(find(i), []).append(rule)
    return list(groups.values())


def ruled_regions(rules: Sequence[Rule]) -> list[Region]:
    """Connected groups of rulings that enclose at least two bands of rows or columns."""
    regions = []
    for comp in _components(merge_collinear(rules)):
        hs = [r for r in comp if r.horizontal]
        vs = [r for r in comp if not r.horizontal]
        ys = cluster_positions([r.y0 for r in hs])
        xs = cluster_positions([r.x0 for r in vs])
        if len(ys) < 2 or len(ys) + len(xs) < 4:
            continue
        bbox = (
            min(r.x0 for r in comp),
            min(r.y0 for r in comp),
            max(r.x1 for r in comp),
            max(r.y1 for r in comp),
        )
        if bbox[2] - bbox[0] < 40 or bbox[3] - bbox[1] < 10:
            continue
        regions.append(Region(bbox, True, tuple(xs), tuple(ys), tuple(vs)))
    regions.sort(key=lambda r: (r.bbox[1], r.bbox[0]))
    return regions


def _inside(run: Run, box: Box) -> bool:
    return box[0] <= run.xc <= box[2] and box[1] <= run.yc <= box[3]


def _row_centre(row: Sequence[Run]) -> float:
    return statistics.fmean(r.yc for r in row)


def aligned_regions(
    rows: Sequence[Sequence[Run]],
    taken: Sequence[Box],
    min_columns: int,
    min_rows: int,
    max_row_gap: float,
) -> list[Region]:
    """Blocks of consecutive rows that split into several runs, outside ``taken`` boxes."""
    free = [
        list(row)
        for row in rows
        if not any(_inside(run, box) for run in row for box in taken)
    ]
    if len(free) < min_rows:
        return []
    centres = [_row_centre(row) for row in free]
    steps = [b - a for a, b in pairwise(centres) if b > a]
    pitch = statistics.median(steps) if steps else 12.0

    def close(i: int, j: int) -> bool:
        return abs(centres[j] - centres[i]) <= max_row_gap * pitch

    regions = []
    floor = 0
    i = 0
    while i < len(free):
        if len(free[i]) < min_columns:
            i += 1
            continue
        start, end = i, i + 1
        while end < len(free) and len(free[end]) >= 2 and close(end - 1, end):
            end += 1
        while start > floor and len(free[start - 1]) >= 2 and close(start - 1, start):
            start -= 1
        if end - start >= min_rows:
            block = [run for row in free[start:end] for run in row]
            bbox = (
                min(r.x0 for r in block),
                min(r.y0 for r in block),
                max(r.x1 for r in block),
                max(r.y1 for r in block),
            )
            regions.append(Region(bbox, False))
            floor = end
        i = end
    return regions
