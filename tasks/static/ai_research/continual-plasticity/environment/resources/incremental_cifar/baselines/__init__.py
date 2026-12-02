"""The learning systems compared in the paper, as learner factories.

Each factory takes no arguments and returns a new learner, so it can be
passed to the command line as, for example,
``incremental_cifar.baselines:continual_backprop``.
"""

from incremental_cifar.baselines.continual_backprop import UnitReplacement
from incremental_cifar.baselines.sgd import SgdConfig, SgdLearner


def base() -> SgdLearner:
    """Return the paper's base deep-learning system."""
    return SgdLearner(SgdConfig())


def retrained() -> SgdLearner:
    """Return the base system that reinitialises the network at each increment.

    The paper reports accuracy relative to this learner.
    """
    return SgdLearner(SgdConfig(reset_network=True))


def head_resetting() -> SgdLearner:
    """Return the base system that reinitialises the output layer at each increment."""
    return SgdLearner(SgdConfig(reset_head=True))


def shrink_and_perturb() -> SgdLearner:
    """Return the base system with Gaussian noise added to every parameter each step."""
    return SgdLearner(SgdConfig(noise_std=1e-5))


def continual_backprop() -> SgdLearner:
    """Return the base system with continual backpropagation's unit replacement."""
    return SgdLearner(SgdConfig(replacement_rate=1e-5, maturity_threshold=1000))


__all__ = [
    "SgdConfig",
    "SgdLearner",
    "UnitReplacement",
    "base",
    "continual_backprop",
    "head_resetting",
    "retrained",
    "shrink_and_perturb",
]
