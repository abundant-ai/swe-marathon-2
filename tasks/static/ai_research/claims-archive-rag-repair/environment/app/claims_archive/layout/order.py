"""Reading order.

Runs are arranged into rows from the top of the page to the bottom, and left to right
within a row. Row membership uses the same vertical-centre test as baseline grouping,
so the cells of a table row, or a label and its value, come out on one line of text.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence

from .lines import Run


def reading_order(runs: Sequence[Run], tolerance: float = 0.5) -> list[list[Run]]:
    rows: list[list[Run]] = []
    centre = 0.0
    for run in sorted(runs, key=lambda r: (r.yc, r.x0)):
        if rows and abs(run.yc - centre) <= tolerance * min(
            run.height, rows[-1][0].height
        ):
            rows[-1].append(run)
            centre = statistics.fmean(r.yc for r in rows[-1])
        else:
            rows.append([run])
            centre = run.yc
    for row in rows:
        row.sort(key=lambda r: r.x0)
    return rows


def rows_text(rows: Sequence[Sequence[Run]]) -> str:
    """Plain text of a page: one line per row, runs separated by two spaces."""
    return "\n".join("  ".join(run.text for run in row) for row in rows)
