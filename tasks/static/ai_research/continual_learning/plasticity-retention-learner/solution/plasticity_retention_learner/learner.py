"""The learner: Adam on new and replayed examples, with a pull to the start."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network, network_bytes

from plasticity_retention_learner.store import BalancedStore

FILE_MARGIN_BYTES = 64_000
# The file holds the network and Adam's two moment estimates.
NETWORK_COPIES = 3


@dataclasses.dataclass(frozen=True)
class Settings:
    """One configuration for every stream.

    Attributes:
        activation: Activation passed to build_network.
        normalization: Normalisation passed to build_network.
        learning_rate: Adam step size.
        pull_strength: Weight of the squared distance to the initial
            weights; 0 turns the pull off.
        store_side: Height and width at which replayed images are kept;
            0 turns replay off.
        replay_batch: Replayed examples per update.
        updates: Adam steps per incoming batch.
        flip: Flip a random half of the images left to right.
        mask_new_loss: Restrict the loss on incoming examples to the
            classes present in the batch.
    """

    activation: str = "silu"
    normalization: str = "layer"
    learning_rate: float = 2e-3
    pull_strength: float = 1e-4
    store_side: int = 16
    replay_batch: int = 96
    updates: int = 2
    flip: bool = True
    mask_new_loss: bool = True


class Learner:
    """Adam with class-balanced replay, a masked loss, and a pull to the start."""

    settings = Settings()

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network, its optimizer, and the replay store.

        Args:
            spec: The stream's specification.
            seed: Seed of the initial weights and of every random draw.
        """
        settings = self.settings
        self.spec = spec
        self.seed = seed
        torch.manual_seed(seed)
        self.network = build_network(spec, settings.activation, settings.normalization)
        # The start is rebuilt from the seed on load, so it costs no state.
        self.initial = (
            [p.detach().clone() for p in self.network.parameters()]
            if settings.pull_strength > 0
            else None
        )
        self.optimizer = torch.optim.Adam(
            self.network.parameters(),
            lr=settings.learning_rate,
            fused=torch.device(spec.device).type == "cuda",
        )
        self.store = None
        if settings.store_side:
            free = (
                spec.state_limit_bytes
                - NETWORK_COPIES * network_bytes(self.network)
                - FILE_MARGIN_BYTES
            )
            capacity = free // (spec.input_shape[0] * settings.store_side**2 + 8)
            if capacity > 0:
                self.store = BalancedStore(
                    capacity,
                    spec.input_shape,
                    settings.store_side,
                    spec.n_outputs,
                    spec.device,
                )
                self.store.generator.manual_seed(seed)
        self.noise = torch.Generator().manual_seed(seed + 5)

    def _flip(self, images: torch.Tensor) -> torch.Tensor:
        """Flip a random half of the images left to right."""
        chosen = torch.rand(len(images), generator=self.noise) < 0.5
        return torch.where(
            chosen.to(images.device)[:, None, None, None], images.flip(3), images
        )

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take the configured number of steps on the batch and replayed examples.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).
            labels: Output-unit indices, shape (batch,).
        """
        settings = self.settings
        self.network.train()
        count = len(labels)
        for _ in range(settings.updates):
            replay = self.store is not None and len(self.store) >= count
            inputs_all = inputs
            if replay:
                old_inputs, old_labels = self.store.sample(settings.replay_batch)
                inputs_all = torch.cat((inputs, old_inputs))
            if settings.flip:
                inputs_all = self._flip(inputs_all)
            logits = self.network(inputs_all)
            new_logits = logits[:count]
            if settings.mask_new_loss:
                present = torch.zeros(
                    logits.shape[1], dtype=torch.bool, device=logits.device
                )
                present[labels] = True
                new_logits = new_logits.masked_fill(~present, -1e9)
            loss = torch.nn.functional.cross_entropy(new_logits, labels)
            if replay:
                loss = loss + torch.nn.functional.cross_entropy(
                    logits[count:], old_labels
                )
            self.optimizer.zero_grad(set_to_none=True)
            loss.backward()
            if self.initial is not None:
                with torch.no_grad():
                    for parameter, start in zip(
                        self.network.parameters(), self.initial, strict=True
                    ):
                        parameter.grad.add_(
                            parameter - start, alpha=2.0 * settings.pull_strength
                        )
            self.optimizer.step()
        if self.store is not None:
            self.store.add(inputs, labels)

    def save(self, path: Path) -> None:
        """Write everything the learner carries to one file.

        Args:
            path: Destination of the checkpoint.
        """
        saved = {
            "network": self.network.state_dict(),
            "network_options": {
                "activation": self.settings.activation,
                "normalization": self.settings.normalization,
            },
            "optimizer": self.optimizer.state_dict(),
            "seed": self.seed,
            "noise": self.noise.get_state(),
        }
        if self.store is not None:
            saved["store"] = self.store.state()
        torch.save(saved, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save().

        Args:
            path: A checkpoint written by save().
            spec: The stream's specification.

        Returns:
            A learner that continues exactly as the one that wrote the file.
        """
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, int(saved["seed"]))
        learner.network.load_state_dict(saved["network"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.noise.set_state(saved["noise"].cpu())
        if learner.store is not None:
            learner.store.restore(
                {
                    key: value.cpu() if isinstance(value, torch.Tensor) else value
                    for key, value in saved["store"].items()
                }
            )
        return learner
