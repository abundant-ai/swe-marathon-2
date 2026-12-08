"""Split the loss of earlier classes into its causes on one stream.

The learner is audited every few tasks on the held-out images of every task
seen so far. Three of the variants replace generated replay with material a
valid learner may not keep (stored feature vectors or stored images); they
are upper bounds for analysis and never part of the learner.
"""

from __future__ import annotations

import argparse
import importlib
import json
import random
import sys
import time
from pathlib import Path
from typing import Any

import torch
from plasticity_retention_runtime import (
    Stream,
    StreamConfig,
    build_stream,
    load_dataset,
    spec_for,
)

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = Path("/opt/plasticity_retention")
VARIANTS = ("generated", "true-features", "true-images", "rehearsal")
PER_CLASS = 200


class Store:
    """Keeps up to PER_CLASS rows per class, for the upper bounds only."""

    def __init__(self, n_classes: int, seed: int) -> None:
        """Start empty.

        Args:
            n_classes: Number of classes of the stream.
            seed: Seed of the reservoir's random choices.
        """
        self.n_classes = n_classes
        self.table: torch.Tensor | None = None
        self.counts = [0] * n_classes
        self.random = random.Random(seed)

    def add(self, rows: torch.Tensor, labels: torch.Tensor) -> None:
        """Add rows to the reservoirs of their classes.

        Args:
            rows: One row per example, any trailing shape.
            labels: Their class indices.
        """
        if self.table is None:
            self.table = rows.new_zeros((self.n_classes, PER_CLASS, *rows.shape[1:]))
        for position, label in enumerate(labels.tolist()):
            seen = self.counts[label]
            slot = seen if seen < PER_CLASS else self.random.randrange(seen + 1)
            if slot < PER_CLASS:
                self.table[label, slot] = rows[position]
            self.counts[label] = seen + 1

    def sample(self, labels: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
        """Draw one stored row for every label.

        Args:
            labels: Class indices that all have stored rows.
            generator: Source of the draws, on the device of the labels.

        Returns:
            The drawn rows, in the order of the labels.
        """
        filled = torch.tensor(self.counts, device=labels.device).clamp_max(PER_CLASS)
        uniform = torch.rand(labels.shape, device=labels.device, generator=generator)
        slots = (uniform * filled[labels]).long()
        return self.table[labels, slots]


def install(learner: Any, variant: str) -> None:
    """Replace the generated vectors of a learner by stored material.

    Args:
        learner: A reference learner with replay.
        variant: One of VARIANTS; "generated" leaves the learner as it is.
    """
    if variant == "generated":
        return
    augment = importlib.import_module(type(learner).__module__ + ".update").augment

    store = Store(learner.spec.n_outputs, 0)
    replay = learner.replay
    generated_step = replay.step
    observe = learner.observe
    incoming: dict[str, torch.Tensor] = {}

    def remembered_observe(inputs: torch.Tensor, labels: torch.Tensor) -> None:
        incoming["inputs"] = inputs
        observe(inputs, labels)

    def stored_step(
        owner: Any, features: torch.Tensor, labels: torch.Tensor
    ) -> tuple[torch.Tensor | None, torch.Tensor | None]:
        fake, fake_labels = generated_step(owner, features, labels)
        if fake is not None:
            if variant == "true-features":
                fake = store.sample(fake_labels, owner.generator)
            else:
                images = store.sample(fake_labels, owner.generator)
                images = augment(images, owner.generator)
                images = images.contiguous(memory_format=torch.channels_last)
                with owner.precision():
                    if variant == "rehearsal":
                        fake = owner.network.encoder(images).float()
                    else:
                        with torch.no_grad():
                            fake = owner.network.encoder(images).float()
        if variant == "true-features":
            store.add(features.detach().float(), labels)
        else:
            store.add(incoming["inputs"], labels)
        return fake, fake_labels

    replay.step = stored_step
    learner.observe = remembered_observe


def watch(learner: Any) -> Store:
    """Keep images of every class beside a learner, for the final probe only.

    The learner never reads the store.

    Args:
        learner: Any learner.

    Returns:
        The store that fills as the learner observes.
    """
    store = Store(learner.spec.n_outputs, 1)
    observe = learner.observe

    def watched_observe(inputs: torch.Tensor, labels: torch.Tensor) -> None:
        store.add(inputs, labels)
        observe(inputs, labels)

    learner.observe = watched_observe
    return store


@torch.no_grad()
def ceiling(
    learner: Any, store: Store, stream: Stream, device: str, newest: int | None = None
) -> dict[str, Any]:
    """Measure what closed-form classifiers reach on the final encoder's features.

    These classifiers use class means and a covariance of stored images, which
    a valid learner may not keep. They show how much the features could
    support, whatever the trained output layer makes of them.

    Args:
        learner: A learner whose network has an `encoder`.
        store: Images of every class, from watch().
        stream: The stream that was taught.
        device: Torch device of the learner.
        newest: Index of the last task taught; None for the whole stream.

    Returns:
        Accuracy among all outputs over the held-out images of every task
        taught for the nearest class mean, for linear discriminants with a
        shared covariance at several shrinkages, and for ridge regression on
        class indicators. "newest_task" and "earlier_tasks" split the
        discriminant at shrinkage 0.01 by task. Empty when the learner has
        no encoder attribute.
    """
    encoder = getattr(getattr(learner, "network", None), "encoder", None)
    if encoder is None or store.table is None:
        return {}

    def encode(images: torch.Tensor) -> torch.Tensor:
        parts = []
        for part in images.split(500):
            with learner.precision():
                parts.append(
                    encoder(part.contiguous(memory_format=torch.channels_last))
                )
        return torch.cat(parts).double()

    classes = [c for c, count in enumerate(store.counts) if count]
    train = torch.cat(
        [encode(store.table[c, : min(store.counts[c], PER_CLASS)]) for c in classes]
    )
    train_labels = torch.cat(
        [
            torch.full((min(store.counts[c], PER_CLASS),), c, device=device)
            for c in classes
        ]
    )
    last = stream.config.n_tasks - 1 if newest is None else newest
    held = [stream.test_set(index) for index in range(last + 1)]
    test = encode(torch.cat([inputs for inputs, _ in held]).to(device))
    test_labels = torch.cat([labels for _, labels in held]).to(device)
    from_newest = torch.cat(
        [
            torch.full((len(labels),), index == last)
            for index, (_, labels) in enumerate(held)
        ]
    ).to(device)
    n_classes = learner.spec.n_outputs
    one_hot = torch.nn.functional.one_hot(train_labels, n_classes).double()
    counts = one_hot.sum(0).clamp_min(1)
    means = (one_hot.T @ train) / counts[:, None]
    present = one_hot.sum(0) > 0

    def accuracy(scores: torch.Tensor) -> float:
        scores = scores.masked_fill(~present, -float("inf"))
        return float((scores.argmax(1) == test_labels).double().mean())

    unit_means = torch.nn.functional.normalize(means, dim=1)
    result: dict[str, Any] = {
        "nearest_mean": accuracy(test @ unit_means.T),
        "discriminant": {},
        "ridge": {},
    }
    centred = train - means[train_labels]
    within = centred.T @ centred / max(1, len(train) - len(classes))
    eye = torch.eye(within.shape[0], device=device, dtype=torch.float64)
    scale = within.diagonal().mean()
    for shrink in (0.001, 0.01, 0.1, 1.0):
        weights = torch.linalg.solve(within + shrink * scale * eye, means.T)
        offsets = 0.5 * (means * weights.T).sum(1)
        scores = (test @ weights - offsets).masked_fill(~present, -float("inf"))
        right = (scores.argmax(1) == test_labels).double()
        result["discriminant"][str(shrink)] = float(right.mean())
        if shrink == 0.01:
            result["newest_task"] = float(right[from_newest].mean())
            if last:
                result["earlier_tasks"] = float(right[~from_newest].mean())
    mean = train.mean(0)
    gram = (train - mean).T @ (train - mean) / len(train)
    cross = (train - mean).T @ (one_hot - one_hot.mean(0)) / len(train)
    for penalty in (0.0001, 0.001, 0.01):
        weights = torch.linalg.solve(
            gram + penalty * gram.diagonal().mean() * eye, cross
        )
        result["ridge"][str(penalty)] = accuracy((test - mean) @ weights)
    return result


@torch.no_grad()
def audit(learner: Any, stream: Stream, newest: int, device: str) -> dict[str, Any]:
    """Measure every task seen so far on its held-out images.

    Args:
        learner: The learner after the last batch of task `newest`.
        stream: The stream being taught.
        newest: Index of the task that has just ended.
        device: Torch device of the learner.

    Returns:
        Per task: accuracy among all outputs, accuracy between the task's own
        two outputs, accuracy with the newest task's outputs removed, the share
        of predictions that land in the right task, and the share that land in
        the newest task.
    """
    per_task = []
    for index in range(newest + 1):
        inputs, labels = stream.test_set(index)
        inputs, labels = inputs.to(device), labels.to(device)
        scores = torch.cat(
            [learner.predict(part).float() for part in inputs.split(256)]
        )
        guess = scores.argmax(1)
        own = scores[:, 2 * index : 2 * index + 2].argmax(1) + 2 * index
        without = scores.clone()
        if index != newest:
            without[:, 2 * newest : 2 * newest + 2] = -float("inf")
        per_task.append(
            {
                "task": index,
                "all": float((guess == labels).float().mean()),
                "pair": float((own == labels).float().mean()),
                "without_newest": float((without.argmax(1) == labels).float().mean()),
                "right_task": float((guess // 2 == index).float().mean()),
                "to_newest": float((guess // 2 == newest).float().mean()),
            }
        )
    earlier = per_task[:-1]

    def mean(name: str) -> float | None:
        if not earlier:
            return None
        return sum(entry[name] for entry in earlier) / len(earlier)

    return {
        "newest": newest,
        "current_all": per_task[-1]["all"],
        "current_pair": per_task[-1]["pair"],
        "earlier": {name: mean(name) for name in per_task[-1] if name != "task"},
        "per_task": per_task,
    }


def main() -> None:
    """Run one variant over the example stream and write its audits."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="plasticity_retention_learner")
    parser.add_argument("--variant", choices=VARIANTS, default="generated")
    parser.add_argument("--settings", type=json.loads, default={})
    parser.add_argument("--tasks", type=int)
    parser.add_argument("--examples", type=int)
    parser.add_argument("--stream-seed", type=int)
    parser.add_argument("--learner-seed", type=int, default=0)
    parser.add_argument("--audit-every", type=int, default=5)
    parser.add_argument(
        "--freeze-after",
        type=int,
        help="Stop training after this many tasks; later audits then show "
        "what the closed-form probe reaches on the encoder as it was.",
    )
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT), str(RESOURCES)]
    torch.set_num_threads(1)
    learner_class = importlib.import_module(args.module).Learner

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
    learner = learner_class(
        spec_for(stream, args.device), args.learner_seed, config=args.settings
    )
    install(learner, args.variant)
    store = watch(learner)
    ends = {
        stream.batches_until_task_ends(index): index
        for index in range(stream.config.n_tasks)
        if (index + 1) % args.audit_every == 0 or index + 1 == stream.config.n_tasks
    }
    audits = []
    started = time.perf_counter()
    frozen_from = None
    if args.freeze_after:
        frozen_from = stream.batches_until_task_ends(args.freeze_after - 1)
    for count, (inputs, labels) in enumerate(stream.batches(), start=1):
        inputs, labels = inputs.to(args.device), labels.to(args.device)
        if frozen_from is None or count <= frozen_from:
            learner.observe(inputs, labels)
        else:
            store.add(inputs, labels)
        if count in ends:
            audits.append(audit(learner, stream, ends[count], args.device))
            audits[-1]["seconds"] = time.perf_counter() - started
            last = ends[count] + 1 == stream.config.n_tasks
            audits[-1]["ideal"] = ceiling(
                learner, store, stream, args.device, ends[count]
            )
            result = {
                "ceiling": audits[-1]["ideal"] if last else {},
                "own_all": sum(e["all"] for e in audits[-1]["per_task"])
                / len(audits[-1]["per_task"]),
                "module": args.module,
                "variant": args.variant,
                "settings": args.settings,
                "stream": stream_args,
                "learner_seed": args.learner_seed,
                "audits": audits,
            }
            args.output.write_text(json.dumps(result, indent=1) + "\n")
            summary = {
                k: v for k, v in audits[-1].items() if k not in ("per_task", "ideal")
            }
            print(json.dumps(summary), flush=True)
            if last:
                print(json.dumps(result["ceiling"]), result["own_all"], flush=True)


if __name__ == "__main__":
    main()
