"""The base deep-learning system and its variants from the paper."""

import copy
import math
from dataclasses import dataclass

import torch
import torch.nn.functional as F
from torch import Tensor

from incremental_cifar.baselines.continual_backprop import UnitReplacement
from incremental_cifar.learner import Increment, RunContext
from incremental_cifar.resnet import ResNet18, initialize


@dataclass(frozen=True)
class SgdConfig:
    """Hyperparameters of the base system and its variants.

    The defaults are the paper's base system. Step-size milestones are
    fractions of an increment, so they scale with its length; see
    :func:`step_size_at`.

    Attributes:
        step_size: Step size at the start of each increment.
        momentum: SGD momentum.
        weight_decay: L2 penalty coefficient applied through the optimiser.
        decay_factor: Multiplier applied to the step size at each milestone.
        milestones: Fractions of an increment at which the step size decays.
        early_stopping: At the end of an increment, restore the weights with
            the best validation accuracy seen during it.
        reset_head: Reinitialise the output layer when new classes arrive.
        reset_network: Reinitialise every layer when new classes arrive.
        noise_std: Standard deviation of Gaussian noise added to every
            parameter after each step; zero disables it.
        replacement_rate: Fraction of mature units replaced per step in each
            layer by continual backpropagation; zero disables it.
        maturity_threshold: Steps a new unit is protected from replacement.
        utility_decay: Decay rate of the running feature magnitude used by
            continual backpropagation's utility.
    """

    step_size: float = 0.1
    momentum: float = 0.9
    weight_decay: float = 5e-4
    decay_factor: float = 0.2
    milestones: tuple[float, ...] = (0.3, 0.6, 0.8)
    early_stopping: bool = True
    reset_head: bool = False
    reset_network: bool = False
    noise_std: float = 0.0
    replacement_rate: float = 0.0
    maturity_threshold: int = 1000
    utility_decay: float = 0.99


def drop_epoch(fraction: float, epochs_per_increment: int) -> int:
    """Return the first epoch at which a step-size milestone is in effect.

    Args:
        fraction: Position of the milestone within an increment, in [0, 1].
        epochs_per_increment: Length of an increment in epochs.

    Returns:
        ``ceil(fraction * epochs_per_increment)``, with the product rounded
        to nine decimals first so that 0.3 * 200 is 60 and not just above it.
    """
    return math.ceil(round(fraction * epochs_per_increment, 9))


def step_size_at(config: SgdConfig, epoch: int, epochs_per_increment: int) -> float:
    """Return the step size for an epoch of an increment.

    The step size is constant within an epoch. A milestone at fraction ``f``
    of an increment of ``E`` epochs takes effect at the first epoch that
    starts at or after ``f * E``, which is epoch ``ceil(f * E)``. A milestone
    whose epoch is ``E`` or later falls after the increment and never applies.

    With the defaults the paper's 200 epochs drop at epochs 60, 120 and 160.
    The task's 3 epochs drop at epochs 1 and 2: the step size is 0.1, 0.02
    and 0.004 for the three epochs, and the third drop, at 80%, would fall at
    epoch 3 and is not reached.

    Args:
        config: Supplies the initial step size, the factor and the milestones.
        epoch: Zero-based epoch index within the increment.
        epochs_per_increment: Length of an increment in epochs.

    Returns:
        The initial step size multiplied by the decay factor once for every
        milestone in effect at ``epoch``.
    """
    reached = sum(
        1
        for fraction in config.milestones
        if epoch >= drop_epoch(fraction, epochs_per_increment)
    )
    return config.step_size * config.decay_factor**reached


class SgdLearner:
    """SGD with momentum on cross-entropy over the classes seen so far.

    Implements the :class:`incremental_cifar.learner.Learner` protocol.
    Optional behaviours are switched on through :class:`SgdConfig`.
    """

    def __init__(self, config: SgdConfig) -> None:
        """Store the hyperparameters; the network arrives in :meth:`setup`.

        Args:
            config: Hyperparameters for the whole run.
        """
        self.config = config

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Create the optimiser and, when enabled, the unit-replacement state.

        Args:
            net: The network to train in place.
            context: Run constants and the validation callback.
        """
        self.net = net
        self.context = context
        self.optimizer = torch.optim.SGD(
            net.parameters(),
            lr=self.config.step_size,
            momentum=self.config.momentum,
            weight_decay=self.config.weight_decay,
        )
        self.replacement: UnitReplacement | None = None
        if self.config.replacement_rate > 0:
            self.replacement = UnitReplacement(
                net,
                replacement_rate=self.config.replacement_rate,
                maturity_threshold=self.config.maturity_threshold,
                decay_rate=self.config.utility_decay,
            )
        self.best_accuracy = -1.0
        self.best_state: dict[str, Tensor] | None = None

    def begin_increment(self, increment: Increment) -> None:
        """Record the seen classes and apply any configured reinitialisation.

        Args:
            increment: The classes available from now on. Nothing is reset
                at the first increment, where the network is already fresh.
        """
        self.class_ids = increment.class_ids
        self.best_accuracy = -1.0
        self.best_state = None
        if increment.index == 0:
            return
        if self.config.reset_network:
            self.net.apply(initialize)
        elif self.config.reset_head:
            initialize(self.net.fc)

    def begin_epoch(self, epoch: int) -> None:
        """Set the step size for the epoch.

        Args:
            epoch: Zero-based epoch index within the increment.
        """
        step_size = step_size_at(
            self.config, epoch, self.context.spec.epochs_per_increment
        )
        for group in self.optimizer.param_groups:
            group["lr"] = step_size

    def train_step(self, images: Tensor, labels: Tensor) -> None:
        """Take one SGD step, then replace units and add noise if enabled.

        Args:
            images: Augmented, normalised mini-batch.
            labels: Positions into the seen-class order.
        """
        features: list[Tensor] | None = [] if self.replacement is not None else None
        logits = self.net(images, features)[:, self.class_ids]
        loss = F.cross_entropy(logits, labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()
        if self.replacement is not None and features is not None:
            self.replacement.step(features)
        if self.config.noise_std > 0:
            with torch.no_grad():
                for parameter in self.net.parameters():
                    parameter.add_(
                        torch.randn_like(parameter), alpha=self.config.noise_std
                    )

    def end_epoch(self, epoch: int) -> None:
        """Track the best validation accuracy of the increment.

        Args:
            epoch: Zero-based epoch index within the increment; unused.
        """
        if not self.config.early_stopping:
            return
        accuracy = self.context.validate()
        if accuracy > self.best_accuracy:
            self.best_accuracy = accuracy
            self.best_state = copy.deepcopy(self.net.state_dict())

    def end_increment(self) -> None:
        """Restore the best validated weights when early stopping is enabled."""
        if self.config.early_stopping and self.best_state is not None:
            self.net.load_state_dict(self.best_state)
