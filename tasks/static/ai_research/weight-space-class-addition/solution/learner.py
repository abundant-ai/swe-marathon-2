"""Reference learner: continual backpropagation (Dohare et al., Nature 2024, Algorithm 1).

The base learner (SGD with momentum, weight decay and the stepped learning rate) plus selective
re-initialisation: at every update each hidden layer tracks, per unit, a running contribution
utility (mean absolute activation times the summed magnitude of the unit's outgoing weights,
decay 0.99). Units older than the maturity threshold are eligible; each layer accumulates
REPLACEMENT_RATE times its number of eligible units per update and, whenever the accumulator
reaches one, re-initialises the eligible unit with the lowest bias-corrected utility: fresh
incoming weights from the initial distribution, zero bias, zero outgoing weights, zero age.

Utilities, ages and accumulators are saved to the state directory so that they carry over
from one increment to the next.
"""

from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn

LR = 0.03
MOMENTUM = 0.9
WEIGHT_DECAY = 5e-4
REPLACEMENT_RATE = 1e-5
MATURITY = 1000
DECAY = 0.99


class Learner:
    def __init__(self, net: nn.Module, state_dir: str, device: str) -> None:
        """Build the optimiser and load the unit statistics of earlier increments, if any."""
        self.net = net
        self.optimizer = torch.optim.SGD(
            net.parameters(), lr=LR, momentum=MOMENTUM, weight_decay=WEIGHT_DECAY
        )
        self.layers = [net.conv1, net.conv2, net.conv3, net.fc1, net.fc2]
        self.path = Path(state_dir) / "continual_backprop.pt"
        if self.path.exists():
            saved = torch.load(self.path, map_location=device, weights_only=True)
            self.utility, self.age, self.pending = (
                saved["utility"],
                saved["age"],
                saved["pending"],
            )
        else:
            sizes = [layer.weight.shape[0] for layer in self.layers[:-1]]
            self.utility = [torch.zeros(n, device=device) for n in sizes]
            self.age = [torch.zeros(n, device=device) for n in sizes]
            self.pending = [0.0 for _ in sizes]

    def start_increment(
        self, increment: int, classes: list[int], epochs: int, steps_per_epoch: int
    ) -> None:
        self.epochs = epochs

    def start_epoch(self, epoch: int) -> None:
        done = epoch / self.epochs
        scale = (
            1.0 if done < 0.3 else 0.2 if done < 0.6 else 0.04 if done < 0.8 else 0.008
        )
        for group in self.optimizer.param_groups:
            group["lr"] = LR * scale

    def update(self, x: torch.Tensor, y: torch.Tensor, mask: torch.Tensor) -> None:
        loss = F.cross_entropy(self.net(x) + mask, y)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        self.replace_units()

    @torch.no_grad()
    def replace_units(self) -> None:
        """Update unit utilities from the last forward pass and re-initialise as due."""
        for i, h in enumerate(self.net.activations):
            layer, consumer = self.layers[i], self.layers[i + 1].weight
            activity = (
                h.abs().mean(dim=(0, 2, 3)) if h.dim() == 4 else h.abs().mean(dim=0)
            )
            outgoing = (
                consumer.abs().sum(dim=(0, 2, 3))
                if consumer.dim() == 4
                else consumer.abs().sum(dim=0)
            )
            self.age[i] += 1
            self.utility[i].mul_(DECAY).add_((1 - DECAY) * activity * outgoing)
            eligible = self.age[i] > MATURITY
            self.pending[i] += REPLACEMENT_RATE * int(eligible.sum())
            while self.pending[i] >= 1.0 and bool(eligible.any()):
                self.pending[i] -= 1.0
                corrected = self.utility[i] / (1 - DECAY ** self.age[i])
                unit = int(
                    torch.where(
                        eligible, corrected, torch.full_like(corrected, float("inf"))
                    ).argmin()
                )
                fresh = torch.empty_like(layer.weight[unit : unit + 1])
                nn.init.kaiming_normal_(fresh, nonlinearity="relu")
                layer.weight[unit] = fresh[0]
                layer.bias[unit] = 0.0
                consumer[:, unit] = 0.0
                for tensor, index in (
                    (layer.weight, (unit,)),
                    (layer.bias, (unit,)),
                    (consumer, (slice(None), unit)),
                ):
                    momentum = self.optimizer.state.get(tensor, {}).get(
                        "momentum_buffer"
                    )
                    if momentum is not None:
                        momentum[index] = 0.0
                self.utility[i][unit] = 0.0
                self.age[i][unit] = 0.0
                eligible[unit] = False

    def end_increment(self) -> None:
        torch.save(
            {"utility": self.utility, "age": self.age, "pending": self.pending},
            self.path,
        )
