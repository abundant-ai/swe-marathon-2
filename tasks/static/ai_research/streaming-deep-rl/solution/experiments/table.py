"""Print the results table from the episodes.csv files under a run directory."""

import csv
import statistics
import sys
from pathlib import Path

TOTAL_STEPS = 1_000_000
FINAL_FRACTION = 0.1


def final_by_seed(path: Path) -> list[float]:
    """Mean return per seed over the episodes that end in the last tenth of the run."""
    returns: dict[str, list[float]] = {}
    with path.open() as handle:
        for row in csv.DictReader(handle):
            if int(row["step"]) > (1 - FINAL_FRACTION) * TOTAL_STEPS:
                returns.setdefault(row["seed"], []).append(float(row["return"]))
    return [statistics.mean(values) for values in returns.values()]


def main(root: Path) -> None:
    print("| Game | Final return | Seeds |\n| --- | ---: | ---: |")
    for path in sorted(root.rglob("episodes.csv")):
        finals = final_by_seed(path)
        error = statistics.stdev(finals) / len(finals) ** 0.5 if len(finals) > 1 else 0.0
        print(f"| {path.parent.name} | {statistics.mean(finals):.2f} ± {error:.2f} | {len(finals)} |")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
