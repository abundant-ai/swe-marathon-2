"""Reference learner: continual backpropagation (Dohare et al., Nature 2024).

The base learner (SGD with momentum, weight decay, the stepped learning rate, mixed precision) plus selective
re-initialisation. Nine groups of hidden units are tracked: the inner units of each of the eight residual
blocks (output of conv1/bn1, consumed only by conv2 of the same block) and the 512 pooled units that feed the
linear layer (output of the last block's conv2/bn2). For each unit a running contribution utility is kept:
mean absolute activation times the summed magnitude of the unit's outgoing weights, decay 0.99. Units older
than the maturity threshold are eligible. Each group accumulates REPLACEMENT_RATE times its number of
eligible units per update and, whenever the accumulator reaches one, re-initialises the eligible unit with
the lowest bias-corrected utility: fresh incoming weights from the initial distribution, batch norm back to
identity, zero outgoing weights, zero age, zero momentum.

Utilities, ages and accumulators are saved to the state directory so that they carry over from one increment
to the next.
"""

from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn

LR = 0.1
MOMENTUM = 0.9
WEIGHT_DECAY = 5e-4
REPLACEMENT_RATE = 1e-5
MATURITY = 1000
DECAY = 0.99


class Learner:
    def __init__(self, net: nn.Module, state_dir: str, device: str) -> None:
        """Build the optimiser and load the unit statistics of earlier increments, if any."""
        self.net = net
        self.amp = device == "cuda"
        self.device = device
        self.optimizer = torch.optim.SGD(net.parameters(), lr=LR, momentum=MOMENTUM, weight_decay=WEIGHT_DECAY)
        self.scaler = torch.amp.GradScaler(enabled=self.amp)
        self.path = Path(state_dir) / "continual_backprop.pt"
        sizes = [block.conv1.out_channels for block in net.blocks] + [512]
        if self.path.exists():
            saved = torch.load(self.path, map_location=device, weights_only=True)
            self.utility, self.age, self.pending = saved["utility"], saved["age"], saved["pending"]
        else:
            self.utility = [torch.zeros(n, device=device) for n in sizes]
            self.age = [torch.zeros(n, device=device) for n in sizes]
            self.pending = [0.0 for _ in sizes]

    def start_increment(self, increment: int, classes: list[int], epochs: int, steps_per_epoch: int) -> None:
        self.epochs = epochs

    def start_epoch(self, epoch: int) -> None:
        done = epoch / self.epochs
        scale = 1.0 if done < 0.3 else 0.2 if done < 0.6 else 0.04 if done < 0.8 else 0.008
        for group in self.optimizer.param_groups:
            group["lr"] = LR * scale

    def update(self, x: torch.Tensor, y: torch.Tensor, mask: torch.Tensor) -> None:
        with torch.autocast(self.device, enabled=self.amp):
            loss = F.cross_entropy(self.net(x).float() + mask, y)
        self.optimizer.zero_grad(set_to_none=True)
        self.scaler.scale(loss).backward()
        self.scaler.step(self.optimizer)
        self.scaler.update()
        self.replace_units()

    def sites(self) -> list[tuple[torch.Tensor, nn.Conv2d, nn.BatchNorm2d, torch.Tensor]]:
        """Per group: activations of the last pass, the layer that produces the units, its batch norm, and the
        weight tensor that consumes them (units on its second axis)."""
        net = self.net
        groups = [(b.inner, b.conv1, b.bn1, b.conv2.weight) for b in net.blocks]
        last = net.blocks[-1]
        return [*groups, (net.features, last.conv2, last.bn2, net.fc.weight)]

    @torch.no_grad()
    def replace_units(self) -> None:
        """Update unit utilities from the last forward pass and re-initialise units as they fall due."""
        for i, (h, conv, bn, consumer) in enumerate(self.sites()):
            activity = h.float().abs().mean(dim=(0, 2, 3)) if h.dim() == 4 else h.float().abs().mean(dim=0)
            outgoing = consumer.abs().sum(dim=(0, 2, 3)) if consumer.dim() == 4 else consumer.abs().sum(dim=0)
            self.age[i] += 1
            self.utility[i].mul_(DECAY).add_((1 - DECAY) * activity * outgoing)
            eligible = self.age[i] > MATURITY
            self.pending[i] += REPLACEMENT_RATE * int(eligible.sum())
            while self.pending[i] >= 1.0 and bool(eligible.any()):
                self.pending[i] -= 1.0
                corrected = self.utility[i] / (1 - DECAY ** self.age[i])
                unit = int(torch.where(eligible, corrected, torch.full_like(corrected, float("inf"))).argmin())
                fresh = torch.empty_like(conv.weight[unit : unit + 1])
                nn.init.kaiming_normal_(fresh, nonlinearity="relu")
                conv.weight[unit] = fresh[0]
                bn.weight[unit] = 1.0
                bn.bias[unit] = 0.0
                bn.running_mean[unit] = 0.0
                bn.running_var[unit] = 1.0
                consumer[:, unit] = 0.0
                touched = (
                    (conv.weight, (unit,)),
                    (bn.weight, (unit,)),
                    (bn.bias, (unit,)),
                    (consumer, (slice(None), unit)),
                )
                for tensor, index in touched:
                    momentum = self.optimizer.state.get(tensor, {}).get("momentum_buffer")
                    if momentum is not None:
                        momentum[index] = 0.0
                self.utility[i][unit] = 0.0
                self.age[i][unit] = 0.0
                eligible[unit] = False

    def end_increment(self) -> None:
        torch.save({"utility": self.utility, "age": self.age, "pending": self.pending}, self.path)
