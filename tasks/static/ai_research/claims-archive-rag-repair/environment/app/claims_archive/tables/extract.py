"""Turning a table region into a grid of cells.

Column boundaries come from the vertical rulings when the table has them, otherwise from
the gaps in the horizontal projection of its body rows. Row boundaries come from the
horizontal rulings, otherwise from the text rows. Each run of text is then placed in the
slot that contains its centre; runs that share a slot are joined in reading order.
"""

from __future__ import annotations

import bisect
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from ..config import Tables as TableSettings
from ..ingest.pdf import Rule
from ..layout.lines import Run
from ..layout.order import reading_order
from .detect import Box, Region, aligned_regions, ruled_regions


@dataclass
class Cell:
    text: str = ""
    bbox: Box | None = None


@dataclass
class Table:
    bbox: Box
    ruled: bool
    rows: list[list[Cell]] = field(default_factory=list)
    header_rows: int = 1

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def to_json(self) -> dict[str, Any]:
        return {
            "bbox": [round(v, 2) for v in self.bbox],
            "ruled": self.ruled,
            "header_rows": self.header_rows,
            "rows": [
                [
                    [c.text, [round(v, 2) for v in c.bbox] if c.bbox else None]
                    for c in row
                ]
                for row in self.rows
            ],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Table:
        rows = [
            [Cell(text, tuple(box) if box else None) for text, box in row]
            for row in data["rows"]
        ]
        return cls(
            tuple(data["bbox"]),
            bool(data["ruled"]),
            rows,
            int(data.get("header_rows", 1)),
        )


def _slot(value: float, edges: Sequence[float]) -> int:
    return min(max(bisect.bisect_right(edges, value) - 1, 0), len(edges) - 2)


def _union(boxes: Sequence[Box]) -> Box:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _split_at_rules(run: Run, rules: Sequence[Rule]) -> list[Run]:
    """Cut a run wherever a vertical ruling passes between two of its words."""
    cuts = sorted(
        r.x0
        for r in rules
        if r.y0 - 1 <= run.yc <= r.y1 + 1 and run.x0 + 1 < r.x0 < run.x1 - 1
    )
    if not cuts:
        return [run]
    pieces: list[Run] = []
    for word in run.words:
        index = bisect.bisect_right(cuts, word.xc)
        if pieces and pieces[-1][0] == index:
            pieces[-1][1].words.append(word)
        else:
            pieces.append((index, Run([word])))
    return [piece for _, piece in pieces]


def projection_edges(
    rows: Sequence[Sequence[Run]], x0: float, x1: float
) -> list[float]:
    """Column boundaries from the gaps between the runs of the table's body rows."""
    counts = Counter(len(row) for row in rows)
    width = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
    body = [row for row in rows if len(row) >= width]
    spans = sorted((run.x0, run.x1) for row in body for run in row)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    edges = [x0]
    for left, right in pairwise(merged):
        edges.append((left[1] + right[0]) / 2.0)
    edges.append(x1)
    return edges


def _grid(
    slots: dict[tuple[int, int], list[Run]], n_rows: int, n_cols: int
) -> list[list[Cell]]:
    rows = []
    for i in range(n_rows):
        row = []
        for j in range(n_cols):
            runs = slots.get((i, j))
            if not runs:
                row.append(Cell())
                continue
            ordered = [run for line in reading_order(runs) for run in line]
            row.append(
                Cell(
                    " ".join(r.text for r in ordered), _union([r.bbox for r in ordered])
                )
            )
        if any(c.text for c in row):
            rows.append(row)
    return rows


def extract(region: Region, runs: Sequence[Run]) -> Table | None:
    x0, y0, x1, y1 = region.bbox
    inside = [r for r in runs if x0 - 1 <= r.xc <= x1 + 1 and y0 - 1 <= r.yc <= y1 + 1]
    if region.vertical_rules:
        inside = [
            piece
            for run in inside
            for piece in _split_at_rules(run, region.vertical_rules)
        ]
    if not inside:
        return None
    text_rows = reading_order(inside)

    if region.ruled and len(region.xs) >= 3:
        col_edges = list(region.xs)
    else:
        col_edges = projection_edges(text_rows, x0, x1)
    if len(col_edges) < 3:
        return None

    slots: dict[tuple[int, int], list[Run]] = {}
    if region.ruled and len(region.ys) >= 3:
        row_edges = list(region.ys)
        for run in inside:
            key = (_slot(run.yc, row_edges), _slot(run.xc, col_edges))
            slots.setdefault(key, []).append(run)
        n_rows = len(row_edges) - 1
    else:
        for i, line in enumerate(text_rows):
            for run in line:
                slots.setdefault((i, _slot(run.xc, col_edges)), []).append(run)
        n_rows = len(text_rows)

    grid = _grid(slots, n_rows, len(col_edges) - 1)
    if not grid:
        return None
    return Table(region.bbox, region.ruled, grid)


def find_tables(
    runs: Sequence[Run], rules: Sequence[Rule], settings: TableSettings
) -> list[Table]:
    """All tables on one page, top to bottom."""
    regions = ruled_regions(rules)
    rows = reading_order(runs)
    regions += aligned_regions(
        rows,
        [r.bbox for r in regions],
        settings.min_columns,
        settings.min_rows,
        settings.max_row_gap,
    )
    tables = []
    for region in regions:
        table = extract(region, runs)
        if table is not None and len(table.rows) >= settings.min_rows:
            tables.append(table)
    tables.sort(key=lambda t: (t.bbox[1], t.bbox[0]))
    return tables
