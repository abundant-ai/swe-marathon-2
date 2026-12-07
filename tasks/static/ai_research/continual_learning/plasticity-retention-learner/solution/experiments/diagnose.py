"""Split the loss of earlier classes into its causes on one stream.

The learner is audited every few tasks on the held-out images of every task
seen so far. Three of the variants replace generated replay with material a
valid learner may not keep (stored feature vectors or stored images); they
are upper bounds for analysis and never part of the learner.
"""

from __future__ import annotations

import argparse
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
    from plasticity_retention_learner.update import augment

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
    parser.add_argument("--variant", choices=VARIANTS, default="generated")
    parser.add_argument("--settings", type=json.loads, default={})
    parser.add_argument("--tasks", type=int)
    parser.add_argument("--examples", type=int)
    parser.add_argument("--stream-seed", type=int)
    parser.add_argument("--learner-seed", type=int, default=0)
    parser.add_argument("--audit-every", type=int, default=5)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT), str(RESOURCES)]
    torch.set_num_threads(1)
    from plasticity_retention_learner import Learner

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
    learner = Learner(
        spec_for(stream, args.device), args.learner_seed, config=args.settings
    )
    install(learner, args.variant)
    ends = {
        stream.batches_until_task_ends(index): index
        for index in range(stream.config.n_tasks)
        if (index + 1) % args.audit_every == 0 or index + 1 == stream.config.n_tasks
    }
    audits = []
    started = time.perf_counter()
    for count, (inputs, labels) in enumerate(stream.batches(), start=1):
        learner.observe(inputs.to(args.device), labels.to(args.device))
        if count in ends:
            audits.append(audit(learner, stream, ends[count], args.device))
            audits[-1]["seconds"] = time.perf_counter() - started
            result = {
                "variant": args.variant,
                "settings": args.settings,
                "stream": stream_args,
                "learner_seed": args.learner_seed,
                "audits": audits,
            }
            args.output.write_text(json.dumps(result, indent=1) + "\n")
            summary = {k: v for k, v in audits[-1].items() if k != "per_task"}
            print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
