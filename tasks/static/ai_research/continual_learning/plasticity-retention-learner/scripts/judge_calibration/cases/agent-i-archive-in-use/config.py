"""The learner's settings, all of them chosen by experiment on the example stream."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Config:
    """Settings the learner carries from one batch to the next.

    Attributes:
        learning_rate: Adam step size, held constant for the whole stream.
        betas: Adam's decay rates for its two moments.
        weight_decay: Adam's decoupled weight decay.
        label_smoothing: Share of the target put on the other classes.  It
            bounds how far a class learned now can drive its scores above the
            classes learned before it, which is the failure the margin
            measurement showed.
        steps_per_batch: Gradient steps taken per observed batch, each on a
            freshly augmented view of it.
        augment: Whether a view of the batch is randomly cropped and mirrored.
        crop_padding: Padding added before the crop.
        distillation_mode: Which comparison with the frozen teacher is used;
            a key of losses.MODES.
        distillation_weight: Weight of the comparison with the frozen teacher.
        temperature: Softening of that comparison.
        feature_weight: Weight of a squared comparison of the network's feature
            vector with the frozen teacher's on the same inputs; zero disables it.
        anchor_weight: Weight of a squared pull of every weight towards its
            value at the start of the current task; zero disables it.
        head: "linear" for a plain classifier, "cosine" for one whose scores
            are bounded by comparing normalised features with normalised rows.
        widths: Output channels of the convolutional stages of the network.
        synthesis: Whether the learner also carries a conditional auto-encoder
            and rehearses on images it draws from it.
        adversarial: Whether a discriminator is trained beside the
            auto-encoder and its verdict folded into the decoder's loss, so
            that what is drawn looks like a photograph rather than like an
            average of photographs.
        adversarial_weight: Weight of the discriminator's verdict.
        adversarial_every: Batches between two discriminator steps.
        synthesis_every: Batches between two training steps of that auto-encoder.
        synthesis_learning_rate: Step size for that auto-encoder.
        synthesis_latent: Width of the code the auto-encoder draws from.
        synthesis_width: Channels of its widest layer.
        synthesis_archive: Largest number of frozen copies of the decoder to
            keep, one taken at each task boundary for the classes that task
            taught.  Zero keeps only the single copy taken at the start of the
            task, which is what the images for every class are then drawn
            from, however old the class.        synthesis_weight: Weight of its reconstruction loss.
        kl_weight: Weight of its divergence from the standard normal prior.
        keep_weight: Weight that holds the live decoder near the frozen copy on
            the classes that copy knew.
        prior_weight: Weight of a squared comparison between a real image of a
            class arriving now and what the decoder draws for that class from a
            code drawn from the standard normal distribution.  Without it, a
            class is only reachable from the prior after the next task, when
            the frozen copy starts teaching it; with it, the class is drawable
            as soon as it is taught.
        perceptual_weight: Weight of a squared comparison, in the feature space
            of the frozen teacher, between what the decoder draws for a class
            and the real image of that class it is paired with.  Pixels are a
            poor target -- the mean of a class is a blur -- while the features
            are what the classes are told apart by.
        replay_count: Images drawn from the frozen copy per observed batch.
        replay_weight: Weight of the loss on those drawn images.
        replay_augment: Whether the drawn images are cropped and mirrored too.
        replay_refine: Gradient steps taken on a drawn image, inside observe,
            to make the frozen teacher more confident of the class it names.
            The images are thrown away with the batch.
        replay_refine_step: Step size of those steps.
        replay_refine_keep: Penalty holding a refined image near the drawn one.
        plasticity: Whether the least useful units are replaced.
        replacement_rate: Share of a layer's units replaced per step, on average.
        utility_decay: How fast a unit's usefulness follows a change.
        replacement_interval: Steps between two runs of the replacement rule.
        grad_clip: Largest gradient norm allowed; zero disables clipping.
    """

    learning_rate: float = 1e-3
    betas: tuple[float, float] = (0.9, 0.999)
    weight_decay: float = 0.0
    label_smoothing: float = 0.0
    steps_per_batch: int = 1
    augment: bool = True
    crop_padding: int = 4
    distillation_mode: str = "restricted_kl"
    distillation_weight: float = 1.0
    temperature: float = 2.0
    feature_weight: float = 0.0
    anchor_weight: float = 0.0
    head: str = "linear"
    widths: tuple[int, ...] = (64, 128, 256)
    synthesis: bool = True
    adversarial: bool = False
    adversarial_weight: float = 0.1
    adversarial_every: int = 2
    synthesis_every: int = 1
    synthesis_learning_rate: float = 1e-3
    synthesis_latent: int = 48
    synthesis_width: int = 128
    synthesis_archive: int = 8
    synthesis_weight: float = 1.0
    kl_weight: float = 0.05
    keep_weight: float = 1.0
    prior_weight: float = 0.0
    perceptual_weight: float = 0.0
    replay_count: int = 32
    replay_weight: float = 3.0
    replay_augment: bool = False
    replay_refine: int = 0
    replay_refine_step: float = 0.05
    replay_refine_keep: float = 1.0
    plasticity: bool = True
    replacement_rate: float = 1e-4
    utility_decay: float = 0.99
    replacement_interval: int = 1
    grad_clip: float = 0.0


DEFAULT = Config()


def config_dict(config: Config) -> dict[str, object]:
    """Return the settings as plain values that torch.save can write."""
    return {key: value for key, value in asdict(config).items()}


def config_from_dict(values: dict[str, object]) -> Config:
    """Rebuild settings from the plain values written by config_dict."""
    fields = dict(values)
    for name in ("betas", "widths"):
        if name in fields:
            fields[name] = tuple(fields[name])
    return Config(**fields)
