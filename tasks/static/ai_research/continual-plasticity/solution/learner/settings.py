"""The hyperparameters of continual backpropagation's unit replacement."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ReplacementSettings:
    """How units are chosen for reinitialisation.

    The defaults are the paper's class-incremental CIFAR-100 setting, which
    the paper chose for increments of 200 epochs. They are used unchanged
    for the task's 20-epoch increments.

    Attributes:
        replacement_rate: Fraction of a layer's units replaced per training
            step once the layer has a mature unit. Fractions of a unit
            accumulate across steps.
        maturity_threshold: Steps for which a new unit is protected from
            replacement.
        utility_decay: Decay rate of the running activation magnitude in a
            unit's utility.
    """

    replacement_rate: float = 1e-5
    maturity_threshold: int = 1000
    utility_decay: float = 0.99

    def __post_init__(self) -> None:
        """Reject settings outside their meaningful ranges.

        Raises:
            ValueError: The rate or the decay is outside ``(0, 1)``, or the
                threshold is negative.
        """
        if not 0.0 < self.replacement_rate < 1.0:
            raise ValueError("expected 0 < replacement_rate < 1")
        if self.maturity_threshold < 0:
            raise ValueError("expected maturity_threshold >= 0")
        if not 0.0 < self.utility_decay < 1.0:
            raise ValueError("expected 0 < utility_decay < 1")


PAPER_SETTINGS = ReplacementSettings()
