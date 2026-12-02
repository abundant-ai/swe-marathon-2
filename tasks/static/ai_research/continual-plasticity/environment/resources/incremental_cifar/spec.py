"""Constants that define the class-incremental CIFAR-100 problem."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ProblemSpec:
    """Fixed quantities of one class-incremental run.

    The defaults are the paper's experiment with one change: an increment
    lasts 20 epochs, where the paper trains 200. ``TASK_SPEC`` holds these
    defaults and ``PAPER_SPEC`` the paper's length. Other variants, built
    with ``dataclasses.replace``, are different problems and their numbers
    are not comparable with full runs.

    Attributes:
        num_classes: Classes in the dataset and outputs of the network.
        initial_classes: Classes available during the first increment.
        classes_per_increment: Classes added at the start of each later increment.
        epochs_per_increment: Passes over the available training images before
            the next classes arrive.
        batch_size: Training images per mini-batch. The last mini-batch of an
            epoch may be smaller.
        eval_batch_size: Images per forward pass when measuring accuracy.
        train_per_class: Training images per class.
        validation_per_class: Images per class held out of the training images.
        channel_mean: Per-channel mean subtracted from images scaled to [0, 1].
        channel_std: Per-channel divisor applied after subtracting the mean.
        crop_padding: Reflect padding, in pixels, before the random crop.
        max_rotation_degrees: Upper end of the uniform random rotation angle;
            the lower end is zero.
    """

    num_classes: int = 100
    initial_classes: int = 5
    classes_per_increment: int = 5
    epochs_per_increment: int = 20
    batch_size: int = 90
    eval_batch_size: int = 100
    train_per_class: int = 450
    validation_per_class: int = 50
    channel_mean: tuple[float, float, float] = (0.5071, 0.4865, 0.4409)
    channel_std: tuple[float, float, float] = (0.2673, 0.2564, 0.2762)
    crop_padding: int = 4
    max_rotation_degrees: float = 15.0

    def __post_init__(self) -> None:
        """Reject class counts that do not form whole increments.

        Raises:
            ValueError: A count is not positive, or the classes after the
                first increment do not divide evenly into later increments.
        """
        if min(self.num_classes, self.initial_classes, self.classes_per_increment) < 1:
            raise ValueError("class counts must be positive")
        if self.initial_classes > self.num_classes:
            raise ValueError("initial_classes exceeds num_classes")
        if (self.num_classes - self.initial_classes) % self.classes_per_increment:
            raise ValueError("classes do not divide into whole increments")
        if min(self.epochs_per_increment, self.batch_size, self.eval_batch_size) < 1:
            raise ValueError("epochs and batch sizes must be positive")

    @property
    def num_increments(self) -> int:
        """Number of increments in a run, counting the first one."""
        return (
            1 + (self.num_classes - self.initial_classes) // self.classes_per_increment
        )

    def classes_seen(self, increment: int) -> int:
        """Return how many classes are available during an increment.

        Args:
            increment: Zero-based increment index, below ``num_increments``.

        Returns:
            The number of classes whose images can be drawn in that increment.

        Raises:
            ValueError: The index is outside the run.
        """
        if not 0 <= increment < self.num_increments:
            raise ValueError(
                f"increment {increment} is outside 0..{self.num_increments - 1}"
            )
        return self.initial_classes + increment * self.classes_per_increment


TASK_SPEC = ProblemSpec()
"""The problem every command runs by default: 20 epochs per increment."""

PAPER_SPEC = replace(TASK_SPEC, epochs_per_increment=200)
"""The paper's original length, 200 epochs per increment."""
