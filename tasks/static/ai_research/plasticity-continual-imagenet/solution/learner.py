"""Reference learner: continual backpropagation (Dohare et al., Nature 2024) for the convolutional network.

The base learner's updates, plus selective re-initialisation of hidden units in the five hidden layers
(three convolutions, two dense layers). A unit's utility is a running average (decay 0.99) of its mean
absolute activation over the mini-batch times the summed magnitude of its outgoing weights. After every
update each layer accumulates REPLACEMENT_RATE times its number of units older than MATURITY updates; when
the sum reaches 1, the mature unit with the lowest utility gets fresh incoming weights, zero outgoing
weights and zero momentum. A channel of the last convolution feeds four inputs of the first dense layer
(the 2x2 pooled map), and all four are treated as its outgoing weights.
"""

import math

import torch
import torch.nn.functional as F

STEP_SIZE = 0.01
MOMENTUM = 0.9
REPLACEMENT_RATE = 3e-4
MATURITY = 100
DECAY = 0.99


class Learner:
    def __init__(self, net: torch.nn.Module, device: str) -> None:
        self.net = net
        self.optimizer = torch.optim.SGD(
            net.parameters(), lr=STEP_SIZE, momentum=MOMENTUM
        )
        self.chain = [net.conv1, net.conv2, net.conv3, net.fc1, net.fc2, net.head]
        hidden = self.chain[:-1]
        self.utility = [torch.zeros(m.weight.shape[0], device=device) for m in hidden]
        self.age = [torch.zeros(m.weight.shape[0], device=device) for m in hidden]
        self.due = [0.0 for _ in hidden]
        self.activation: list[torch.Tensor | None] = [None] * len(hidden)
        self.replaced = 0
        for j, module in enumerate(hidden):
            module.register_forward_hook(
                lambda _m, _i, out, j=j: self.activation.__setitem__(j, out.detach())
            )

    def start_task(self, task: int, epochs: int, steps_per_epoch: int) -> None:
        """Nothing to prepare: the algorithm does not use task boundaries."""

    def outgoing(self, j: int) -> torch.Tensor:
        """Outgoing weights of hidden layer j as [units, everything else]."""
        w = self.chain[j + 1].weight.detach()
        units = self.chain[j].weight.shape[0]
        if w.dim() == 4:
            return w.transpose(0, 1).reshape(units, -1)
        return w.T.reshape(
            units, -1
        )  # for conv3 -> fc1 the four inputs of a channel are adjacent after flatten

    def reinitialise(self, j: int, unit: int) -> None:
        """Fresh incoming weights, zero outgoing weights and zero momentum for one unit."""
        incoming, nxt = self.chain[j], self.chain[j + 1]
        fan_in = incoming.weight[0].numel()
        bound = 1.0 / math.sqrt(fan_in)
        if nxt.weight.dim() == 4:
            out_index = (slice(None), unit)
        elif incoming.weight.dim() == 4:
            per = nxt.weight.shape[1] // incoming.weight.shape[0]
            out_index = (slice(None), slice(unit * per, (unit + 1) * per))
        else:
            out_index = (slice(None), unit)
        with torch.no_grad():
            incoming.weight[unit].uniform_(-bound, bound)
            incoming.bias[unit].uniform_(-bound, bound)
            nxt.weight[out_index] = 0.0
        for p, index in (
            (incoming.weight, unit),
            (incoming.bias, unit),
            (nxt.weight, out_index),
        ):
            buf = self.optimizer.state.get(p, {}).get("momentum_buffer")
            if buf is not None:
                buf[index] = 0.0
        self.utility[j][unit] = 0.0
        self.age[j][unit] = 0.0
        self.replaced += 1

    def replace_units(self) -> None:
        """Update utilities from the last forward pass and replace the units that are due."""
        for j in range(len(self.utility)):
            act = torch.relu(self.activation[j])
            dims = (0, 2, 3) if act.dim() == 4 else (0,)
            contribution = act.abs().mean(dims) * self.outgoing(j).abs().sum(1)
            self.utility[j].mul_(DECAY).add_(contribution, alpha=1 - DECAY)
            self.age[j] += 1
            mature = self.age[j] > MATURITY
            self.due[j] += REPLACEMENT_RATE * int(mature.sum())
            while self.due[j] >= 1.0 and mature.any():
                self.due[j] -= 1.0
                unit = int(torch.where(mature, self.utility[j], torch.inf).argmin())
                self.reinitialise(j, unit)
                mature[unit] = False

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
