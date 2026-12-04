"""Play every private session on the reference game and store what it returned.

usage: record.py RUNNER_DIR OUTPUT_DIR

Writes cases.json.gz (the sessions), expected.json.gz (the per-call results) and
frames.npz (one array of frames per session). The reference itself is not copied.
"""

import gzip
import json
import sys
import time
from pathlib import Path

import numpy as np


def record(runner_dir: Path, output: Path) -> dict[str, int]:
    """Record the expected results of the private suite.

    Args:
        runner_dir: Directory holding the session runner used at evaluation.
        output: Destination for the recorded files.

    Returns:
        Counts of sessions per family.

    Raises:
        RuntimeError: The reference failed one of its own sessions.
    """
    sys.path.insert(0, str(runner_dir))
    from build_cases import cases
    from refgame.game import Game
    from runner import run

    sessions = cases()
    output.mkdir(parents=True, exist_ok=True)
    expected, frames, families = [], {}, {}
    for index, session in enumerate(sessions):
        results, pictures = run(Game, session.levels, session.ops)
        rejected = sum("error" in r for r in results)
        intended = session.family == "interface"
        if any(r.get("error") == "error" for r in results) or (
            rejected and not intended
        ):
            raise RuntimeError(f"reference failed its own session {session.name}")
        if any(r.get("typed") is False or r.get("same") is False for r in results):
            raise RuntimeError(f"reference broke the interface in {session.name}")
        expected.append(results)
        frames[f"s{index}"] = (
            np.stack(pictures) if pictures else np.zeros((0, 208, 176, 3), np.uint8)
        )
        families[session.family] = families.get(session.family, 0) + 1
    with gzip.open(output / "cases.json.gz", "wt") as handle:
        json.dump(
            [
                {"family": s.family, "name": s.name, "levels": s.levels, "ops": s.ops}
                for s in sessions
            ],
            handle,
        )
    with gzip.open(output / "expected.json.gz", "wt") as handle:
        json.dump(expected, handle)
    np.savez_compressed(output / "frames.npz", **frames)
    return families


if __name__ == "__main__":
    started = time.time()
    counts = record(Path(sys.argv[1]), Path(sys.argv[2]))
    print(
        json.dumps(
            {
                "sessions": sum(counts.values()),
                "families": counts,
                "seconds": round(time.time() - started, 1),
            }
        )
    )
