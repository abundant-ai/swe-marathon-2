"""Learner factories: the delivered learner and the ablations of its parts.

Each factory takes no arguments, so it can be passed to the harness as, for
example, ``learner:unbalanced``.
"""

from learner.config import LoadBalancingConfig
from learner.learner import LoadBalancedLearner


def make_learner() -> LoadBalancedLearner:
    """Return the delivered learner: load balancing with a 50% target."""
    return LoadBalancedLearner(LoadBalancingConfig())


def unbalanced() -> LoadBalancedLearner:
    """Return the learner without the controller: SGD with L2 on weights only."""
    return LoadBalancedLearner(LoadBalancingConfig(balance=False))


def wide_band() -> LoadBalancedLearner:
    """Return the learner with the paper's loosest target range, 5% to 95%."""
    return LoadBalancedLearner(LoadBalancingConfig(min_rate=0.05, max_rate=0.95))


def l2_on_everything() -> LoadBalancedLearner:
    """Return the learner with L2 also on biases and batch-norm parameters."""
    return LoadBalancedLearner(LoadBalancingConfig(decay_all_parameters=True))
