"""Class-incremental CIFAR-100 with a fixed ResNet-18.

The problem follows the incremental CIFAR-100 experiment of Dohare et al.,
"Loss of plasticity in deep continual learning" (Nature, 2024). The package
owns the data, the network and the training schedule; a learner owns how the
network's parameters change. See the README beside this package.
"""

from incremental_cifar.learner import Increment, Learner, RunContext
from incremental_cifar.spec import PAPER_SPEC, TASK_SPEC, ProblemSpec

__all__ = [
    "PAPER_SPEC",
    "TASK_SPEC",
    "Increment",
    "Learner",
    "ProblemSpec",
    "RunContext",
]
