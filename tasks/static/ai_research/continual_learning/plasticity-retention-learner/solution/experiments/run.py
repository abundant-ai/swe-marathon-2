"""Run controlled stream comparisons with the supplied save-and-restore evaluator."""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import torch
from plasticity_retention_runtime import (
    StreamConfig,
    build_stream,
    load_dataset,
    run_stream,
)

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = Path("/opt/plasticity_retention")
INITIAL_DEFAULTS: dict[str, Any] = {
    "warm_classes": 6,
    "global_weight": 0.5,
    "augment": True,
    "contrast": 0.0,
    "multiscale": False,
    "fast": False,
    "old_row_rate": 0.0,
    "local_weight": 1.0,
    "margin": 2.0,
    "replay_ratio": 0,
    "generator_distill": 3.0,
    "replay_weight": 1.0,
    "readout_width": 0,
    "burn_examples": 0,
    "replay_old_rate": 1.0,
    "replay_real_mass": 0.45,
    "pyramid": False,
    "head_rate": 0.012,
    "feature_flow": 0,
    "replay_residual": 0.0,
}


def main() -> None:
    """Run one learner module over the example stream and write its measurement."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="plasticity_retention_learner")
    parser.add_argument("--settings", type=json.loads, default={})
    parser.add_argument("--initial-defaults", action="store_true")
    parser.add_argument("--tasks", type=int)
    parser.add_argument("--examples", type=int)
    parser.add_argument("--stream-seed", type=int)
    parser.add_argument("--learner-seed", type=int, default=0)
    parser.add_argument("--reload", type=int, default=0)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT), str(RESOURCES)]
    torch.set_num_threads(2)

    stream_args = json.loads((RESOURCES / "streams.json").read_text())[0]
    for name in ("class_pattern", "conv_channels", "hidden_sizes"):
        stream_args[name] = tuple(stream_args[name])
    overrides = {
        "n_tasks": args.tasks,
        "examples_per_task": args.examples,
        "seed": args.stream_seed,
    }
    for name, value in overrides.items():
        if value is not None:
            stream_args[name] = value
    dataset = load_dataset(RESOURCES / "datasets/cifar100.npz")
    stream = build_stream(StreamConfig(**stream_args), dataset)
    learner_class = importlib.import_module(args.module).Learner
    settings = args.settings
    if args.initial_defaults:
        settings = INITIAL_DEFAULTS | args.settings
    kwargs = {"config": settings} if settings else {}
    with tempfile.TemporaryDirectory() as directory:
        measurement = run_stream(
            lambda spec, seed: learner_class(spec, seed, **kwargs),
            learner_class.load,
            stream,
            Path(directory),
            device=args.device,
            seed=args.learner_seed,
            reload_every_saves=args.reload,
        )
    result = {
        "stream": stream_args,
        "learner_seed": args.learner_seed,
        "module": args.module,
        "settings": settings,
        "reload": args.reload,
        **dataclasses.asdict(measurement),
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
