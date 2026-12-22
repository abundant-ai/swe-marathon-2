"""Summarise the logs of a sweep: mean and standard error per configuration and task.

python experiments/summarise.py --tag step
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "experiments" / "logs"
SOURCE = ROOT / "streamer"


def label_of(name: str) -> str:
    """Recover the configuration label from a log file name."""
    parts = name.split("_")
    digest = parts[1] if len(parts) > 1 else name
    for group in getattr(label_of, "groups", {}).items():
        if group[1] == digest:
            return group[0]
    return digest


def load_groups() -> dict:
    """Map configuration digest to its printed form, from the scratch packages."""
    groups = {}
    scratch = Path("/tmp/streamer-sweeps")
    if scratch.is_dir():
        for package in scratch.iterdir():
            if package.is_dir():
                groups[package.name] = package.name
    return groups


def main() -> int:
    """Read every log with the tag and print a table."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", required=True)
    parser.add_argument("--by", default="config", choices=("config", "task", "regime"))
    args = parser.parse_args()

    index = Path("/tmp/streamer-sweeps/index.json")
    names = json.loads(index.read_text()) if index.exists() else {}
    entries = defaultdict(list)
    for path in sorted(LOGS.glob(f"{args.tag}_*.json")):
        records = json.loads(path.read_text())
        for record in records:
            key = path.stem[len(args.tag) + 1 :]
            label = names.get(key.split("_")[0], key.split("_")[0])
            entries[(label, record["task"], record["regime"] or "clean")].append(
                record["score"]
            )

    for (label, task, regime), scores in sorted(entries.items()):
        values = [value for value in scores if value is not None]
        if not values:
            print(f"{label:45s} {task:24s} {regime!s:12s} FAILED")
            continue
        mean = statistics.fmean(values)
        spread = (
            statistics.stdev(values) / len(values) ** 0.5 if len(values) > 1 else 0.0
        )
        print(
            f"{label:45s} {task:24s} {regime!s:12s} n={len(values)} mean={mean:10.2f} sem={spread:8.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
