"""The update rule: one gradient step on a mixture of new and replayed data."""

from __future__ import annotations

import torch
from torch import nn

from plasticity_retention_learner.config import LearnerConfig


class Updater:
    """Owns the optimizer and turns a mini-batch into parameter updates.

    A step classifies the incoming examples together with a batch of replayed
    examples.  Replaying is what keeps the units of earlier classes from
    being driven down, and it needs no task identifier: the stored examples
    already carry their global output units.

    Attributes:
        network: The module whose parameters the updater moves.
        optimizer: The torch optimizer holding the running statistics.
    """

    def __init__(
        self,
        network: nn.Module,
        config: LearnerConfig,
        n_outputs: int,
        device: str,
        generator: torch.Generator | None = None,
    ) -> None:
        """Create the optimizer and the seen-class mask.

        Args:
            network: The module to train.
            config: The learner's hyper-parameters.
            n_outputs: Number of output units of the single head.
            device: Device the masks live on.
        """
        self.network = network
        self.config = config
        self.device = device
        self.generator = generator or torch.Generator(device="cpu")
        self.head = network.head
        groups = self._parameter_groups(config)
        if config.optimizer == "sgd":
            self.optimizer = torch.optim.SGD(
                groups, lr=config.lr, momentum=0.9, weight_decay=config.weight_decay
            )
        else:
            self.optimizer = torch.optim.AdamW(
                groups, lr=config.lr, weight_decay=config.weight_decay
            )
        self.seen_units = torch.zeros(n_outputs, dtype=torch.bool, device=device)

    def _parameter_groups(self, config: LearnerConfig) -> list[dict]:
        """Split the parameters into the head and the rest."""
        head = list(self.head.parameters())
        head_ids = {id(parameter) for parameter in head}
        features = [
            parameter
            for parameter in self.network.parameters()
            if id(parameter) not in head_ids
        ]
        return [
            {"params": features, "lr": config.lr * config.feature_lr_mult},
            {"params": head, "lr": config.lr * config.head_lr_mult},
        ]

    def mark_seen(self, labels: torch.Tensor) -> None:
        """Record the output units that have appeared in the stream.

        Args:
            labels: Int64 output-unit indices of an observed mini-batch.
        """
        self.seen_units[labels.detach().reshape(-1)] = True

    def loss(
        self, logits: torch.Tensor, labels: torch.Tensor
    ) -> torch.Tensor:
        """Return the training loss of a batch of logits.

        The incoming five classes contribute far more examples than any one
        stored class does, so the plain mean lets the head fit them at the
        expense of everything else.  With ``balance_loss`` every class in the
        batch contributes the same total weight instead, and with
        ``balance_power`` the correction can be softened.

        Args:
            logits: Raw outputs of the head, shape (batch, n_outputs).
            labels: Int64 output-unit indices, shape (batch,).

        Returns:
            A scalar loss.
        """
        if self.config.balance_loss:
            counts = torch.bincount(
                labels.detach(), minlength=logits.shape[1]
            ).to(logits.dtype)
            weight = counts.clamp(min=1.0)[labels].pow(-self.config.balance_power)
            weight = weight * (len(labels) / weight.sum())
            flat = torch.nn.functional.cross_entropy(
                logits,
                labels,
                reduction="none",
                label_smoothing=self.config.label_smoothing,
            )
            return (flat * weight).mean()
        if self.config.loss == "bce":
            target = torch.zeros_like(logits)
            target.scatter_(1, labels.reshape(-1, 1), 1.0)
            smoothing = self.config.label_smoothing
            if smoothing > 0.0:
                target = target * (1.0 - smoothing) + smoothing / logits.shape[1]
            return torch.nn.functional.binary_cross_entropy_with_logits(
                logits, target
            )
        if self.config.mask_unseen:
            logits = logits.masked_fill(
                ~self.seen_units.unsqueeze(0), -1.0e4
            )
        return torch.nn.functional.cross_entropy(
            logits,
            labels,
            label_smoothing=self.config.label_smoothing,
        )

    def step(
        self,
        inputs: torch.Tensor,
        labels: torch.Tensor,
        replay: tuple[torch.Tensor, torch.Tensor] | None = None,
    ) -> float:
        """Take one gradient step on the new examples and any replay.

        Args:
            inputs: Float32 incoming examples, shape (batch, C, H, W).
            labels: Their int64 output-unit indices.
            replay: Optional (inputs, labels) of stored examples.

        Returns:
            The loss value of the step, as a float.
        """
        if replay is not None:
            inputs = torch.cat([inputs, replay[0]], dim=0)
            labels = torch.cat([labels, replay[1]], dim=0)
        self.optimizer.zero_grad(set_to_none=True)
        if self.config.mixup > 0.0:
            order = torch.randperm(len(labels), generator=self.generator).to(labels.device)
            draw = float(torch.rand(1, generator=self.generator).item())
            weight = 1.0 - self.config.mixup * draw
            mixed = weight * inputs + (1.0 - weight) * inputs[order]
            logits = self.network(mixed)
            loss = weight * self.loss(logits, labels) + (1.0 - weight) * self.loss(
                logits, labels[order]
            )
        else:
            logits = self.network(inputs)
            loss = self.loss(logits, labels)
        loss.backward()
        if self.config.grad_clip > 0.0:
            torch.nn.utils.clip_grad_norm_(
                self.network.parameters(), self.config.grad_clip
            )
        self.optimizer.step()
        return float(loss.detach())

    def state_dict(self) -> dict:
        """Return the optimizer statistics for a checkpoint."""
        return self.optimizer.state_dict()

    def load_state_dict(self, saved: dict, seen_units: torch.Tensor) -> None:
        """Restore the optimizer statistics and the seen-class mask.

        Args:
            saved: A state dict written by :meth:`state_dict`.
            seen_units: The restored CPU mask of output units seen so far.
        """
        self.optimizer.load_state_dict(saved)
        self.seen_units = seen_units.to(self.device)
