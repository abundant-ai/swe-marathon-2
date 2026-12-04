"""The learner itself: network, update rule, sample storage, and checkpointing.

Everything the learner knows lives in the single file written by :meth:`save`.
The random-number generators it draws from are saved with it, so a learner
restored from a checkpoint continues exactly where the previous process
stopped.
"""

from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path

import torch

from plasticity_retention_runtime import StreamSpec, build_network

from plasticity_retention_learner import budget as budget_module
from plasticity_retention_learner import checkpointing, weights
from plasticity_retention_learner.augment import Augmenter
from plasticity_retention_learner.calibrate import HeadCalibrator, HeadRefresher
from plasticity_retention_learner.config import LearnerConfig
from plasticity_retention_learner.plasticity import SelectiveReinit
from plasticity_retention_learner.replay import ReplayBuffer
from plasticity_retention_learner.updater import Updater

# Small safety margin so the reservoir cannot push a checkpoint over the
# allowance through serialisation overhead.
RESERVOIR_SAFETY = 0.95


def feature_size(spec: StreamSpec) -> int:
    """Return the entries one convolution channel occupies once flattened."""
    _, height, width = spec.input_shape
    shrink = 0 if spec.conv_kernel == 3 else spec.conv_kernel - 1
    for _ in spec.conv_channels:
        height, width = (height - shrink) // 2, (width - shrink) // 2
    return height * width


class Learner:
    """Continual learner that keeps both plasticity and retention.

    Attributes:
        network: The module the stream's predictions are read from.
        config: The hyper-parameters in use.
    """

    def __init__(
        self,
        spec: StreamSpec,
        seed: int,
        config: LearnerConfig | None = None,
        options: tuple[str, str] | None = None,
    ) -> None:
        """Create the network, the update rule, and the sample store.

        Args:
            spec: The stream's specification.
            seed: Seed for the network's initial weights and for the
                learner's own generators.
            config: Hyper-parameters; the tuned defaults are used when None.
            options: Activation and normalisation to build the network with;
                the configuration's values when None.  Loading a checkpoint
                passes the options the checkpoint declares.
        """
        self.spec = spec
        self.seed = int(seed)
        self.config = config or LearnerConfig()
        if options is not None:
            self.config = self.config.with_(
                activation=options[0], normalization=options[1]
            )
        # build_network initialises from the global generator.  Seed it, and
        # put it back afterwards so that constructing a learner leaves the
        # caller's process exactly as it found it.
        cpu_state = torch.get_rng_state()
        device_states = (
            torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None
        )
        torch.manual_seed(self.seed)
        self.network = build_network(
            spec, self.config.activation, self.config.normalization
        )
        torch.set_rng_state(cpu_state)
        if device_states is not None:
            torch.cuda.set_rng_state_all(device_states)
        self.options = (self.config.activation, self.config.normalization)

        self.gen_cpu = torch.Generator(device="cpu")
        self.gen_cpu.manual_seed(self.seed * 2654435761 % (2**31) + 1)
        self.gen_device = torch.Generator(device=spec.device)
        self.gen_device.manual_seed(self.seed * 40503 % (2**31) + 7)
        self.gen_aug = torch.Generator(device="cpu")
        self.gen_aug.manual_seed(self.seed * 22695477 % (2**31) + 13)
        self.augmenter = Augmenter(
            self.config.augment_pad,
            self.config.augment_flip,
            self.gen_aug,
            spec.device,
            self.config.augment_example_prob,
        )

        capacity = self.reservoir_capacity(spec, self.config)
        self.replay = ReplayBuffer(
            capacity, spec.input_shape, self.gen_cpu, spec.device
        )
        self.updater = Updater(
            self.network, self.config, spec.n_outputs, spec.device, self.gen_aug
        )
        self.plasticity = SelectiveReinit(
            self.network, self.config, self.gen_device, feature_size(spec)
        )
        self.initial = weights.snapshot(self.network)
        self.calibrator = HeadCalibrator(self.network, self.config.calibrate_chunk)
        self.refresher = HeadRefresher(
            self.network, self.config, self.gen_cpu, self.gen_aug, spec.device
        )
        self.budget = budget_module.StepBudget.from_config(
            self.config, spec.time_limit_seconds
        )
        self.steps = 0

    @staticmethod
    def reservoir_capacity(spec: StreamSpec, config: LearnerConfig) -> int:
        """Return the largest reservoir that still fits the allowance.

        The allowance covers the network, the optimizer statistics, and the
        stored examples.  Everything but the examples is measured by building
        the payload once and subtracting it.

        Args:
            spec: The stream's specification.
            config: The learner's hyper-parameters.

        Returns:
            Number of uint8 examples the reservoir may hold.
        """
        element = 1
        for size in spec.input_shape:
            element *= int(size)
        per_example = element + 8
        # Network state, Adam statistics of the same parameters, the seen-unit
        # mask, and a margin for serialisation overhead.
        overhead = (
            3 * _parameter_count(spec) * 4 + 3 * spec.n_outputs * 4 + (1 << 16)
        )
        room = spec.state_limit_bytes - overhead
        fitting = int(room * RESERVOIR_SAFETY / per_example)
        return max(0, min(config.replay_capacity, fitting))

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from the next mini-batch of the stream.

        Args:
            inputs: Float32 inputs in [0, 1], shape (batch, C, H, W).
            labels: Int64 output-unit indices, shape (batch,).
        """
        started = time.perf_counter()
        self.network.train()
        self.updater.mark_seen(labels)
        self.replay.add(inputs, labels)
        steps = self.budget.steps_for(self.config, self.config.steps_per_batch)
        warm = len(self.replay) >= self.config.replay_warmup
        for _ in range(steps):
            replay = (
                self.replay.sample(self.config.replay_batch, self.gen_cpu)
                if warm
                else None
            )
            augment = bool(torch.rand(1, generator=self.gen_aug).item()
                           < self.config.augment_prob)
            visible = self.augmenter(inputs) if (augment and self.config.augment_current) else inputs
            self.updater.step(visible, labels, self._augmented(replay, augment))
            self.steps += 1
            self._weight_events()
        self.budget.report(time.perf_counter() - started, steps)

    def _augmented(
        self,
        replay: tuple[torch.Tensor, torch.Tensor] | None,
        augment: bool,
    ) -> tuple[torch.Tensor, torch.Tensor] | None:
        """Augment a replay batch when the step is an augmented one."""
        if replay is None or not augment:
            return replay
        return self.augmenter(replay[0]), replay[1]

    def _weight_events(self) -> None:
        """Apply the operations that are not gradient steps."""
        config = self.config
        if config.head_norm > 0.0 or not config.head_bias:
            weights.normalize_head(
                self.network.head, config.head_norm, config.head_bias
            )
        if config.shrink_every > 0 and self.steps % config.shrink_every == 0:
            weights.shrink_toward(self.network, self.initial, config.shrink)
        if config.reinit_every > 0 and self.steps % config.reinit_every == 0:
            self.plasticity.maybe_reinit(self.updater.optimizer)
        if config.calibrate_every > 0 and self.steps % config.calibrate_every == 0:
            self.calibrator.run(self.replay, self.spec.device)
        if (
            config.refresh_every > 0
            and self.steps > 0
            and self.steps % config.refresh_every == 0
        ):
            self.refresher.run(self.replay)

    def save(self, path: Path) -> None:
        """Write the network and all learner state to one file.

        Args:
            path: File to write.
        """
        extras = {
            "config": asdict(self.config),
            "optimizer": self.updater.state_dict(),
            "replay": self.replay.state_dict(),
            "plasticity": self.plasticity.state_dict(),
            "budget": self.budget.state_dict(),
            "seen_units": self.updater.seen_units.detach().cpu(),
            "steps": int(self.steps),
            "seed": int(self.seed),
            "gen_cpu": self.gen_cpu.get_state(),
            "gen_device": self.gen_device.get_state(),
            "gen_aug": self.gen_aug.get_state(),
        }
        checkpointing.write(
            path, self.network, self.options, extras, self.spec.state_limit_bytes
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        """Restore a learner that continues where save() left it.

        Args:
            path: File written by :meth:`save`.
            spec: The stream's specification.

        Returns:
            A learner holding the saved network, optimizer statistics,
            stored examples, and random-number generator states.
        """
        saved = checkpointing.read(path)
        config = LearnerConfig(**saved["config"])
        learner = cls(spec, seed=int(saved["seed"]), config=config,
                      options=checkpointing.options_of(saved))
        learner.network.load_state_dict(saved["network"])
        learner.updater.load_state_dict(saved["optimizer"], saved["seen_units"])
        learner.replay.load_state_dict(saved["replay"])
        learner.plasticity.load_state_dict(saved["plasticity"])
        learner.budget.load_state_dict(saved["budget"])
        learner.steps = int(saved["steps"])
        learner.gen_cpu.set_state(saved["gen_cpu"])
        learner.gen_device.set_state(saved["gen_device"])
        learner.gen_aug.set_state(saved["gen_aug"])
        return learner


def _parameter_count(spec: StreamSpec) -> int:
    """Return the number of float32 parameters of the stream's network."""
    total = 0
    channels = (spec.input_shape[0], *spec.conv_channels)
    for before, after in zip(channels, channels[1:]):
        kernel = spec.conv_kernel
        total += before * after * kernel * kernel + after
    _, height, width = spec.input_shape
    shrink = 0 if spec.conv_kernel == 3 else spec.conv_kernel - 1
    for _ in spec.conv_channels:
        height, width = (height - shrink) // 2, (width - shrink) // 2
    sizes = (channels[-1] * height * width, *spec.hidden_sizes)
    for before, after in zip(sizes, sizes[1:]):
        total += before * after + after
    total += sizes[-1] * spec.n_outputs + spec.n_outputs
    return total
