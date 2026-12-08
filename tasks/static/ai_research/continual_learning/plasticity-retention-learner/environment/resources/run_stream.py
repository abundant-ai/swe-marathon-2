"""Run a learner on an example stream and print what was measured."""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

# Deterministic matrix products on the GPU need this before CUDA starts.
os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import torch
from plasticity_retention_runtime import (
    StreamConfig,
    build_stream,
    load_dataset,
    run_stream,
)

RESOURCES = Path(__file__).resolve().parent


def load_config(name: str, path: Path) -> StreamConfig:
    """Read one stream definition from a JSON file of definitions.

    Args:
        name: The "name" field of the wanted definition.
        path: JSON file holding a list of stream definitions.

    Returns:
        The definition as a StreamConfig.

    Raises:
        KeyError: No definition has that name.
    """
    for entry in json.loads(path.read_text()):
        if entry["name"] == name:
            entry["hidden_sizes"] = tuple(entry["hidden_sizes"])
            entry["conv_channels"] = tuple(entry.get("conv_channels", ()))
            entry["class_pattern"] = tuple(entry.get("class_pattern", ()))
            return StreamConfig(**entry)
    raise KeyError(f"No stream named {name} in {path}")


def main() -> int:
    """Parse the command line, run the stream, and print a JSON summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stream", help="Name of a stream in the definitions file.")
    parser.add_argument(
        "--learner",
        default="plasticity_retention_learner",
        help="Importable module that exports Learner.",
    )
    parser.add_argument("--streams", type=Path, default=RESOURCES / "streams.json")
    parser.add_argument("--data", type=Path, default=RESOURCES / "datasets")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--tasks", type=int, default=0, help="Run only the first N tasks."
    )
    parser.add_argument(
        "--reload-every-saves",
        type=int,
        default=0,
        help="Restore the learner from its file after every N saves.",
    )
    parser.add_argument(
        "--device", default="cuda" if torch.cuda.is_available() else "cpu"
    )
    args = parser.parse_args()

    # Timed runs use deterministic algorithms, which are slower; the time
    # reported here is meant to include that.
    torch.backends.cudnn.deterministic = True
    torch.use_deterministic_algorithms(True, warn_only=True)
    sys.path.insert(0, "/app")
    learner_class = importlib.import_module(args.learner).Learner
    config = load_config(args.stream, args.streams)
    if args.tasks:
        config = dataclasses.replace(config, n_tasks=min(args.tasks, config.n_tasks))
    stream = build_stream(config, load_dataset(args.data / f"{config.dataset}.npz"))
    with tempfile.TemporaryDirectory() as work_dir:
        result = run_stream(
            learner_class,
            learner_class.load,
            stream,
            Path(work_dir),
            device=args.device,
            seed=args.seed,
            reload_every_saves=args.reload_every_saves,
        )
    print(json.dumps({"stream": config.name, **dataclasses.asdict(result)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
