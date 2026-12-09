"""Compare two sets of logs cell by cell.

python experiments/compare_tags.py --old-tag final final2 final3 extra --new-tag final4 ...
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


def collect(tag: str, tasks, learner: str) -> dict:
    """Mean score per (task, regime) for logs of one tag."""
    cells = defaultdict(list)
    for path in sorted(LOGS.glob(f"{tag}_*.json")):
        for record in json.loads(path.read_text()):
            if record["learner"].split(".")[-1] != learner or record["score"] is None:
                continue
            cells[(record["task"], record["regime"] or "clean")].append(record["score"])
    return {
        key: (
            statistics.fmean(v),
            statistics.stdev(v) / len(v) ** 0.5 if len(v) > 1 else 0.0,
            len(v),
        )
        for key, v in cells.items()
    }


def main() -> int:
    """Print one line per cell with both means and the difference."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--old", nargs="+", required=True)
    parser.add_argument("--new", nargs="+", required=True)
    parser.add_argument("--learner", default="streamer")
    parser.add_argument("--tasks", nargs="+", default=list(TASKS))
    args = parser.parse_args()

    old, new = defaultdict(list), defaultdict(list)
    for tag in args.old:
        for key, (mean, _, n) in collect(tag, args.tasks, args.learner).items():
            old[key].append((mean, n))
    for tag in args.new:
        for key, (mean, _, n) in collect(tag, args.tasks, args.learner).items():
            new[key].append((mean, n))

    print("| task | regime | old | new | delta |")
    print("| --- | --- | ---: | ---: | ---: |")
    for task in args.tasks:
        for regime in REGIMES:
            key = (task, regime)
            if key not in old or key not in new:
                continue
            om = statistics.fmean([m for m, _ in old[key]])
            nm = statistics.fmean([m for m, _ in new[key]])
            print(f"| `{task}` | {regime} | {om:.1f} | {nm:.1f} | {nm - om:+.1f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
