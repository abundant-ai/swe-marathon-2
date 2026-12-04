"""Generate a small operator-owned training job and save an actual interrupted checkpoint."""

import argparse
import time
from pathlib import Path

from packedlm.launcher import train
from packedlm.workload import prepare


def main() -> None:
    """Create one example in a new directory, using CPU Gloo and an original token corpus."""
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    ns = parser.parse_args()
    case = {
        "old": 2,
        "new": 1,
        "end": 12,
        "corpus_seed": 4179,
        "job": {
            "seed": 41,
            "vocab": 97,
            "width": 32,
            "heads": 4,
            "layers": 2,
            "positions": 64,
            "pack": 19,
            "accumulate": 4,
            "prefetch": 2,
            "lr": 0.002,
            "decay": 0.05,
            "clip": 0.8,
            "dropout": 0.12,
            "warmup": 3,
            "weight_decay": 0.01,
            "amsgrad": False,
        },
    }
    if ns.output.exists():
        raise SystemExit("choose a fresh directory")
    prepare(case, ns.output)
    train(
        2,
        [
            str(ns.output),
            str(ns.output),
            "--anchor",
            "4",
            "--cut",
            "7",
            "--end",
            "8",
            "--init-seed",
            "537",
        ],
        ns.output / "training.log",
        time.monotonic() + 180,
    )


if __name__ == "__main__":
    main()
