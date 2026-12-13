"""Print the episode-return trajectory stored in a run's log.

python experiments/trajectory.py logs/init_xxxxxxxx_InvertedPendulum_clean_7_0.json
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path


def main() -> int:
    """Print mean return over blocks of episodes for each log given."""
    for name in sys.argv[1:]:
        path = Path(name)
        raw = (
            gzip.decompress(path.read_bytes())
            if path.suffix == ".gz"
            else path.read_bytes()
        )
        run = json.loads(raw)[0]
        episodes = run["episodes"]
        print(
            f"{path.name}: learner {run['learner']} score {run['score']} steps {run['steps']}"
        )
        if not episodes:
            continue
        blocks = 12
        size = max(1, len(episodes) // blocks)
        for start in range(0, len(episodes), size):
            chunk = episodes[start : start + size]
            returns = [value for _, value in chunk]
            lengths = [
                end - (chunk[index - 1][0] if index else 0)
                for index, (end, _) in enumerate(chunk)
            ]
            print(
                f"   episodes {chunk[0][0]:>7}-{chunk[-1][0]:>7}: mean return {sum(returns) / len(returns):10.2f}"
                f"  mean length {sum(lengths) / len(lengths):8.1f}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
