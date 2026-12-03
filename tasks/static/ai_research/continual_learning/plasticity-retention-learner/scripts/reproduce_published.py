"""Reproduce the plain Adam baseline of the published loss-of-plasticity streams.

The five streams of Kumar, Marklund and Van Roy (arXiv 2308.11958, section
4.2 and Table 1) are run with their plain baseline, and the result is
compared with the paper's total average online accuracy. This checks the
stream recipes before the task's streams are rebuilt on them.

Online accuracy is the accuracy of the network's predictions on each
mini-batch before it learns from that batch. A task's online accuracy is the
mean over its batches; the total is the mean over tasks.

Choices the paper leaves open, made here: inputs are scaled to [0, 1] with no
other normalisation; convolutions have stride 1 and no padding; pooling is
2x2; each epoch is a fresh shuffle; Adam uses PyTorch defaults. The class-pair
stream uses Tiny ImageNet downsampled to 32x32 (500 images per class, classes
may recur in later pairs) because no ImageNet copy is held.

    python scripts/reproduce_published.py random_label_mnist --datasets DIR [DIR ...]
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from torch import nn

PUBLISHED = {
    "permuted_mnist": 0.68,
    "random_label_mnist": 0.16,
    "random_label_cifar": 0.26,
    "five_plus_one_cifar": 0.37,
    "class_pairs": 0.71,
}
RATES = (1e-3, 1e-4)


@dataclass(frozen=True)
class Recipe:
    """One published stream.

    Attributes:
        dataset: Archive name without the extension.
        n_tasks: Number of tasks.
        batch_size: Mini-batch size.
        epochs: Passes over a task's images; ignored when steps is set.
        steps: Fixed number of steps per task, or None for whole epochs.
        n_outputs: Size of the output layer.
        convolutional: Whether the published network is the small CNN.
    """

    dataset: str
    n_tasks: int
    batch_size: int
    epochs: int
    steps: int | None
    n_outputs: int
    convolutional: bool


RECIPES = {
    "permuted_mnist": Recipe("mnist", 500, 16, 1, None, 10, False),
    "random_label_mnist": Recipe("mnist", 50, 16, 400, None, 10, False),
    "random_label_cifar": Recipe("cifar10", 50, 16, 400, None, 10, True),
    "five_plus_one_cifar": Recipe("cifar100", 30, 32, 0, 780, 100, True),
    "class_pairs": Recipe("tiny_imagenet", 500, 100, 10, None, 2, True),
}


def build(recipe: Recipe, channels: int, side: int) -> nn.Module:
    """Return the paper's network for a recipe with PyTorch default initialisation.

    Args:
        recipe: The stream.
        channels: Input channels.
        side: Input height and width.

    Returns:
        A two-layer MLP with 100 ReLU units per layer, or the CNN with two
        5x5 convolutions of 16 channels, each followed by 2x2 max pooling,
        and two fully connected layers of 100 units.
    """
    if not recipe.convolutional:
        return nn.Sequential(
            nn.Flatten(),
            nn.Linear(channels * side * side, 100),
            nn.ReLU(),
            nn.Linear(100, 100),
            nn.ReLU(),
            nn.Linear(100, recipe.n_outputs),
        )
    after = ((side - 4) // 2 - 4) // 2
    return nn.Sequential(
        nn.Conv2d(channels, 16, 5),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(16, 16, 5),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Flatten(),
        nn.Linear(16 * after * after, 100),
        nn.ReLU(),
        nn.Linear(100, 100),
        nn.ReLU(),
        nn.Linear(100, recipe.n_outputs),
    )


def task_data(
    name: str,
    index: int,
    images: torch.Tensor,
    labels: torch.Tensor,
    fixed: torch.Tensor,
    rng: np.random.Generator,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Build the images and labels of one task.

    Args:
        name: Recipe name.
        index: Zero-based task number.
        images: Training images as float32 in [0, 1], on the device.
        labels: Their class labels.
        fixed: Indices of the 1,200 images the random-label streams reuse.
        rng: The stream's generator.

    Returns:
        The task's inputs and targets on the device.
    """
    device = images.device
    if name == "permuted_mnist":
        chosen = torch.from_numpy(rng.choice(len(images), 10_000, replace=False))
        order = torch.from_numpy(rng.permutation(images[0].numel())).to(device)
        x = images[chosen.to(device)]
        return x.flatten(1)[:, order].view_as(x), labels[chosen.to(device)]
    if name.startswith("random_label"):
        x = images[fixed]
        return x, torch.from_numpy(rng.integers(0, 10, len(fixed))).to(device)
    if name == "five_plus_one_cifar":
        # Classes never recur: hard tasks take five, easy tasks take one.
        start = (index // 2) * 6 + (5 if index % 2 else 0)
        classes = torch.arange(start, start + (1 if index % 2 else 5), device=device)
        keep = torch.isin(labels, classes)
        return images[keep], labels[keep]
    pair = torch.from_numpy(rng.choice(int(labels.max()) + 1, 2, replace=False))
    keep = torch.isin(labels, pair.to(device))
    return images[keep], (labels[keep] == pair[1].item()).long()


def run(
    name: str, arrays: dict[str, np.ndarray], rate: float, seed: int, device: str
) -> list[float]:
    """Train the plain Adam baseline over one stream.

    Args:
        name: Recipe name.
        arrays: The dataset archive's arrays.
        rate: Adam step size.
        seed: Seed for the stream, the weights, and the batch order.
        device: Torch device string.

    Returns:
        The online accuracy of every task, in order.
    """
    recipe = RECIPES[name]
    torch.manual_seed(seed)
    rng = np.random.default_rng([seed, 21])
    images = torch.from_numpy(arrays["train_x"]).to(device).float() / 255.0
    labels = torch.from_numpy(arrays["train_y"]).to(device)
    if name == "class_pairs":
        images = nn.functional.avg_pool2d(images, 2)
    fixed = torch.from_numpy(rng.choice(len(images), 1200, replace=False)).to(device)
    network = build(recipe, images.shape[1], images.shape[2]).to(device)
    optimizer = torch.optim.Adam(network.parameters(), lr=rate)
    generator = torch.Generator(device=device).manual_seed(seed)
    per_task: list[float] = []
    for index in range(recipe.n_tasks):
        x, y = task_data(name, index, images, labels, fixed, rng)
        per_epoch = len(x) // recipe.batch_size
        total = recipe.steps or recipe.epochs * per_epoch
        correct = seen = step = 0
        while step < total:
            order = torch.randperm(len(x), device=device, generator=generator)
            for start in range(0, per_epoch * recipe.batch_size, recipe.batch_size):
                if step >= total:
                    break
                chosen = order[start : start + recipe.batch_size]
                logits = network(x[chosen])
                correct += int((logits.argmax(1) == y[chosen]).sum())
                seen += len(chosen)
                loss = nn.functional.cross_entropy(logits, y[chosen])
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                optimizer.step()
                step += 1
        per_task.append(correct / seen)
    return per_task


def summary(name: str, per_task: list[float]) -> float:
    """Return the total average online accuracy as the paper reports it.

    The 5+1 stream is averaged over its hard tasks only (section 4.2).
    """
    kept = per_task[0::2] if name == "five_plus_one_cifar" else per_task
    return float(np.mean(kept))


def main() -> int:
    """Run one recipe over step sizes and seeds and write the comparison."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recipe", choices=sorted(RECIPES))
    parser.add_argument("--datasets", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--rates", type=float, nargs="*", default=list(RATES))
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument(
        "--device", default="cuda" if torch.cuda.is_available() else "cpu"
    )
    args = parser.parse_args()
    recipe = RECIPES[args.recipe]
    if args.max_tasks is not None:
        RECIPES[args.recipe] = Recipe(
            **{**recipe.__dict__, "n_tasks": min(recipe.n_tasks, args.max_tasks)}
        )
    archive = next(
        folder / f"{recipe.dataset}.npz"
        for folder in args.datasets
        if (folder / f"{recipe.dataset}.npz").exists()
    )
    arrays = dict(np.load(archive))
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"published-{args.recipe}.json"
    result: dict = {"recipe": args.recipe, "published": PUBLISHED[args.recipe]}
    result["runs"] = {}
    for rate in args.rates:
        for seed in range(args.seeds):
            started = time.perf_counter()
            per_task = run(args.recipe, arrays, rate, seed, args.device)
            result["runs"][f"{rate}/{seed}"] = {
                "total": summary(args.recipe, per_task),
                "per_task": per_task,
                "seconds": time.perf_counter() - started,
            }
            print(
                f"{args.recipe} rate {rate} seed {seed}: "
                f"{result['runs'][f'{rate}/{seed}']['total']:.3f}",
                flush=True,
            )
            target.write_text(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
