"""The fixed procedure a learner is run through: Online Permuted MNIST.

The setting is the Online Permuted MNIST experiment of Dohare et al., "Loss of plasticity in deep continual
learning" (Nature 2024), following the authors' code (github.com/shibhansh/loss-of-plasticity,
lop/permuted_mnist), with 200 tasks instead of 800: a network with three hidden layers of 2,000 ReLU units.

A run is a sequence of tasks. Every task is MNIST with one fixed random permutation of the 784 pixels, new
for each task. Within a task the 60,000 training images arrive once each, in random order, one at a time.
For every image the learner is given the image and its label and changes the network in place. There are no
mini-batches, no second pass and no signal that a task has ended other than the calls below. The network is
never reset by the protocol.

A task runs in one process: `run_task` loads the network the previous task saved, builds a new `Learner`,
streams the task and saves `task_K.pt` (the network) and `task_K.json` (the online accuracy: the fraction of
images the network classified correctly before learning from them). A learner that needs anything else to
survive a task writes it to `state_dir`.

usage: python protocol.py LEARNER.py SEED OUT_DIR [--tasks N] [--examples N] [--data PATH] [--task K]
"""

import argparse
import importlib.util
import itertools
import json
import time
from pathlib import Path

import numpy as np
import torch

TASKS = 200
EXAMPLES = 60_000
HIDDEN = 2000
PIXELS, CLASSES = 784, 10
DATA = "/app/data/mnist_train.npz"


class Net(torch.nn.Module):
    """784 -> 2000 -> 2000 -> 2000 -> 10 with ReLU; `layers` holds the four Linear modules in order."""

    def __init__(self) -> None:
        super().__init__()
        sizes = [PIXELS, HIDDEN, HIDDEN, HIDDEN, CLASSES]
        self.layers = torch.nn.ModuleList(
            torch.nn.Linear(a, b) for a, b in itertools.pairwise(sizes)
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        for layer in self.layers[:-1]:
            x = torch.relu(layer(x))
        return self.layers[-1](x)


def init_network(net: Net, seed: int) -> None:
    """Kaiming-uniform weights (gain for ReLU on the hidden layers, 1 on the output layer) and zero biases."""
    gen = torch.Generator().manual_seed(seed)
    with torch.no_grad():
        for i, layer in enumerate(net.layers):
            gain = 6.0 if i < len(net.layers) - 1 else 3.0
            bound = (gain / layer.in_features) ** 0.5
            layer.weight.copy_(
                (torch.rand(layer.weight.shape, generator=gen) * 2 - 1) * bound
            )
            layer.bias.zero_()


def permutation(seed: int, task: int) -> np.ndarray:
    """The pixel permutation of a task (1-based)."""
    return np.random.default_rng([seed, task, 0]).permutation(PIXELS)


def task_stream(
    images: np.ndarray, labels: np.ndarray, seed: int, task: int, examples: int
) -> tuple:
    """(permuted images float32 in [0, 1], labels) of a task in arrival order."""
    order = np.random.default_rng([seed, task, 1]).permutation(len(images))[:examples]
    x = (
        images[order]
        .reshape(len(order), PIXELS)[:, permutation(seed, task)]
        .astype(np.float32)
        / 255.0
    )
    return x, labels[order].astype(np.int64)


def load_learner(path: str):
    """Import the learner file and return its `Learner` class."""
    spec = importlib.util.spec_from_file_location("submitted_learner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Learner


def run_task(learner_path: str, seed: int, out: Path, task: int, stream: tuple) -> dict:
    """Run one task on an already permuted and ordered stream and save its result.

    Args:
        learner_path: File defining `Learner`.
        seed: Initial weights and random streams of the run.
        out: Run directory; holds `task_K.pt`, `task_K.json` and `state/`.
        task: 1-based task to run; task K needs `task_{K-1}.pt` in `out`.
        stream: (images [n, 784] float32, labels [n] int64) in arrival order.

    Returns:
        The row written to `task_K.json`.
    """
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.set_num_threads(1)
    torch.manual_seed(seed * 100_000 + task)
    out.mkdir(parents=True, exist_ok=True)
    state_dir = out / "state"
    state_dir.mkdir(exist_ok=True)
    net = Net()
    if task > 1:
        net.load_state_dict(torch.load(out / f"task_{task - 1}.pt", weights_only=True))
    else:
        init_network(net, seed)
    net.to(device)
    x, y = (
        torch.from_numpy(stream[0]).to(device),
        torch.from_numpy(stream[1]).to(device),
    )
    learner = load_learner(learner_path)(net, str(state_dir))
    learner.start_task(task, len(x))
    hits, started = torch.zeros((), dtype=torch.long, device=device), time.time()
    for i in range(len(x)):
        with torch.no_grad():
            hits += net(x[i]).argmax() == y[i]
        learner.update(x[i], y[i])
    learner.end_task()
    hits = int(hits)
    torch.save(
        {k: v.cpu() for k, v in net.state_dict().items()}, out / f"task_{task}.pt"
    )
    row = {
        "task": task,
        "examples": len(x),
        "online_accuracy": hits / len(x),
        "seconds": time.time() - started,
    }
    (out / f"task_{task}.json").write_text(json.dumps(row) + "\n")
    return row


def main() -> None:
    """Run all tasks of a run, or one of them with --task."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner")
    ap.add_argument("seed", type=int)
    ap.add_argument("out", type=Path)
    ap.add_argument("--tasks", type=int, default=TASKS)
    ap.add_argument("--examples", type=int, default=EXAMPLES)
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--task", type=int, default=0)
    args = ap.parse_args()
    data = np.load(args.data)
    for k in [args.task] if args.task else range(1, args.tasks + 1):
        stream = task_stream(
            data["images"], data["labels"], args.seed, k, args.examples
        )
        print(
            json.dumps(run_task(args.learner, args.seed, args.out, k, stream)),
            flush=True,
        )


if __name__ == "__main__":
    main()
