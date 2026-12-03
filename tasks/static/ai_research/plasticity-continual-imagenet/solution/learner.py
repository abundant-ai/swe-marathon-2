"""Reference learner: continual backpropagation (Dohare et al., Nature 2024) for the convolutional network.

The base learner's updates, plus selective re-initialisation of hidden units in the five hidden layers
(three convolutions, two dense layers), after the authors' code (lop/algos/convCBP.py, lop/algos/convGnT.py,
lop/imagenet/cfg/cbp.json).

A layer's features are its outputs after ReLU and, for the convolutions, after pooling. Every unit has an
age, a running mean feature f and a running utility u, both with decay 0.99. The utility of a unit for one
mini-batch is the mean of |feature - f_hat| times the mean magnitude of its outgoing weights, divided by the
mean magnitude of its incoming weights; f_hat is the bias-corrected mean. After every update each layer that
has a unit older than MATURITY updates accumulates REPLACEMENT_RATE times its number of units; the whole
part of the sum is the number of mature units replaced, lowest bias-corrected utility first. A replaced unit
gets fresh incoming weights, a zero bias and zero outgoing weights. A channel of the last convolution feeds
four inputs of the first dense layer (the 2x2 pooled map), and all four are its outgoing weights. The
momentum buffers are left as they are.
"""

import math

import torch
import torch.nn.functional as F

STEP_SIZE = 0.01
MOMENTUM = 0.9
REPLACEMENT_RATE = 3e-4
MATURITY = 100
DECAY = 0.99
LAST_MAP = 4  # inputs of fc1 per channel of conv3


class Learner:
    def __init__(self, net: torch.nn.Module, device: str) -> None:
        self.net = net
        self.optimizer = torch.optim.SGD(
            net.parameters(), lr=STEP_SIZE, momentum=MOMENTUM
        )
        self.chain = [net.conv1, net.conv2, net.conv3, net.fc1, net.fc2, net.head]
        sizes = [m.weight.shape[0] for m in self.chain[:-1]]
        self.utility = [torch.zeros(n, device=device) for n in sizes]
        self.mean = [torch.zeros(n, device=device) for n in sizes]
        self.age = [torch.zeros(n, device=device) for n in sizes]
        self.due = [0.0 for _ in sizes]
        self.features: list[torch.Tensor | None] = [None] * len(sizes)
        self.replaced = 0
        for j, module in enumerate(self.chain[:-1]):
            module.register_forward_hook(
                lambda _m, _i, out, j=j: self.features.__setitem__(j, out.detach())
            )

    def start_task(self, task: int, epochs: int, steps_per_epoch: int) -> None:
        """Nothing to prepare: the algorithm does not use task boundaries."""

    @torch.no_grad()
    def replace_units(self) -> None:
        """Update utilities from the last forward pass and replace the units that are due."""
        for j in range(len(self.utility)):
            incoming, outgoing = self.chain[j], self.chain[j + 1]
            conv, to_dense = incoming.weight.dim() == 4, outgoing.weight.dim() == 2
            f = torch.relu(self.features[j])
            if conv:
                f = F.max_pool2d(f, 2)
            self.age[j] += 1
            correction = 1 - DECAY ** self.age[j]
            if conv and to_dense:
                f = f.flatten(
                    1
                )  # [batch, channels * 4], the four inputs of a channel adjacent
                self.mean[j].mul_(DECAY).add_(
                    f.mean(0).view(-1, LAST_MAP).mean(1), alpha=1 - DECAY
                )
                centre = (
                    (self.mean[j] / correction).repeat_interleave(LAST_MAP).view(1, -1)
                )
                new = (
                    (outgoing.weight.abs().mean(0) * (f - centre).abs().mean(0))
                    .view(-1, LAST_MAP)
                    .mean(1)
                )
            elif conv:
                self.mean[j].mul_(DECAY).add_(f.mean((0, 2, 3)), alpha=1 - DECAY)
                centre = (self.mean[j] / correction).view(1, -1, 1, 1)
                new = outgoing.weight.abs().mean((0, 2, 3)) * (f - centre).abs().mean(
                    (0, 2, 3)
                )
            else:
                self.mean[j].mul_(DECAY).add_(f.mean(0), alpha=1 - DECAY)
                new = outgoing.weight.abs().mean(0) * (
                    f - self.mean[j] / correction
                ).abs().mean(0)
            new = new / incoming.weight.abs().flatten(1).mean(1)
            self.utility[j].mul_(DECAY).add_(new, alpha=1 - DECAY)

            mature = torch.where(self.age[j] > MATURITY)[0]
            if len(mature) == 0:
                continue
            self.due[j] += REPLACEMENT_RATE * len(self.age[j])
            count = int(self.due[j])
            if count == 0:
                continue
            self.due[j] -= count
            units = mature[
                torch.topk(-(self.utility[j] / correction)[mature], count)[1]
            ]
            bound = 1.0 / math.sqrt(incoming.weight[0].numel())
            incoming.weight[units] = torch.empty_like(incoming.weight[units]).uniform_(
                -bound, bound
            )
            incoming.bias[units] = 0.0
            if conv and to_dense:
                columns = (units * LAST_MAP).repeat_interleave(LAST_MAP) + torch.arange(
                    LAST_MAP, device=units.device
                ).repeat(len(units))
                outgoing.weight[:, columns] = 0.0
            else:
                outgoing.weight[:, units] = 0.0
            self.utility[j][units] = 0.0
            self.mean[j][units] = 0.0
            self.age[j][units] = 0.0
            self.replaced += count

    def update(self, x: torch.Tensor, y: torch.Tensor) -> None:
        """One gradient step, then the replacement step."""
        loss = F.cross_entropy(self.net(x), y)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        if REPLACEMENT_RATE > 0:
            self.replace_units()

    def end_task(self) -> None:
        """Nothing to do."""
