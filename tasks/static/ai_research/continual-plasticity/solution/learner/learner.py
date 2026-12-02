"""The learner: wires the mechanisms into the harness's ``Learner`` calls."""

import torch.nn.functional as F
from incremental_cifar.learner import Increment, RunContext
from incremental_cifar.resnet import ResNet18
from torch import Tensor

from learner.checkpoint import BestCheckpoint, Checkpoint
from learner.config import LoadBalancingConfig
from learner.controller import FiringRateController
from learner.folding import BiasFolding
from learner.forward import balanced_forward
from learner.optimizer import build_optimizer
from learner.schedule import step_size_at
from learner.sites import activation_sites


class LoadBalancedLearner:
    """SGD on the harness's ResNet-18 with firing-rate control of every ReLU.

    Implements :class:`incremental_cifar.learner.Learner`.

    Between ``begin_increment`` and ``end_increment`` the network holds the
    trained form: its batch-norm shifts are the parameters SGD updates, and
    the load-balancing shifts live in the controller. Whenever the harness
    reads the state dict (a validation request, or the result of an
    increment) the network holds the folded form, a plain ResNet-18 that
    computes the same function in evaluation mode.
    """

    def __init__(self, config: LoadBalancingConfig) -> None:
        """Store the hyperparameters; the network arrives in :meth:`setup`.

        Args:
            config: Hyperparameters for the whole run.
        """
        self.config = config

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Create the controller, the optimiser and the folding for the network.

        Args:
            net: The network to train in place.
            context: Run constants, the device and the validation callback.
        """
        config = self.config
        self.net = net
        self.context = context
        sites = activation_sites(net)
        self.controller = FiringRateController(
            [site.channels for site in sites],
            min_rate=config.min_rate,
            max_rate=config.max_rate,
            momentum=config.rate_momentum,
            step=config.offset_step,
            initial_rate=config.initial_rate,
            device=context.device,
            enabled=config.balance,
        )
        self.folding = BiasFolding(sites)
        self.optimizer = build_optimizer(net, config)
        self.best = BestCheckpoint()

    def begin_increment(self, increment: Increment) -> None:
        """Record the seen classes and return the network to its trained form.

        Args:
            increment: The classes available from now on.
        """
        self.class_ids = increment.class_ids
        self.best.reset()
        if self.folding.folded:
            self.folding.unfold()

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
        """Take one SGD step; the forward pass moves the shifts.

        Args:
            images: Augmented, normalised mini-batch.
            labels: Positions into the seen-class order.
        """
        logits = balanced_forward(self.net, images, self.controller)
        loss = F.cross_entropy(logits[:, self.class_ids], labels)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        self.optimizer.step()

    def end_epoch(self, epoch: int) -> None:
        """Validate the folded network and remember the best state.

        Args:
            epoch: Zero-based epoch index within the increment; unused.
        """
        if not self.config.early_stopping:
            return
        self.folding.fold(self.controller.offsets)
        try:
            accuracy = self.context.validate()
        finally:
            self.folding.unfold()
        if self.best.improved(accuracy):
            self.best.keep(accuracy, self._checkpoint())

    def end_increment(self) -> None:
        """Return to the best state of the increment and leave it folded.

        The next increment continues from that state: ``begin_increment``
        unfolds it again.
        """
        checkpoint = self.best.checkpoint
        if self.config.early_stopping and checkpoint is not None:
            self.net.load_state_dict(checkpoint.weights)
            self.controller.restore(checkpoint.controller)
        self.folding.fold(self.controller.offsets)

    def _checkpoint(self) -> Checkpoint:
        """Copy the trained-form weights and the controller's statistics.

        Returns:
            A checkpoint that later training does not change.
        """
        weights = {
            name: value.detach().clone()
            for name, value in self.net.state_dict().items()
        }
        return Checkpoint(weights, self.controller.state())
