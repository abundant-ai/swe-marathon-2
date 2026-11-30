"""Label-permuted continual-learning stream and a small ReLU MLP trained with Adam.

Everything is plain numpy in float64 so a run is reproducible from its seeds.

Shapes follow the usual (out_features, in_features) convention:
    net.W[i] has shape (fan_out, fan_in), net.b[i] has shape (fan_out,)
    net.W[0 .. depth-1] are the hidden layers, net.W[depth] is the output layer.
"""

from __future__ import annotations

from itertools import pairwise

import numpy as np

N_POINTS = 600
DIM = 64
N_CLASSES = 10
STEPS_PER_TASK = 150
BATCH = 32
LR = 1e-3


def make_inputs(seed: int = 1234) -> np.ndarray:
    """The fixed pool of inputs every task draws from."""
    return np.random.default_rng(seed).standard_normal((N_POINTS, DIM))


def task_labels(task: int, seed: int) -> np.ndarray:
    """Random labels for task `task`. Each task relabels the same inputs."""
    rng = np.random.default_rng(10_000 * seed + task)
    return rng.integers(0, N_CLASSES, N_POINTS)


class Net:
    """ReLU MLP: DIM -> width (x depth) -> N_CLASSES."""

    def __init__(self, width: int, depth: int = 3, seed: int = 0):
        rng = np.random.default_rng(seed)
        dims = [DIM] + [width] * depth + [N_CLASSES]
        self.depth = depth
        self.W, self.b = [], []
        for fan_in, fan_out in pairwise(dims):
            bound = 1.0 / np.sqrt(fan_in)
            self.W.append(rng.uniform(-bound, bound, (fan_out, fan_in)))
            self.b.append(rng.uniform(-bound, bound, fan_out))

    def params(self) -> dict[str, np.ndarray]:
        out = {}
        for i, (w, b) in enumerate(zip(self.W, self.b)):
            out[f"W{i}"] = w
            out[f"b{i}"] = b
        return out

    def state(self) -> dict[str, list[np.ndarray]]:
        return {"W": [w.copy() for w in self.W], "b": [b.copy() for b in self.b]}

    def load(self, state: dict[str, list[np.ndarray]]) -> None:
        for i in range(len(self.W)):
            self.W[i][...] = state["W"][i]
            self.b[i][...] = state["b"][i]

    def forward(self, x: np.ndarray):
        """Return (logits, hidden activations after ReLU, cache for backward)."""
        acts, pre = [], []
        h = x
        for i in range(self.depth):
            z = h @ self.W[i].T + self.b[i]
            pre.append(z)
            h = np.maximum(z, 0.0)
            acts.append(h)
        logits = h @ self.W[-1].T + self.b[-1]
        return logits, acts, (x, pre, acts)

    def grads(self, logits, y, cache) -> tuple[float, dict[str, np.ndarray]]:
        x, pre, acts = cache
        n = len(y)
        z = logits - logits.max(1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(1, keepdims=True)
        loss = float(-np.log(p[np.arange(n), y] + 1e-300).mean())
        d = p
        d[np.arange(n), y] -= 1.0
        d /= n
        g = {}
        inputs = [x] + acts
        for i in range(self.depth, -1, -1):
            g[f"W{i}"] = d.T @ inputs[i]
            g[f"b{i}"] = d.sum(0)
            if i > 0:
                d = (d @ self.W[i]) * (pre[i - 1] > 0)
        return loss, g


class Adam:
    """Adam over a Net's parameters. First and second moments live in .m and .v,
    keyed like Net.params() ("W0", "b0", ...), with the same shapes as the parameters."""

    def __init__(self, net: Net, lr: float = LR, betas=(0.9, 0.999), eps: float = 1e-8):
        self.net, self.lr, self.betas, self.eps = net, lr, betas, eps
        self.m = {k: np.zeros_like(v) for k, v in net.params().items()}
        self.v = {k: np.zeros_like(v) for k, v in net.params().items()}
        self.t = 0

    def step(self, g: dict[str, np.ndarray]) -> None:
        self.t += 1
        b1, b2 = self.betas
        c1, c2 = 1 - b1**self.t, 1 - b2**self.t
        for k, p in self.net.params().items():
            self.m[k] = b1 * self.m[k] + (1 - b1) * g[k]
            self.v[k] = b2 * self.v[k] + (1 - b2) * g[k] ** 2
            p -= self.lr * (self.m[k] / c1) / (np.sqrt(self.v[k] / c2) + self.eps)


def evaluate(net: Net, X: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Accuracy on the task's full input pool and the fraction of dead hidden units."""
    logits, acts, _ = net.forward(X)
    acc = float((logits.argmax(1) == y).mean())
    dead = float(np.concatenate([(a.max(0) <= 0) for a in acts]).mean())
    return acc, dead


def train(
    net: Net,
    opt: Adam,
    tasks,
    seed: int,
    op=None,
    X=None,
    hook=None,
    batch_seed: int | None = None,
):
    """Train through `tasks`. After every Adam step the operator (if any) sees the
    minibatch's hidden activations through op.observe(acts) and then op.step() runs.
    `hook(step, net, acts, event)` is called after each step if given."""
    X = make_inputs() if X is None else X
    rng = np.random.default_rng(seed + 991 if batch_seed is None else batch_seed)
    accs, deads = [], []
    for task in tasks:
        y = task_labels(task, seed)
        for _ in range(STEPS_PER_TASK):
            idx = rng.integers(0, N_POINTS, BATCH)
            logits, acts, cache = net.forward(X[idx])
            _, g = net.grads(logits, y[idx], cache)
            opt.step(g)
            event = None
            if op is not None:
                op.observe(acts)
                event = op.step()
            if hook is not None:
                hook(opt.t, net, acts, event)
        acc, dead = evaluate(net, X, y)
        accs.append(acc)
        deads.append(dead)
    return accs, deads
