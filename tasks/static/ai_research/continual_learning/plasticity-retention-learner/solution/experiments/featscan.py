"""Measure how well an encoder's features separate all classes after a few tasks.

The learner is taught the first tasks of the example stream. At chosen batch
counts its encoder is probed with closed-form classifiers fitted on training
images of every class of the dataset, including classes the learner has not
met. Those classifiers use class means and a covariance, which a valid
learner may not keep; the probe is analysis only and shows what the features
could support.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from plasticity_retention_runtime import (
    Dataset,
    StreamConfig,
    build_stream,
    load_dataset,
    spec_for,
)

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = Path("/opt/plasticity_retention")
PER_CLASS = 200


@torch.no_grad()
def probe(
    learner: Any, dataset: Dataset, device: str, per_class: int = PER_CLASS
) -> dict[str, Any]:
    """Fit closed-form classifiers on the encoder's features of every class.

    Args:
        learner: A learner whose network has an `encoder`.
        dataset: The dataset the stream draws from.
        device: Torch device of the learner.
        per_class: Training images of each class the classifiers are fitted on.

    Returns:
        Held-out accuracy among all classes of the nearest class mean, of
        linear discriminants at two shrinkages, with and without averaging
        an image with its mirror image, and the length of a feature vector.
    """
    if hasattr(learner, "network"):
        encoder = learner.network.encoder
        features = encoder
        precision = learner.precision
    else:
        encoder = learner.encoder

        def features(images: torch.Tensor) -> torch.Tensor:
            return encoder(images, embedding=True)

        def precision() -> Any:
            return torch.autocast(
                "cuda", dtype=torch.bfloat16, enabled=device.startswith("cuda")
            )

    rng = np.random.default_rng(0)
    chosen = np.concatenate(
        [
            rng.permutation(np.flatnonzero(dataset.train_y == c))[:per_class]
            for c in range(dataset.n_classes)
        ]
    )
    was_training = encoder.training
    encoder.eval()

    def encode(images: np.ndarray, mirror: bool) -> torch.Tensor:
        parts = []
        for start in range(0, len(images), 500):
            part = torch.from_numpy(images[start : start + 500]).to(device)
            part = (
                part.float().div_(255.0).contiguous(memory_format=torch.channels_last)
            )
            with precision():
                rows = features(part).double()
                if mirror:
                    rows = 0.5 * (rows + features(part.flip(-1)).double())
            parts.append(rows)
        return torch.cat(parts)

    labels = torch.from_numpy(dataset.train_y[chosen]).to(device)
    held_labels = torch.from_numpy(dataset.test_y).to(device)
    result: dict[str, Any] = {}
    for mirror in (False, True):
        train = encode(dataset.train_x[chosen], mirror)
        test = encode(dataset.test_x, mirror)
        one_hot = torch.nn.functional.one_hot(labels, dataset.n_classes).double()
        means = (one_hot.T @ train) / one_hot.sum(0)[:, None]

        def accuracy(scores: torch.Tensor) -> float:
            return float((scores.argmax(1) == held_labels).double().mean())

        tag = "mirror_" if mirror else ""
        unit = torch.nn.functional.normalize(means, dim=1)
        result[tag + "nearest_mean"] = accuracy(test @ unit.T)
        centred = train - means[labels]
        # Readouts that need one mean and one spread per unit only.
        centre = train.mean(0)
        for name, spread in (
            ("standardized", train.std(0) + 1e-8),
            ("within", centred.std(0) + 1e-8),
        ):
            scaled_means = (means - centre) / spread
            scaled_test = (test - centre) / spread
            cosine = (
                torch.nn.functional.normalize(scaled_test, dim=1)
                @ torch.nn.functional.normalize(scaled_means, dim=1).T
            )
            result[f"{tag}{name}_cosine"] = accuracy(cosine)
            result[f"{tag}{name}_distance"] = accuracy(
                scaled_test @ scaled_means.T - 0.5 * scaled_means.square().sum(1)
            )
        within = centred.T @ centred / (len(train) - dataset.n_classes)
        eye = torch.eye(within.shape[0], device=device, dtype=torch.float64)
        scale = within.diagonal().mean()
        for shrink in (0.01, 0.1, 1.0):
            weights = torch.linalg.solve(within + shrink * scale * eye, means.T)
            offsets = 0.5 * (means * weights.T).sum(1)
            result[f"{tag}discriminant_{shrink}"] = accuracy(test @ weights - offsets)
        result["dimension"] = train.shape[1]
    encoder.train(was_training)
    return result


def main() -> None:
    """Teach the first tasks, probing the encoder at the chosen batch counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="plasticity_retention_learner")
    parser.add_argument("--settings", type=json.loads, default={})
    parser.add_argument("--tasks", type=int, default=3)
    parser.add_argument("--probe-at", type=int, nargs="*", default=[0, 150])
    parser.add_argument("--learner-seed", type=int, default=0)
    parser.add_argument("--per-class", type=int, default=PER_CLASS)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT), str(RESOURCES)]
    torch.set_num_threads(1)
    learner_class = importlib.import_module(args.module).Learner
    stream_args = json.loads((RESOURCES / "streams.json").read_text())[0]
    for name in ("class_pattern", "conv_channels", "hidden_sizes"):
        stream_args[name] = tuple(stream_args[name])
    dataset = load_dataset(RESOURCES / "datasets/cifar100.npz")
    stream = build_stream(StreamConfig(**stream_args), dataset)
    spec = spec_for(stream, args.device)
    if args.settings:
        learner = learner_class(spec, args.learner_seed, config=args.settings)
    else:
        learner = learner_class(spec, args.learner_seed)
    ends = [stream.batches_until_task_ends(index) for index in range(args.tasks)]
    points = set(args.probe_at) | set(ends)
    probes = []
    spent = 0.0
    last_spent, last_count = 0.0, 0
    for count, (inputs, labels) in enumerate(stream.batches(), start=0):
        if count in points:
            entry = {
                "batches": count,
                **probe(learner, dataset, args.device, args.per_class),
            }
            entry["ms_per_batch"] = (
                1000 * (spent - last_spent) / max(1, count - last_count)
            )
            last_spent, last_count = spent, count
            probes.append(entry)
            print(json.dumps(entry), flush=True)
            args.output.write_text(
                json.dumps({"settings": args.settings, "probes": probes}, indent=1)
            )
        if count >= ends[-1]:
            break
        inputs, labels = inputs.to(args.device), labels.to(args.device)
        if args.device.startswith("cuda"):
            torch.cuda.synchronize()
        started = time.perf_counter()
        learner.observe(inputs, labels)
        if args.device.startswith("cuda"):
            torch.cuda.synchronize()
        spent += time.perf_counter() - started


if __name__ == "__main__":
    main()
