"""Every knob of the learner in one place.

The learner is written as small units (update rule, weight operations, sample
storage, checkpointing) that are wired together by :class:`LearnerConfig`.
Keeping the knobs here makes the ablations in the report a matter of changing
one field.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class LearnerConfig:
    """Hyper-parameters of the learner.

    Attributes:
        activation: Activation passed to build_network.
        normalization: Normalisation passed to build_network.
        optimizer: "adam" or "sgd".
        lr: Base learning rate of the multi-step update.
        head_lr_mult: Multiplier applied to the learning rate of the head.
        feature_lr_mult: Multiplier applied to the learning rate of the
            convolutional stack and the hidden layers.
        weight_decay: Decoupled weight decay applied by the optimizer.
        loss: "ce" (softmax cross-entropy) or "bce" (one-vs-all).
        label_smoothing: Label smoothing of the cross-entropy.
        balance_loss: Weight every class of the batch equally instead of
            every example.
        balance_power: Exponent of the per-class reweighting; one is fully
            balanced, zero is the plain mean.
        refresh_every: Take a head-only refresh on the reservoir every this
            many gradient steps; zero disables it.
        refresh_steps: Gradient steps per refresh.
        refresh_lr: Learning rate of the refresh.
        refresh_batch: Examples per refresh step.
        mask_unseen: Restrict the softmax denominator to output units whose
            class has already appeared in the stream.
        mixup: Largest fraction of the batch blended in by mixup; zero
            disables it.
        grad_clip: Global gradient-norm clip; zero disables it.
        steps_per_batch: Gradient steps taken per observe() call.
        replay_capacity: Number of examples the reservoir keeps.
        replay_batch: Replay examples mixed into every gradient step.
        replay_warmup: Number of examples the reservoir must hold before
            replay starts.
        steps_per_batch_max: Hard ceiling for the adaptive step budget.
        time_fraction: Target fraction of spec.time_limit_seconds the
            adaptive budget is allowed to spend.
        assumed_batches: Prior on how many batches the whole stream holds;
            the adaptive budget spreads the allowance over this many.
        reinit_every: Take a plasticity event every this many gradient steps;
            zero disables selective re-initialisation.
        reinit_rate: Largest fraction of the units of a layer replaced per
            event.
        reinit_threshold: Units whose utility is below this fraction of the
            layer mean are candidates for replacement.
        reinit_decay: Decay of the utility running average.
        reinit_hidden_only: Skip the convolutional stack and touch only the
            fully connected hidden layers.
        augment_pad: Pixels of random translation applied to training batches.
        augment_flip: Whether random horizontal flips are applied.
        augment_current: When False only the replayed examples are augmented,
            so the incoming task is still fitted on clean images.
        augment_prob: Fraction of gradient steps that see augmented examples;
            one augments every step, a half keeps the clean distribution in
            view as well.
        augment_example_prob: Probability with which a single example inside
            an augmented step is transformed; the rest of the batch stays
            clean, so every step still carries a clean gradient.
        calibrate_every: Equalise the head biases on the reservoir every
            this many gradient steps; zero disables it.
        calibrate_chunk: Examples per forward pass during calibration.
        head_norm: Rescale the head weight rows to this norm after every
            step; zero disables it.
        head_bias: Keep the head bias; when False it is forced to zero.
        shrink: Pull the weights towards their initial values by this
            fraction on every plasticity event.
        shrink_every: Take a shrink event every this many gradient steps.
    """

    activation: str = "relu"
    normalization: str = "layer"

    optimizer: str = "adam"
    lr: float = 1e-3
    head_lr_mult: float = 1.0
    feature_lr_mult: float = 1.0
    weight_decay: float = 0.0
    loss: str = "ce"
    label_smoothing: float = 0.0
    balance_loss: bool = False
    balance_power: float = 1.0
    mask_unseen: bool = False
    mixup: float = 0.0
    refresh_every: int = 0
    refresh_steps: int = 0
    refresh_lr: float = 1e-3
    refresh_batch: int = 256

    grad_clip: float = 0.0

    steps_per_batch: int = 6
    replay_capacity: int = 900
    replay_batch: int = 96
    replay_warmup: int = 64
    steps_per_batch_max: int = 8
    time_fraction: float = 0.80
    assumed_batches: int = 16000
    adaptive: bool = True

    reinit_every: int = 0
    reinit_rate: float = 0.05
    reinit_threshold: float = 0.5
    reinit_decay: float = 0.99
    reinit_hidden_only: bool = False

    augment_pad: int = 4
    augment_flip: bool = True
    augment_current: bool = True
    augment_prob: float = 1.0
    augment_example_prob: float = 0.5
    calibrate_every: int = 0
    calibrate_chunk: int = 512

    head_norm: float = 8.0
    head_bias: bool = True
    shrink: float = 0.0
    shrink_every: int = 0

    extra: dict = field(default_factory=dict)

    def with_(self, **changes) -> "LearnerConfig":
        """Return a copy of the configuration with some fields replaced."""
        return replace(self, **changes)
