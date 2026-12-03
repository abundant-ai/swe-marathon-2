"""The base learner: plain backpropagation, and your starting point.

Stochastic gradient descent with momentum 0.9 and step size 0.01 on the cross-entropy of every mini-batch.
The momentum buffers are never reset.

A learner is any class named `Learner` with these four methods. One object is built at the start of a run
and lives until its end.
"""

import torch
import torch.nn.functional as F

STEP_SIZE = 0.01
MOMENTUM = 0.9


class Learner:
    def __init__(self, net: torch.nn.Module, device: str) -> None:
        """Called once, before the first task.

        Args:
            net: The network to train, in training mode, with PyTorch's default initial weights. Change its
                parameters in place; do not replace the object or its layers.
            device: "cuda" or "cpu".
        """
        self.net = net
        self.optimizer = torch.optim.SGD(
            net.parameters(), lr=STEP_SIZE, momentum=MOMENTUM
        )

    def start_task(self, task: int, epochs: int, steps_per_epoch: int) -> None:
        """Called at the start of every task (1-based), after the two output units have been reset."""

    def update(self, x: torch.Tensor, y: torch.Tensor) -> None:
        """One training step.

        Args:
            x: Images [100, 3, 32, 32], float32 in [-1, 1].
            y: Labels [100], 0 or 1.
        """
        loss = F.cross_entropy(self.net(x), y)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def end_task(self) -> None:
        """Called after the last mini-batch of the task, before the network is tested."""
