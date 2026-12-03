"""The base learner: plain backpropagation, and your starting point.

One step of stochastic gradient descent on the cross-entropy of every image, step size 0.003, no momentum.

A learner is any class named `Learner` with these four methods. The protocol builds a new object at the
start of every task, so nothing kept on `self` survives a task; write what you need to `state_dir` in
`end_task` and read it back in `__init__`.
"""

import torch
import torch.nn.functional as F

STEP_SIZE = 0.003


class Learner:
    def __init__(self, net: torch.nn.Module, state_dir: str) -> None:
        """Called at the start of every task.

        Args:
            net: The network, holding the previous task's result. `net.layers` are its four Linear
                modules. Change their parameters in place; do not replace the object or its layers.
            state_dir: A directory that persists across the tasks of one run.
        """
        self.net = net
        self.optimizer = torch.optim.SGD(net.parameters(), lr=STEP_SIZE)

    def start_task(self, task: int, examples: int) -> None:
        """Called once before the first image of the task (1-based) of `examples` images."""

    def update(self, x: torch.Tensor, y: torch.Tensor) -> None:
        """Learn from one image.

        Args:
            x: The permuted image, [784] float32 in [0, 1], on the device the network is on.
            y: Its class, a 0-dimensional int64 tensor.
        """
        loss = F.cross_entropy(self.net(x).unsqueeze(0), y.unsqueeze(0))
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def end_task(self) -> None:
        """Called after the last image of the task, before the network is saved."""
