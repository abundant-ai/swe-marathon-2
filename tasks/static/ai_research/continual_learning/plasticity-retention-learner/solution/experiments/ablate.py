"""Run the learner and its ablations on the example stream and save the result.

    PYTHONPATH=/app:/opt/plasticity_retention python ablate.py [name ...]

Each named variant (all by default) writes results/<name>.json beside this
file; summary.py turns those files into the table of the report.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import tempfile
from pathlib import Path

import adam_learner
import torch
from plasticity_retention_learner import Learner, Settings
from plasticity_retention_runtime import (
    StreamConfig,
    build_stream,
    load_dataset,
    run_stream,
)

RESOURCES = Path("/opt/plasticity_retention")
STREAM = "cifar100-incremental"
CHANGES: dict[str, dict] = {
    "full": {},
    "masked_loss": {"mask_share": 1.0},
    "half_masked": {"mask_share": 0.5},
    "mostly_masked": {"mask_share": 0.9},
    "replay_weight_4": {"replay_weight": 4.0},
    "half_masked_weight_4": {"mask_share": 0.5, "replay_weight": 4.0},
    "no_replay": {"replay_batch": 0},
    "no_pull": {"pull_strength": 0.0},
    "no_flip": {"flip": False},
    "no_warmup": {"warmup_batches": 0},
    "long_warmup": {"warmup_batches": 1000},
    "relu_no_norm": {"activation": "relu", "normalization": "none"},
    "never_frozen": {"warmup_batches": 10**9},
}


def variant(name: str) -> type:
    """Return the learner class of a named variant.

    Args:
        name: "plain_adam" or a key of CHANGES.

    Returns:
        A class that follows the learner contract.
    """
    if name == "plain_adam":
        return adam_learner.Learner
    settings = dataclasses.replace(Settings(), **CHANGES[name])
    return type(f"Learner_{name}", (Learner,), {"settings": settings})


def load_config(path: Path) -> StreamConfig:
    """Read the example stream's definition.

    Args:
        path: JSON file holding a list of stream definitions.

    Returns:
        The definition named STREAM.
    """
    for entry in json.loads(path.read_text()):
        if entry["name"] == STREAM:
            for key in ("hidden_sizes", "conv_channels", "class_pattern"):
                entry[key] = tuple(entry.get(key, ()))
            return StreamConfig(**entry)
    raise KeyError(STREAM)


def main() -> int:
    """Run the requested variants and write one result file each."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", default=[*CHANGES, "plain_adam"])
    parser.add_argument("--streams", type=Path, default=RESOURCES / "streams.json")
    parser.add_argument("--data", type=Path, default=RESOURCES / "datasets")
    parser.add_argument(
        "--device", default="cuda" if torch.cuda.is_available() else "cpu"
    )
    args = parser.parse_args()
    config = load_config(args.streams)
    stream = build_stream(config, load_dataset(args.data / f"{config.dataset}.npz"))
    target = Path(__file__).parent / "results"
    target.mkdir(exist_ok=True)
    for name in args.names:
        learner_class = variant(name)
        with tempfile.TemporaryDirectory() as work_dir:
            measured = run_stream(
                learner_class,
                learner_class.load,
                stream,
                Path(work_dir),
                device=args.device,
            )
        incoming = list(measured.current_task_accuracy.values())
        earlier = [score for _, score in measured.earlier_task_accuracy]
        result = {
            "incoming_accuracy": sum(incoming) / len(incoming),
            "earlier_accuracy": sum(earlier) / len(earlier),
            "device": args.device,
            **dataclasses.asdict(measured),
        }
        (target / f"{name}.json").write_text(json.dumps(result, indent=2) + "\n")
        print(name, result["incoming_accuracy"], result["earlier_accuracy"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
