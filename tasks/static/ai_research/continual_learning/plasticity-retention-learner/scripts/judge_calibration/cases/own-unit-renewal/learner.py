"""The learner: one Adam step per batch, with the parts config.py turns on."""

from __future__ import annotations

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec, build_network, network_bytes

from plasticity_retention_learner import config
from plasticity_retention_learner.renew import Renewal, forward_with_features
from plasticity_retention_learner.store import Reservoir

FILE_MARGIN_BYTES = 64_000


class Learner:
    """Adam with optional pull to the start, replay, and unit renewal."""

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        """Create the network, its optimizer, and the parts in use."""
        self.spec = spec
        self.seed = seed
        torch.manual_seed(seed)
        self.network = build_network(spec, config.ACTIVATION, config.NORMALIZATION)
        self.pull = config.PULL_STRENGTH > 0
        # With renewal the start moves, so it is kept in the file.
        self.initial = (
            [p.detach().clone() for p in self.network.parameters()]
            if self.pull
            else None
        )
        self.optimizer = torch.optim.Adam(
            self.network.parameters(),
            lr=config.LEARNING_RATE,
            fused=torch.device(spec.device).type == "cuda",
        )
        self.renewal = (
            Renewal(
                self.network,
                config.REPLACEMENT_RATE,
                config.MATURITY,
                config.UTILITY_DECAY,
                seed,
            )
            if config.REPLACEMENT_RATE > 0
            else None
        )
        copies = 3 + (1 if self.pull and self.renewal else 0)
        channels, height, width = spec.input_shape
        free = (
            spec.state_limit_bytes
            - copies * network_bytes(self.network)
            - FILE_MARGIN_BYTES
        )
        capacity = max(0, min(2000, free // (channels * height * width + 8)))
        self.store = (
            Reservoir(capacity, spec.input_shape, spec.device)
            if config.REPLAY and capacity > 0
            else None
        )
        if self.store is not None:
            self.store.generator.manual_seed(seed)
        self.steps = 0

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Take one step on the batch and, when stored, a replayed batch."""
        self.network.train()
        count = len(labels)
        self.steps += 1
        replay = (
            self.store is not None
            and len(self.store) >= count
            and self.steps % config.REPLAY_EVERY == 0
        )
        if replay:
            old_inputs, old_labels = self.store.sample(count)
            inputs_all = torch.cat((inputs, old_inputs))
        else:
            inputs_all = inputs
        if self.renewal is not None:
            logits, seen = forward_with_features(self.network, inputs_all)
        else:
            logits, seen = self.network(inputs_all), []
        new_logits = logits[:count]
        if config.MASK_NEW_LOSS:
            present = torch.zeros(
                logits.shape[1], dtype=torch.bool, device=logits.device
            )
            present[labels] = True
            new_logits = new_logits.masked_fill(~present, -1e9)
        loss = torch.nn.functional.cross_entropy(new_logits, labels)
        if replay:
            loss = loss + config.REPLAY_WEIGHT * torch.nn.functional.cross_entropy(
                logits[count:], old_labels
            )
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        if self.pull and self.steps % config.PULL_EVERY == 0:
            with torch.no_grad():
                for parameter, start in zip(
                    self.network.parameters(), self.initial, strict=True
                ):
                    parameter.grad.add_(
                        parameter - start,
                        alpha=2.0 * config.PULL_STRENGTH * config.PULL_EVERY,
                    )
        self.optimizer.step()
        if self.renewal is not None:
            self.renewal.step(self.network, seen, self.optimizer, self.initial)
        if self.store is not None:
            self.store.add(inputs, labels)

    def save(self, path: Path) -> None:
        """Write everything the learner carries to one file."""
        saved = {
            "network": self.network.state_dict(),
            "network_options": {
                "activation": config.ACTIVATION,
                "normalization": config.NORMALIZATION,
            },
            "optimizer": self.optimizer.state_dict(),
            "seed": self.seed,
            "steps": self.steps,
        }
        if self.store is not None:
            saved["store"] = self.store.state()
        if self.renewal is not None:
            saved["renewal"] = self.renewal.state()
            if self.pull:
                saved["initial"] = self.initial
        torch.save(saved, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> Learner:
        """Restore a learner from a file written by save()."""
        saved = torch.load(path, map_location=spec.device, weights_only=True)
        learner = cls(spec, int(saved["seed"]))
        learner.network.load_state_dict(saved["network"])
        learner.optimizer.load_state_dict(saved["optimizer"])
        learner.steps = int(saved["steps"])
        if learner.store is not None:
            learner.store.restore(
                {
                    k: v.cpu() if isinstance(v, torch.Tensor) else v
                    for k, v in saved["store"].items()
                }
            )
        if learner.renewal is not None:
            learner.renewal.restore(
                {
                    k: [t.cpu() for t in v] if isinstance(v, list) else v.cpu()
                    for k, v in saved["renewal"].items()
                }
            )
            if learner.pull:
                learner.initial = list(saved["initial"])
        return learner
