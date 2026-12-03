"""The fixed procedure a learner is run through: Continual ImageNet.

The setting is the Continual ImageNet experiment of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature 2024), following the authors' code (github.com/shibhansh/loss-of-plasticity,
lop/imagenet).

A run is a long sequence of binary classification tasks. Every task takes two classes of ImageNet downsampled
to 32x32 and trains the same small convolutional network to tell them apart: 250 epochs over the 1,200
training images (600 per class) in mini-batches of 100, a new random order every epoch. At the start of a
task the protocol resets the two output units to zero; everything else in the network carries over. After
the last epoch the network is tested on 200 held-out images of the two classes (100 per class). The classes
come in a random order, so no task is harder than another on average, and a network that kept its ability to
learn would do as well on task 2,000 as on task 1.

`run` builds one `Learner` for the whole run and calls it for every mini-batch. It writes one line per task
to `tasks.jsonl` and, when asked, the network after every task to `task_K.pt`.

usage: python protocol.py LEARNER.py SEED OUT_DIR [--tasks N] [--epochs N] [--data PATH] [--save]
"""

import argparse
import importlib.util
import json
import time
from pathlib import Path

import numpy as np
import torch

TASKS = 2000
EPOCHS = 250
BATCH = 100
TRAIN_PER_CLASS, TEST_PER_CLASS = 600, 100
DATA = "/app/data/imagenet32.npz"


class Net(torch.nn.Module):
    """Three convolutions with max pooling, two dense layers of 128 units and two output units."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1 = torch.nn.Conv2d(3, 32, 5)
        self.conv2 = torch.nn.Conv2d(32, 64, 3)
        self.conv3 = torch.nn.Conv2d(64, 128, 3)
        self.fc1 = torch.nn.Linear(128 * 2 * 2, 128)
        self.fc2 = torch.nn.Linear(128, 128)
        self.head = torch.nn.Linear(128, 2)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        pool = torch.nn.functional.max_pool2d
        x = pool(torch.relu(self.conv1(x)), 2)
        x = pool(torch.relu(self.conv2(x)), 2)
        x = pool(torch.relu(self.conv3(x)), 2)
        x = torch.relu(self.fc1(x.flatten(1)))
        return self.head(torch.relu(self.fc2(x)))


def task_pairs(seed: int, tasks: int, classes: int) -> np.ndarray:
    """[tasks, 2] class indices. Classes are used in a random order, two per task, without reuse until
    every class has been used; then a new random order starts."""
    rng = np.random.default_rng([seed, 7])
    order = np.concatenate(
        [rng.permutation(classes) for _ in range(2 * tasks // classes + 1)]
    )
    return order[: 2 * tasks].reshape(tasks, 2)


def prepare(images: np.ndarray, device: str) -> torch.Tensor:
    """uint8 [n, 32, 32, 3] -> float32 [n, 3, 32, 32] scaled to [-1, 1] on the device."""
    return (
        torch.from_numpy(images)
        .to(device)
        .permute(0, 3, 1, 2)
        .float()
        .div(127.5)
        .sub(1.0)
    )


def task_arrays(data: dict, pair: np.ndarray) -> dict:
    """Training and test arrays of one task; the labels are 0 and 1 in the order of `pair`."""
    out = {}
    for split, per in (("train", TRAIN_PER_CLASS), ("test", TEST_PER_CLASS)):
        out[split + "_x"] = np.concatenate([data[split][c, :per] for c in pair])
        out[split + "_y"] = np.repeat(
            np.arange(2), [min(per, data[split].shape[1])] * 2
        )
    return out


def accuracy(net: Net, x: torch.Tensor, y: torch.Tensor) -> float:
    """Fraction of the images classified correctly, in evaluation mode."""
    net.eval()
    with torch.no_grad():
        value = float((net(x).argmax(1) == y).float().mean())
    net.train()
    return value


def run_task(
    net: Net,
    learner,
    task: int,
    arrays: dict,
    epochs: int,
    device: str,
    gen: torch.Generator,
) -> dict:
    """Train on one task and test the result.

    Args:
        net: The network; its output units are reset here.
        learner: The run's `Learner` object.
        task: 1-based task number.
        arrays: `train_x`, `train_y`, `test_x`, `test_y` of the task (uint8 images, labels 0 or 1).
        epochs: Passes over the training images.
        device: "cuda" or "cpu".
        gen: Random generator for the mini-batch order.

    Returns:
        {"task", "test_accuracy", "seconds"}.
    """
    started = time.time()
    with torch.no_grad():
        net.head.weight.zero_()
        net.head.bias.zero_()
    x, y = (
        prepare(arrays["train_x"], device),
        torch.from_numpy(arrays["train_y"]).to(device),
    )
    steps = len(x) // BATCH
    learner.start_task(task, epochs, steps)
    for _ in range(epochs):
        perm = torch.randperm(len(x), generator=gen).to(device)
        for i in range(steps):
            idx = perm[i * BATCH : (i + 1) * BATCH]
            learner.update(x[idx], y[idx])
    learner.end_task()
    test = accuracy(
        net,
        prepare(arrays["test_x"], device),
        torch.from_numpy(arrays["test_y"]).to(device),
    )
    return {"task": task, "test_accuracy": test, "seconds": time.time() - started}


def load_learner(path: str):
    """Import the learner file and return its `Learner` class."""
    spec = importlib.util.spec_from_file_location("submitted_learner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Learner


def run(
    learner_path: str,
    seed: int,
    out: Path,
    tasks: int,
    epochs: int,
    data_path: str,
    save: bool,
) -> list:
    """Run a whole sequence of tasks in this process and return the rows of `tasks.jsonl`."""
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(seed)
    out.mkdir(parents=True, exist_ok=True)
    data = np.load(data_path)
    data = {"train": data["train"], "test": data["test"]}
    pairs = task_pairs(seed, tasks, len(data["train"]))
    net = Net().to(device)
    net.train()
    learner = load_learner(learner_path)(net, device)
    gen = torch.Generator().manual_seed(seed)
    rows = []
    with (out / "tasks.jsonl").open("w") as log:
        for k in range(1, tasks + 1):
            row = run_task(
                net, learner, k, task_arrays(data, pairs[k - 1]), epochs, device, gen
            )
            rows.append(row)
            log.write(json.dumps(row) + "\n")
            log.flush()
            if save:
                torch.save(net.state_dict(), out / f"task_{k}.pt")
            if k % 50 == 0 or k == tasks:
                recent = float(np.mean([r["test_accuracy"] for r in rows[-50:]]))
                print(
                    json.dumps({"task": k, "mean_test_accuracy_last_50": recent}),
                    flush=True,
                )
    return rows


def main() -> None:
    """Command line entry."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner")
    ap.add_argument("seed", type=int)
    ap.add_argument("out", type=Path)
    ap.add_argument("--tasks", type=int, default=TASKS)
    ap.add_argument("--epochs", type=int, default=EPOCHS)
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    run(
        args.learner, args.seed, args.out, args.tasks, args.epochs, args.data, args.save
    )


if __name__ == "__main__":
    main()
