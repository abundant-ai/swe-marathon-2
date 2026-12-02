"""The base learner: the paper's base deep-learning system, and your starting point.

Stochastic gradient descent with momentum 0.9 and weight decay 5e-4 on the cross-entropy of
the available classes. The learning rate starts at LR and is divided by 5 after 30%, 60% and
80% of an increment's epochs (the paper's 0.1, 0.02, 0.004, 0.0008 at epochs 0, 60, 120, 160
of 200), and starts again at LR with every increment.

A learner is any class named `Learner` with these five methods. The protocol builds a new
object at the start of every increment, so nothing kept on `self` survives an increment; write
what you need to `state_dir` in `end_increment` and read it back in `__init__`.
"""

import torch
import torch.nn.functional as F

LR = 0.03
MOMENTUM = 0.9
WEIGHT_DECAY = 5e-4


class Learner:
    def __init__(self, net: torch.nn.Module, state_dir: str, device: str) -> None:
        """Called at the start of every increment.

        Args:
            net: The network to train, already holding the previous increment's result and
                freshly initialised output units for the two arriving classes. Change its
                parameters in place; do not replace the object or its layers.
            state_dir: A directory that persists across the increments of one run.
            device: "cuda" or "cpu".
        """
        self.net = net
        self.optimizer = torch.optim.SGD(
            net.parameters(), lr=LR, momentum=MOMENTUM, weight_decay=WEIGHT_DECAY
        )

    def start_increment(
        self, increment: int, classes: list[int], epochs: int, steps_per_epoch: int
    ) -> None:
        """Called once, before the first epoch of the increment.

        Args:
            increment: 1 for the first two classes, up to 5.
            classes: The classes available now, in order of arrival.
            epochs: Epochs this increment will run.
            steps_per_epoch: Calls of `update` per epoch.
        """
        self.epochs = epochs

    def start_epoch(self, epoch: int) -> None:
        """Called before each epoch (0-based): sets the learning rate for it."""
        done = epoch / self.epochs
        scale = (
            1.0 if done < 0.3 else 0.2 if done < 0.6 else 0.04 if done < 0.8 else 0.008
        )
        for group in self.optimizer.param_groups:
            group["lr"] = LR * scale

    def update(self, x: torch.Tensor, y: torch.Tensor, mask: torch.Tensor) -> None:
        """One training step.

        Args:
            x: Augmented, normalised images [90, 3, 32, 32].
            y: Their class indices [90].
            mask: [10], 0 for available classes and a large negative number for the rest; add
                it to the logits so that classes not yet seen cannot be predicted.
        """
        loss = F.cross_entropy(self.net(x) + mask, y)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def end_increment(self) -> None:
        """Called after the last epoch, when the best-validation weights are back in `net`."""
