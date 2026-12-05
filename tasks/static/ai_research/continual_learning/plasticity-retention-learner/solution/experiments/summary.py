"""Print the table of the report from the files ablate.py wrote.

    python summary.py

Reads results/*.json beside this file. The score column is the square root
of current-task accuracy times earlier-task accuracy.
"""

from __future__ import annotations

import json
import math
from pathlib import Path


def main() -> int:
    """Print one Markdown table row per result file, best score first."""
    rows = []
    for path in sorted((Path(__file__).parent / "results").glob("*.json")):
        result = json.loads(path.read_text())
        incoming = result["incoming_accuracy"]
        earlier = result["earlier_accuracy"]
        rows.append(
            (math.sqrt(incoming * earlier), path.stem, incoming, earlier, result)
        )
    print("| Variant | Current | Earlier | Score | Seconds |")
    print("| --- | --- | --- | --- | --- |")
    for score, name, incoming, earlier, result in sorted(rows, reverse=True):
        print(
            f"| {name} | {incoming:.3f} | {earlier:.3f} | {score:.3f} "
            f"| {result['learner_seconds']:.0f} ({result['device']}) |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
