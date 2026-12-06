"""Summarize the raw accuracy and resource measurements from the runner."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean

HEADER = (
    "run                         tasks          early           late"
    "      all  final old    seconds       MiB"
)


def main() -> None:
    """Print one line of accuracies, time and saved size per result file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    args = parser.parse_args()
    print(HEADER)
    for path in args.results:
        result = json.loads(path.read_text())
        by_task = result["current_task_accuracy"]
        accuracy = [by_task[key] for key in sorted(by_task, key=int)]
        width = min(10, len(accuracy) // 4) or 1
        early, late = mean(accuracy[:width]), mean(accuracy[-width:])
        earlier = result["earlier_task_accuracy"]
        retention = earlier[-1][1] if earlier else float("nan")
        seconds = result["learner_seconds"]
        mib = result["largest_checkpoint_bytes"] / 1024**2
        print(
            f"{path.stem:29s} {len(accuracy):3d}"
            f" {early:10.2%} ({width:2d}) {late:10.2%} ({width:2d})"
            f" {mean(accuracy):8.2%} {retention:10.2%} {seconds:10.1f} {mib:9.2f}"
        )


if __name__ == "__main__":
    main()
