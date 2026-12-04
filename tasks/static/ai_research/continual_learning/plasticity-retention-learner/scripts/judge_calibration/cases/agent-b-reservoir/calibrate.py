"""Correcting the head for the imbalance of the stream.

The stream shows five classes at a time and every other class is only ever
seen again through the small reservoir, so the head's logits drift upwards
for whatever was taught most recently.  The measurement, in contrast, is
balanced across classes.  This unit shifts the head's biases so that the
stored examples of every class score the same on average, which removes that
drift.  It reads only the reservoir, so it needs no task identifier.
"""

from __future__ import annotations

import torch
from torch import nn

from plasticity_retention_learner.augment import Augmenter


class HeadCalibrator:
    """Equalises the per-class mean logit of the head on the reservoir.

    The correction is a shift of the head's bias, so it changes the decision
    between classes but never the order of a class's own examples.  Because
    the shift is computed from data the learner has already seen, it stays
    inside the constraint that nothing is known in advance.

    Attributes:
        network: The module whose head is corrected.
        chunk: Examples per forward pass.
    """

    def __init__(self, network: nn.Module, chunk: int = 512) -> None:
        """Remember the module and the forward-pass size.

        Args:
            network: The module whose head is corrected.
            chunk: Examples per forward pass over the reservoir.
        """
        self.network = network
        self.chunk = int(chunk)

    @torch.no_grad()
    def run(self, buffer, device: str) -> float:
        """Shift the head biases of the classes held in the reservoir.

        Args:
            buffer: The sample store to calibrate against.
            device: Device the reservoir lives on.

        Returns:
            The largest bias shift that was applied.
        """
        count = len(buffer)
        if count == 0 or self.network.head.bias is None:
            return 0.0
        inputs = buffer.inputs[:count].to(torch.float32).div_(255.0)
        labels = buffer.labels[:count]
        was_training = self.network.training
        self.network.eval()
        logits = []
        for start in range(0, count, self.chunk):
            logits.append(self.network(inputs[start : start + self.chunk]))
        logits = torch.cat(logits, dim=0)
        if was_training:
            self.network.train()
        own = logits.gather(1, labels.reshape(-1, 1)).reshape(-1)
        classes = int(self.network.head.out_features)
        sums = torch.zeros(classes, device=own.device, dtype=own.dtype)
        counts = torch.zeros(classes, device=own.device, dtype=own.dtype)
        sums.index_add_(0, labels, own)
        counts.index_add_(0, labels, torch.ones_like(own))
        present = counts > 0
        means = torch.zeros_like(sums)
        means[present] = sums[present] / counts[present]
        target = means[present].mean()
        shift = torch.zeros_like(sums)
        shift[present] = means[present] - target
        self.network.head.bias.sub_(shift)
        return float(shift.abs().max())


class HeadRefresher:
    """Refits the head on the reservoir, with the rest of the network frozen.

    The features keep more about the earlier classes than the head exposes:
    a head fitted to the stored examples alone scores markedly better on the
    earlier tasks than the head that the stream produced.  This unit closes
    part of that gap by taking a few head-only steps on augmented stored
    examples, where every class is weighted the same.

    Attributes:
        network: The module whose head is refreshed.
        head: The head that is trained; the network's own module.
    """

    def __init__(
        self,
        network: nn.Module,
        config,
        index_generator: torch.Generator,
        augment_generator: torch.Generator,
        device: str,
    ) -> None:
        """Create the head-only optimizer and the augmenter.

        Args:
            network: The module whose head is refreshed.
            config: The learner's hyper-parameters.
            index_generator: Source of randomness for the example draws.
            augment_generator: Source of randomness for the augmentation.
            device: Device the reservoir lives on.
        """
        self.network = network
        self.head = network.head
        self.device = device
        self.config = config
        self.index_generator = index_generator
        self.augmenter = Augmenter(
            config.augment_pad, config.augment_flip, augment_generator, device
        )

    def run(self, buffer) -> float:
        """Take the configured head-only steps on the reservoir.

        Args:
            buffer: The sample store to fit the head on.

        Returns:
            The mean loss of the last refresh step.
        """
        count = len(buffer)
        if count == 0 or self.config.refresh_steps <= 0:
            return 0.0
        # A fresh optimizer each time: the refresh keeps no state of its own,
        # so nothing extra has to go into the checkpoint.
        optimizer = torch.optim.AdamW(self.head.parameters(), lr=self.config.refresh_lr)
        was_training = self.network.training
        loss_value = 0.0
        try:
            self.network.eval()
            self.network.head = nn.Identity()
            for _ in range(self.config.refresh_steps):
                index = torch.randint(
                    0, count, (self.config.refresh_batch,),
                    generator=self.index_generator,
                ).to(self.device)
                inputs = buffer.inputs[index].to(torch.float32).div_(255.0)
                with torch.no_grad():
                    features = self.network(self.augmenter(inputs))
                optimizer.zero_grad(set_to_none=True)
                loss = torch.nn.functional.cross_entropy(
                    self.head(features), buffer.labels[index]
                )
                loss.backward()
                optimizer.step()
                loss_value = float(loss.detach())
        finally:
            self.network.head = self.head
            if was_training:
                self.network.train()
        return loss_value
