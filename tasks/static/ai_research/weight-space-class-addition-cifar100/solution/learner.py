"""Reference learner: continual backpropagation for ResNet-18, a port of the authors' implementation.

The base learner's updates (SGD with momentum, weight decay, the stepped learning rate, momentum carried
across increments, mixed precision) followed, after every update, by the generate-and-test step of
`lop/algos/res_gnt.py` in github.com/shibhansh/loss-of-plasticity (Dohare et al., Nature 2024), with the
settings of its `continual_backpropagation.json`: replacement rate 1e-5, maturity threshold 1,000,
"contribution" utility.

The 17 convolutions outside the shortcuts and the linear layer are treated as one chain. The hidden units
of layer i are the output channels of convolution i; their features are the activations after its batch
norm and ReLU (for the second convolution of a block, the block output; for the last convolution, the 512
pooled features), and their outgoing weights are the input weights of layer i + 1. As in that code:

- every unit's age grows by 1 per update, and its activation statistic grows by (1 - 0.99) times its mean
  absolute activation over the mini-batch (the statistic is a running sum; it is never decayed or cleared);
- once a layer has a unit older than the maturity threshold, it accumulates replacement rate times its
  number of units per update; whenever the sum reaches a whole number, that many mature units with the
  lowest utility are replaced, the utility being the statistic times the mean magnitude of the outgoing
  weights;
- a replaced unit gets incoming weights drawn from a normal distribution with standard deviation
  sqrt(2 / fan_in), zero bias, zero outgoing weights, zero age, and its batch norm set to scale 1, shift 0,
  running mean 0 and running variance 1. The optimiser's momentum is not touched.

Ages, statistics and accumulators are saved to the state directory and carry over between increments.
"""

import math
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
        """Build the optimiser and load the optimiser and unit statistics of earlier increments, if any."""
        self.net = net
        self.amp = device == "cuda"
        self.device = device
        self.optimizer = torch.optim.SGD(net.parameters(), lr=LR, momentum=MOMENTUM, weight_decay=WEIGHT_DECAY)
        self.scaler = torch.amp.GradScaler(enabled=self.amp)
        self.path = Path(state_dir) / "continual_backprop.pt"
        self.layers = [net.conv1] + [conv for b in net.blocks for conv in (b.conv1, b.conv2)] + [net.fc]
        self.norms = [net.bn1] + [bn for b in net.blocks for bn in (b.bn1, b.bn2)]
        hidden = self.layers[:-1]
        self.stds = [math.sqrt(2.0 / (c.in_channels * c.kernel_size[0] * c.kernel_size[1])) for c in hidden]
        self.age = [torch.zeros(c.out_channels, device=device) for c in hidden]
        self.magnitude = [torch.zeros(c.out_channels, device=device) for c in hidden]
        self.pending = [0.0 for _ in hidden]
        self.replaced = 0
        if self.path.exists():
            saved = torch.load(self.path, map_location=device, weights_only=True)
            self.optimizer.load_state_dict(saved["optimizer"])
            self.age, self.magnitude, self.pending = saved["age"], saved["magnitude"], saved["pending"]
            self.replaced = saved["replaced"]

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
        self.generate_and_test()

    def features(self) -> list[torch.Tensor]:
        """Activations of the last forward pass, one per hidden layer of the chain."""
        net = self.net
        out = [net.stem] + [h for b in net.blocks for h in (b.inner, b.out)]
        out[-1] = net.features
        return out

    @torch.no_grad()
    def generate_and_test(self) -> None:
        """Update ages and activation statistics; replace the units that fall due."""
        for i, h in enumerate(self.features()):
            layer, nxt, bn = self.layers[i], self.layers[i + 1], self.norms[i]
            self.age[i] += 1
            dims = (0, 2, 3) if h.dim() == 4 else (0,)
            self.magnitude[i] += (1 - DECAY) * h.float().abs().mean(dim=dims)
            eligible = torch.where(self.age[i] > MATURITY)[0]
            if len(eligible) == 0:
                continue
            self.pending[i] += REPLACEMENT_RATE * layer.out_channels
            count = int(self.pending[i])
            self.pending[i] -= count
            if count == 0:
                continue
            outgoing = nxt.weight.abs().mean(dim=(0, 2, 3)) if nxt.weight.dim() == 4 else nxt.weight.abs().mean(dim=0)
            utility = outgoing * self.magnitude[i]
            units = eligible[torch.topk(-utility[eligible], min(count, len(eligible)))[1]]
            layer.weight[units] = torch.randn_like(layer.weight[units]) * self.stds[i]
            layer.bias[units] = 0.0
            nxt.weight[:, units] = 0.0
            self.age[i][units] = 0.0
            bn.weight[units] = 1.0
            bn.bias[units] = 0.0
            bn.running_mean[units] = 0.0
            bn.running_var[units] = 1.0
            self.replaced += len(units)

    def end_increment(self) -> None:
        state = {"optimizer": self.optimizer.state_dict(), "age": self.age, "magnitude": self.magnitude}
        torch.save({**state, "pending": self.pending, "replaced": self.replaced}, self.path)
