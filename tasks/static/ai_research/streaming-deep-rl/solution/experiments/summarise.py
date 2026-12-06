"""Turn the run logs into results.json and the tables of REPORT.md.

    python summarise.py
"""

from __future__ import annotations

import gzip
import json
import math
from pathlib import Path

HERE = Path(__file__).parent


def main() -> None:
    """Read every log, write results.json and print one table row per learner and task."""
    runs = []
    for log in sorted((HERE / "logs").glob("*.json.gz")):
        for record in json.loads(gzip.decompress(log.read_bytes())):
            runs.append(
                {
                    "learner": record["learner"],
                    "task": record["task"],
                    "seed": record["seed"],
                    "steps": record["steps"],
                    "score": record["score"],
                    "failure": record["failure"],
                    "log": f"logs/{log.name}",
                }
            )
    (HERE / "results.json").write_text(json.dumps({"runs": runs}, indent=1))
    groups: dict[tuple[str, str], list[dict]] = {}
    for run in runs:
        groups.setdefault((run["learner"], run["task"]), []).append(run)
    print("| Learner | Task | Seeds | Completed | Mean score | Standard error |")
    print("| --- | --- | --- | --- | --- | --- |")
    for (learner, task), group in sorted(groups.items()):
        scores = [run["score"] for run in group if run["score"] is not None]
        mean = sum(scores) / len(scores) if scores else float("nan")
        spread = math.sqrt(sum((s - mean) ** 2 for s in scores) / (len(scores) - 1)) if len(scores) > 1 else float("nan")
        error = spread / math.sqrt(len(scores)) if len(scores) > 1 else float("nan")
        print(f"| {learner} | {task} | {len(group)} | {len(scores)} | {mean:.1f} | {error:.1f} |")


if __name__ == "__main__":
    main()
