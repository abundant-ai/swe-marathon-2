"""Builds the harness's learner with continual backpropagation switched on."""

from incremental_cifar.baselines import SgdConfig, SgdLearner

from .settings import PAPER_SETTINGS, ReplacementSettings


def sgd_config(settings: ReplacementSettings) -> SgdConfig:
    """Map the replacement settings onto the harness's base system.

    Args:
        settings: The unit-replacement hyperparameters.

    Returns:
        The base system's configuration (SGD with momentum 0.9, weight decay
        5e-4, step size 0.1 cut by 5x after 30%, 60% and 80% of an
        increment, early stopping on validation accuracy) with unit replacement enabled at
        the given settings and every other option left at its default.
    """
    return SgdConfig(
        replacement_rate=settings.replacement_rate,
        maturity_threshold=settings.maturity_threshold,
        utility_decay=settings.utility_decay,
    )


def make_learner() -> SgdLearner:
    """Return a new continual-backpropagation learner with the paper's settings.

    Returns:
        The harness's SGD learner configured by :func:`sgd_config`. It is the
        same system as ``incremental_cifar.baselines.continual_backprop``.
    """
    return SgdLearner(sgd_config(PAPER_SETTINGS))
