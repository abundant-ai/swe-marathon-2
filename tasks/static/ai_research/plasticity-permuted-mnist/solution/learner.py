"""Reference learner: continual backpropagation (Dohare et al., Nature 2024, Algorithm 1).

Plain stochastic gradient descent as in the base learner, plus selective re-initialisation of hidden units,
after the authors' code (lop/algos/cbp.py, lop/algos/gnt.py, lop/permuted_mnist/cfg/cbp.json). Every hidden
unit has an age, a running mean activation f and a running utility u, both with decay 0.99. The utility of
a unit for one image is |h - f_hat| * (mean magnitude of its outgoing weights) / (mean magnitude of its
incoming weights), with f_hat the bias-corrected mean activation. Units older than MATURITY steps are
eligible. Each layer accumulates REPLACEMENT_RATE times its number of eligible units per step; when the
sum reaches 1, the eligible unit with the lowest bias-corrected utility gets fresh incoming weights, a zero
bias and zero outgoing weights.

Forward and backward passes are written out by hand, which is faster than autograd for one image at a
time. Ages, means, utilities and accumulators are kept in `state_dir` between tasks.
"""

from pathlib import Path

import torch

STEP_SIZE = 0.003
REPLACEMENT_RATE = 1e-5
MATURITY = 100
DECAY = 0.99


class Learner:
    def __init__(self, net: torch.nn.Module, state_dir: str) -> None:
        self.layers = list(net.layers)
        self.path = Path(state_dir) / "continual_backprop.pt"
        device = self.layers[0].weight.device
        hidden = [layer.out_features for layer in self.layers[:-1]]
        self.utility = [torch.zeros(n, device=device) for n in hidden]
        self.mean = [torch.zeros(n, device=device) for n in hidden]
        self.age = [torch.zeros(n, device=device) for n in hidden]
        self.due = [0.0 for _ in hidden]
        self.replaced = 0
        if self.path.exists():
            saved = torch.load(self.path, map_location=device, weights_only=True)
            self.utility, self.mean, self.age = (
                saved["utility"],
                saved["mean"],
                saved["age"],
            )
            self.due, self.replaced = saved["due"], saved["replaced"]

    def start_task(self, task: int, examples: int) -> None:
        """Nothing to prepare: the algorithm does not use task boundaries."""

    @torch.no_grad()
    def update(self, x: torch.Tensor, y: torch.Tensor) -> None:
        """One gradient step on one image, then the replacement step."""
        hs = [x]
        for layer in self.layers[:-1]:
            hs.append(torch.relu(layer.weight @ hs[-1] + layer.bias))
        last = self.layers[-1]
        g = torch.softmax(last.weight @ hs[-1] + last.bias, 0)
        g[y] -= 1.0
        for i in range(len(self.layers) - 1, -1, -1):
            layer = self.layers[i]
            back = layer.weight.T @ g if i else None
            layer.weight.addr_(g, hs[i], alpha=-STEP_SIZE)
            layer.bias.add_(g, alpha=-STEP_SIZE)
            if i:
                g = back * (hs[i] > 0)
        if REPLACEMENT_RATE > 0:
            self.replace_units(hs)

    def replace_units(self, hs: list[torch.Tensor]) -> None:
        """Update ages, mean activations and utilities; re-initialise the units that are due."""
        for j in range(len(self.utility)):
            h, incoming, outgoing = hs[j + 1], self.layers[j], self.layers[j + 1]
            self.age[j] += 1
            self.mean[j].mul_(DECAY).add_(h, alpha=1 - DECAY)
            correction = 1 - DECAY ** self.age[j]
            contribution = (
                h - self.mean[j] / correction
            ).abs() * outgoing.weight.abs().mean(0)
            self.utility[j].mul_(DECAY).add_(
                contribution / incoming.weight.abs().mean(1), alpha=1 - DECAY
            )
            eligible = torch.where(self.age[j] > MATURITY)[0]
            self.due[j] += REPLACEMENT_RATE * len(eligible)
            count = int(self.due[j])
            if count == 0:
                continue
            self.due[j] -= count
            units = eligible[
                torch.topk(-(self.utility[j] / correction)[eligible], count)[1]
            ]
            bound = (6.0 / incoming.in_features) ** 0.5
            incoming.weight[units] = torch.empty_like(incoming.weight[units]).uniform_(
                -bound, bound
            )
            incoming.bias[units] = 0.0
            outgoing.weight[:, units] = 0.0
            self.utility[j][units] = 0.0
            self.mean[j][units] = 0.0
            self.age[j][units] = 0.0
            self.replaced += count

    def end_task(self) -> None:
        """Save what the next task's object needs."""
        state = {"utility": self.utility, "mean": self.mean, "age": self.age}
        torch.save({**state, "due": self.due, "replaced": self.replaced}, self.path)
