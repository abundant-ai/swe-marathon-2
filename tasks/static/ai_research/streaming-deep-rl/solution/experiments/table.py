"""Render the results of a tag as a markdown table for the report.

    python experiments/table.py --tag final

One row per (learner, task), one column per regime, each cell ``mean +- sem``
over the runs of that cell.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "experiments" / "logs"
REGIMES = ("clean", "dropouts", "late_rewards", "change")
TASKS = (
    "InvertedPendulum",
    "InvertedDoublePendulum",
    "Hopper",
    "Breakout",
    "SpaceInvaders",
)


def main() -> int:
    """Read the logs of a tag and print the markdown table."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", default="final")
    parser.add_argument("--tasks", nargs="+", default=list(TASKS))
    args = parser.parse_args()

    cells = defaultdict(list)
    for path in sorted(LOGS.glob(f"{args.tag}_*.json")):
        for record in json.loads(path.read_text()):
            regime = record["regime"] or "clean"
            cells[(record["learner"], record["task"], regime)].append(record["score"])

    header = "| learner | task | " + " | ".join(REGIMES) + " |"
    print(header)
    print("| --- | --- | " + " | ".join("---:" for _ in REGIMES) + " |")
    for learner in ("streamer", "baseline"):
        for task in args.tasks:
            row = [f"| `{learner}` | `{task}` |"]
            for regime in REGIMES:
                values = [
                    value
                    for value in cells.get((learner, task, regime), [])
                    if value is not None
                ]
                if not values:
                    row.append(" - |")
                    continue
                mean = statistics.fmean(values)
                spread = (
                    statistics.stdev(values) / len(values) ** 0.5
                    if len(values) > 1
                    else 0.0
                )
                row.append(f" {mean:.1f} ± {spread:.1f} (n={len(values)}) |")
            print(" ".join(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
